"""AWS Lambda handler for the journey-manager slice.

Supports:
1. HTTP API Gateway v2 routes (anonymous X-Session-Id ownership enforcement):
   - POST /api/v1/journeys
   - GET /api/v1/journeys
   - GET /api/v1/journeys/{id}
   - POST /api/v1/journeys/{id}/complete
   - PATCH /api/v1/users/me/preferences
2. EventBridge triggers on catch-train-bus:
   - BookingConfirmed -> RECOVERING
   - AlertEscalated -> AT_RISK
   - ConnectionRiskEvaluated -> AT_RISK / ACTIVE

All DynamoDB keys are lowercase (pk, sk, gsi1pk, gsi1sk, ttl).
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

if __package__:
    from .domain import (
        InvalidJourneyTransitionError,
        JourneyAggregate,
        JourneyLeg,
        JourneyValidationError,
        UserPreferences,
        build_and_validate_journey,
        complete_journey,
        format_utc,
        parse_utc,
        transition_journey_status,
        validate_preferences,
    )
else:
    import domain as _domain

    InvalidJourneyTransitionError = _domain.InvalidJourneyTransitionError
    JourneyAggregate = _domain.JourneyAggregate
    JourneyLeg = _domain.JourneyLeg
    JourneyValidationError = _domain.JourneyValidationError
    UserPreferences = _domain.UserPreferences
    build_and_validate_journey = _domain.build_and_validate_journey
    complete_journey = _domain.complete_journey
    format_utc = _domain.format_utc
    parse_utc = _domain.parse_utc
    transition_journey_status = _domain.transition_journey_status
    validate_preferences = _domain.validate_preferences

from shared.ports.indian_railways_feed import (  # noqa: E402
    LiveLegScheduleAndStatus,
    TrainFeedConfigError,
    TrainFeedLookupError,
    fetch_leg_schedule_and_live,
)
from shared.schemas.dynamodb import GSI1PK, GSI1SK, PK, SK  # noqa: E402
from shared.schemas.events import EVENT_SCHEMA_VERSION, EVENT_SOURCE  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")

JOURNEY_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days
USER_PREFS_SK = "PREFERENCES"
SUPPORTED_EVENT_TYPES = frozenset(
    {
        "BookingConfirmed",
        "AlertEscalated",
        "ConnectionRiskEvaluated",
    }
)

_dynamodb_resource: Any = None
_events_client: Any = None


def _get_table(table: Any = None) -> Any:
    global _dynamodb_resource
    if table is not None:
        return table
    if _dynamodb_resource is None:
        _dynamodb_resource = boto3.resource("dynamodb", region_name=AWS_REGION)
    return _dynamodb_resource.Table(TABLE_NAME)


def _get_events_client(events_client: Any = None) -> Any:
    global _events_client
    if events_client is not None:
        return events_client
    if _events_client is None:
        _events_client = boto3.client("events", region_name=AWS_REGION)
    return _events_client


def _to_dynamodb_decimal(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamodb_decimal(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_to_dynamodb_decimal(v) for v in value]
    return value


def _from_dynamodb_decimal(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _from_dynamodb_decimal(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamodb_decimal(v) for v in value]
    return value


def _json_response(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(_from_dynamodb_decimal(body)),
    }


def _is_http_event(event: dict[str, Any]) -> bool:
    if "requestContext" in event and isinstance(event["requestContext"], dict):
        if "http" in event["requestContext"] or "httpMethod" in event:
            return True
    if "rawPath" in event or "routeKey" in event:
        return True
    return False


def _http_method_and_path(event: dict[str, Any]) -> tuple[str, str]:
    req_ctx = event.get("requestContext") or {}
    http_ctx = req_ctx.get("http") or {}
    method = str(
        http_ctx.get("method") or event.get("httpMethod") or "GET"
    ).upper()
    raw_path = str(event.get("rawPath") or event.get("path") or "")
    return method, raw_path


def _parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    body = event.get("body")
    if not body:
        return {}
    if isinstance(body, dict):
        return body
    if isinstance(body, str):
        parsed = json.loads(body)
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _require_session_id(event: dict[str, Any]) -> str | None:
    headers = {
        str(k).lower(): str(v).strip()
        for k, v in (event.get("headers") or {}).items()
        if v is not None
    }
    session_id = headers.get("x-session-id")
    return session_id if session_id else None


def _extract_journey_id(event: dict[str, Any]) -> str | None:
    path_params = event.get("pathParameters") or {}
    jid = path_params.get("id") or path_params.get("journeyId")
    if jid:
        return str(jid)
    raw_path = str(event.get("rawPath") or event.get("path") or "")
    parts = [p for p in raw_path.split("/") if p]
    for idx, part in enumerate(parts):
        if part == "journeys" and idx + 1 < len(parts):
            candidate = parts[idx + 1]
            if candidate not in {"complete"}:
                return candidate
    return None


def _publish_event(
    events_client: Any,
    *,
    detail_type: str,
    journey_id: str,
    correlation_id: str,
    occurred_at: str,
    detail: dict[str, Any],
) -> None:
    envelope = {
        "version": EVENT_SCHEMA_VERSION,
        "eventId": str(uuid.uuid4()),
        "occurredAt": occurred_at,
        "correlationId": correlation_id,
        "journeyId": journey_id,
        "detailType": detail_type,
        "detail": detail,
    }
    events_client.put_events(
        Entries=[
            {
                "EventBusName": EVENT_BUS_NAME,
                "Source": EVENT_SOURCE,
                "DetailType": detail_type,
                "Detail": json.dumps(_from_dynamodb_decimal(envelope)),
            }
        ]
    )


def _aggregate_to_meta_item(
    journey: JourneyAggregate,
    *,
    ttl_epoch: int,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "pk": PK.journey(journey.journey_id),
        "sk": SK.meta(),
        "gsi1pk": GSI1PK.user(journey.user_id),
        "gsi1sk": GSI1SK.journey(journey.journey_id, journey.created_at),
        "entityType": "JOURNEY",
        "createdAt": journey.created_at,
        "updatedAt": journey.updated_at,
        "ttl": ttl_epoch,
        "journeyId": journey.journey_id,
        "userId": journey.user_id,
        "title": journey.title,
        "status": journey.status,
        "originStationCode": journey.origin_station_code,
        "destinationStationCode": journey.destination_station_code,
        "departureTime": journey.departure_time,
        "arrivalTime": journey.arrival_time,
        "legCount": len(journey.legs),
        "legs": [leg.to_dict() for leg in journey.legs],
        "passengerCount": journey.passenger_count,
        "preferences": journey.preferences.to_dict(),
    }
    if journey.active_plan_b_rank is not None:
        item["activePlanBRank"] = journey.active_plan_b_rank
    if journey.booking_ref is not None:
        item["bookingRef"] = journey.booking_ref
    if journey.completed_at is not None:
        item["completedAt"] = journey.completed_at
    return item


def _leg_to_index_item(
    journey: JourneyAggregate,
    leg: JourneyLeg,
    *,
    ttl_epoch: int,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "pk": PK.journey(journey.journey_id),
        "sk": SK.leg(leg.leg_index),
        "gsi1pk": GSI1PK.train(leg.train_no, leg.service_date),
        "gsi1sk": GSI1SK.leg(journey.journey_id, leg.leg_index),
        "entityType": "LEG_INDEX",
        "createdAt": journey.created_at,
        "updatedAt": journey.updated_at,
        "ttl": ttl_epoch,
        "journeyId": journey.journey_id,
        "legIndex": leg.leg_index,
        "trainNo": leg.train_no,
        "serviceDate": leg.service_date,
        "fromStationCode": leg.from_station_code,
        "toStationCode": leg.to_station_code,
        "scheduledDeparture": leg.scheduled_departure,
        "scheduledArrival": leg.scheduled_arrival,
        "status": "SCHEDULED",
    }
    if leg.train_name is not None:
        item["trainName"] = leg.train_name
    if leg.platform is not None:
        item["departurePlatform"] = leg.platform
    if leg.coach is not None:
        item["coach"] = leg.coach
    if leg.seat is not None:
        item["seat"] = leg.seat
    if leg.pnr is not None:
        item["pnr"] = leg.pnr
    return item


def _meta_item_to_aggregate(item: dict[str, Any]) -> JourneyAggregate:
    clean = _from_dynamodb_decimal(item)
    raw_legs = clean.get("legs") or []
    legs = tuple(
        JourneyLeg(
            leg_index=int(leg.get("legIndex", idx)),
            train_no=str(leg["trainNo"]),
            service_date=str(leg["serviceDate"]),
            from_station_code=str(leg["fromStationCode"]),
            to_station_code=str(leg["toStationCode"]),
            scheduled_departure=str(leg["scheduledDeparture"]),
            scheduled_arrival=str(leg["scheduledArrival"]),
            train_name=leg.get("trainName"),
            platform=leg.get("platform"),
            coach=leg.get("coach"),
            seat=leg.get("seat"),
            pnr=leg.get("pnr"),
        )
        for idx, leg in enumerate(raw_legs, start=1)
    )
    prefs = validate_preferences(clean.get("preferences"))
    return JourneyAggregate(
        journey_id=str(clean["journeyId"]),
        user_id=str(clean["userId"]),
        status=clean["status"],
        origin_station_code=str(clean["originStationCode"]),
        destination_station_code=str(clean["destinationStationCode"]),
        departure_time=str(clean["departureTime"]),
        arrival_time=str(clean["arrivalTime"]),
        passenger_count=int(clean.get("passengerCount", 1)),
        legs=legs,
        preferences=prefs,
        created_at=str(clean["createdAt"]),
        updated_at=str(clean["updatedAt"]),
        title=clean.get("title"),
        active_plan_b_rank=(
            int(clean["activePlanBRank"])
            if clean.get("activePlanBRank") is not None
            else None
        ),
        booking_ref=clean.get("bookingRef"),
        completed_at=clean.get("completedAt"),
    )


def _strip_dynamo_keys(item: dict[str, Any]) -> dict[str, Any]:
    clean = _from_dynamodb_decimal(item)
    return {
        k: v
        for k, v in clean.items()
        if k not in {"pk", "sk", "gsi1pk", "gsi1sk", "entityType", "ttl"}
    }


IST_TZ = timezone(timedelta(hours=5, minutes=30))


def _resolve_missing_leg_schedules(
    raw_legs: list[Any],
    *,
    train_feed_fetcher: Any = None,
) -> tuple[list[dict[str, Any]], list[LiveLegScheduleAndStatus]]:
    fetcher = train_feed_fetcher or fetch_leg_schedule_and_live
    resolved_legs: list[dict[str, Any]] = []
    live_snapshots: list[LiveLegScheduleAndStatus] = []

    for idx, raw_leg in enumerate(raw_legs, start=1):
        if not isinstance(raw_leg, dict):
            raise JourneyValidationError(f"Leg {idx} must be an object.")
        leg_copy = dict(raw_leg)
        has_dep = bool(leg_copy.get("scheduledDeparture"))
        has_arr = bool(leg_copy.get("scheduledArrival"))

        if not has_dep or not has_arr:
            train_no = str(leg_copy.get("trainNo") or "").strip()
            service_date = str(leg_copy.get("serviceDate") or "").strip()
            from_stn = str(leg_copy.get("fromStationCode") or "").strip().upper()
            to_stn = str(leg_copy.get("toStationCode") or "").strip().upper()
            if not (train_no and service_date and from_stn and to_stn):
                raise JourneyValidationError(
                    f"Leg {idx} requires trainNo, serviceDate, fromStationCode, and toStationCode."
                )

            # For connecting legs (leg 2+), derive initial lookup date from previous leg's IST arrival date
            lookup_date_str = service_date
            prev_arr_dt: datetime | None = None
            if idx > 1 and resolved_legs and resolved_legs[-1].get("scheduledArrival"):
                prev_arr_dt = parse_utc(str(resolved_legs[-1]["scheduledArrival"]))
                lookup_date_str = prev_arr_dt.astimezone(IST_TZ).date().isoformat()
                leg_copy["serviceDate"] = lookup_date_str

            snap = fetcher(
                train_no=train_no,
                service_date=lookup_date_str,
                from_station_code=from_stn,
                to_station_code=to_stn,
            )

            # Overnight connection retry: if leg 2 departure <= leg 1 arrival, retry with +1 day
            if prev_arr_dt is not None and parse_utc(snap.scheduled_departure) <= prev_arr_dt:
                next_day_str = (
                    datetime.fromisoformat(f"{lookup_date_str}T00:00:00").date()
                    + timedelta(days=1)
                ).isoformat()
                snap = fetcher(
                    train_no=train_no,
                    service_date=next_day_str,
                    from_station_code=from_stn,
                    to_station_code=to_stn,
                )
                leg_copy["serviceDate"] = next_day_str

            leg_copy["scheduledDeparture"] = snap.scheduled_departure
            leg_copy["scheduledArrival"] = snap.scheduled_arrival
            if snap.train_name and not leg_copy.get("trainName"):
                leg_copy["trainName"] = snap.train_name
            if snap.platform and not leg_copy.get("platform"):
                leg_copy["platform"] = snap.platform
            live_snapshots.append(snap)

        resolved_legs.append(leg_copy)

    return resolved_legs, live_snapshots


def _handle_create_journey(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    events_client: Any,
    train_feed_fetcher: Any = None,
) -> dict[str, Any]:
    session_id = _require_session_id(event)
    if not session_id:
        return _json_response(
            401,
            {"error": {"code": "UNAUTHORIZED", "message": "X-Session-Id header required."}},
        )

    body = _parse_json_body(event)
    journey_id = str(body.get("journeyId") or f"jrn-{uuid.uuid4().hex[:12]}")
    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc(now_dt)
    ttl_epoch = int(now_dt.timestamp()) + JOURNEY_TTL_SECONDS

    raw_legs = body.get("legs") or []
    if not isinstance(raw_legs, list):
        return _json_response(
            400, {"error": {"code": "VALIDATION_ERROR", "message": "legs must be a list."}}
        )

    try:
        resolved_legs, live_snapshots = _resolve_missing_leg_schedules(
            raw_legs, train_feed_fetcher=train_feed_fetcher
        )
    except TrainFeedConfigError as exc:
        return _json_response(
            503, {"error": {"code": "TRAIN_FEED_NOT_CONFIGURED", "message": str(exc)}}
        )
    except TrainFeedLookupError as exc:
        err_body: dict[str, Any] = {
            "code": getattr(exc, "error_code", None) or "TRAIN_FEED_LOOKUP_FAILED",
            "message": str(exc),
        }
        if getattr(exc, "run_days", None):
            err_body["runDays"] = exc.run_days
        if getattr(exc, "candidates", None):
            err_body["candidates"] = exc.candidates
        http_status = int(getattr(exc, "status_code", None) or 502)
        return _json_response(http_status, {"error": err_body})
    except JourneyValidationError as exc:
        return _json_response(
            400, {"error": {"code": "VALIDATION_ERROR", "message": str(exc)}}
        )

    try:
        journey = build_and_validate_journey(
            journey_id=journey_id,
            user_id=session_id,
            raw_legs=resolved_legs,
            title=body.get("title"),
            passenger_count=int(body.get("passengerCount", 1)),
            raw_preferences=body.get("preferences"),
            initial_status="ACTIVE",
            created_at=now_iso,
        )
    except (JourneyValidationError, ValueError, TypeError) as exc:
        return _json_response(
            400, {"error": {"code": "VALIDATION_ERROR", "message": str(exc)}}
        )

    meta_item = _aggregate_to_meta_item(journey, ttl_epoch=ttl_epoch)
    ddb_table.put_item(Item=_to_dynamodb_decimal(meta_item))

    for leg in journey.legs:
        leg_item = _leg_to_index_item(journey, leg, ttl_epoch=ttl_epoch)
        ddb_table.put_item(Item=_to_dynamodb_decimal(leg_item))

    correlation_id = str(
        (event.get("requestContext") or {}).get("requestId") or uuid.uuid4()
    )
    _publish_event(
        events_client,
        detail_type="JourneyCreated",
        journey_id=journey.journey_id,
        correlation_id=correlation_id,
        occurred_at=now_iso,
        detail={
            "journeyId": journey.journey_id,
            "userId": journey.user_id,
            "title": journey.title,
            "status": journey.status,
            "originStationCode": journey.origin_station_code,
            "destinationStationCode": journey.destination_station_code,
            "departureTime": journey.departure_time,
            "arrivalTime": journey.arrival_time,
            "passengerCount": journey.passenger_count,
            "source": "SCHEDULE_ONLY",
            "legs": [leg.to_dict() for leg in journey.legs],
            "preferences": journey.preferences.to_dict(),
        },
    )

    for snap in live_snapshots:
        if not getattr(snap, "is_live_tracking", True):
            continue
        telemetry_detail: dict[str, Any] = {
            "trainNo": snap.train_no,
            "serviceDate": snap.service_date,
            "isoTs": snap.observed_at,
            "stationCode": snap.current_station_code or snap.from_station_code,
            "nextStationCode": snap.to_station_code,
            "delayMinutes": snap.delay_minutes,
            "operationalStatus": "DELAYED" if snap.delay_minutes >= 5.0 else "ON_TIME",
            "source": snap.provider,
            "is_simulated": False,
            "isSimulated": False,
            "affectedJourneyIds": [journey.journey_id],
        }
        if snap.speed_kmph is not None:
            telemetry_detail["speedKmph"] = snap.speed_kmph
        if snap.latitude is not None:
            telemetry_detail["latitude"] = snap.latitude
        if snap.longitude is not None:
            telemetry_detail["longitude"] = snap.longitude
        if snap.platform is not None:
            telemetry_detail["platform"] = snap.platform

        _publish_event(
            events_client,
            detail_type="TelemetryIngested",
            journey_id=journey.journey_id,
            correlation_id=correlation_id,
            occurred_at=snap.observed_at,
            detail=telemetry_detail,
        )

    return _json_response(201, {"journey": _strip_dynamo_keys(meta_item)})


def _handle_list_journeys(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    session_id = _require_session_id(event)
    if not session_id:
        return _json_response(
            401,
            {"error": {"code": "UNAUTHORIZED", "message": "X-Session-Id header required."}},
        )

    resp = ddb_table.query(
        IndexName="GSI1",
        KeyConditionExpression=Key("gsi1pk").eq(GSI1PK.user(session_id)),
    )
    items = list(resp.get("Items") or [])

    qs = event.get("queryStringParameters") or {}
    status_filter = qs.get("status")
    journeys = [
        _strip_dynamo_keys(it)
        for it in items
        if it.get("entityType") == "JOURNEY"
    ]
    if status_filter:
        journeys = [j for j in journeys if j.get("status") == status_filter]
    journeys.sort(key=lambda j: str(j.get("createdAt") or ""), reverse=True)

    return _json_response(
        200,
        {
            "journeys": journeys,
            "meta": {"count": len(journeys)},
        },
    )


def _handle_get_journey(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    session_id = _require_session_id(event)
    if not session_id:
        return _json_response(
            401,
            {"error": {"code": "UNAUTHORIZED", "message": "X-Session-Id header required."}},
        )

    journey_id = _extract_journey_id(event)
    if not journey_id:
        return _json_response(
            400, {"error": {"code": "BAD_REQUEST", "message": "Missing journey id."}}
        )

    meta_item = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.meta()}
    ).get("Item")
    if not meta_item:
        return _json_response(
            404,
            {
                "error": {
                    "code": "JOURNEY_NOT_FOUND",
                    "message": f"Journey {journey_id} not found.",
                }
            },
        )

    if str(meta_item.get("userId")) != session_id:
        return _json_response(
            403,
            {
                "error": {
                    "code": "FORBIDDEN",
                    "message": "You do not own this journey.",
                }
            },
        )

    leg_resp = ddb_table.query(
        KeyConditionExpression=Key("pk").eq(PK.journey(journey_id))
        & Key("sk").begins_with("LEG#"),
    )
    leg_items = [_strip_dynamo_keys(it) for it in (leg_resp.get("Items") or [])]
    leg_items.sort(key=lambda lg: int(lg.get("legIndex", 0)))

    risk_item = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.risk_latest()}
    ).get("Item")

    journey_dto = _strip_dynamo_keys(meta_item)
    if leg_items:
        journey_dto["legs"] = leg_items

    return _json_response(
        200,
        {
            "journey": journey_dto,
            "latestRisk": _strip_dynamo_keys(risk_item) if risk_item else None,
        },
    )


def _handle_complete_journey(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    events_client: Any,
) -> dict[str, Any]:
    session_id = _require_session_id(event)
    if not session_id:
        return _json_response(
            401,
            {"error": {"code": "UNAUTHORIZED", "message": "X-Session-Id header required."}},
        )

    journey_id = _extract_journey_id(event)
    if not journey_id:
        return _json_response(
            400, {"error": {"code": "BAD_REQUEST", "message": "Missing journey id."}}
        )

    meta_item = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.meta()}
    ).get("Item")
    if not meta_item:
        return _json_response(
            404,
            {
                "error": {
                    "code": "JOURNEY_NOT_FOUND",
                    "message": f"Journey {journey_id} not found.",
                }
            },
        )

    if str(meta_item.get("userId")) != session_id:
        return _json_response(
            403,
            {
                "error": {
                    "code": "FORBIDDEN",
                    "message": "You do not own this journey.",
                }
            },
        )

    body = _parse_json_body(event)
    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc(now_dt)
    ttl_epoch = int(now_dt.timestamp()) + JOURNEY_TTL_SECONDS
    agg = _meta_item_to_aggregate(meta_item)

    try:
        outcome = complete_journey(
            agg,
            completed_at=now_iso,
            total_delay_minutes=float(body.get("totalDelayMinutes", 0.0)),
        )
    except InvalidJourneyTransitionError as exc:
        return _json_response(
            409, {"error": {"code": "INVALID_STATE_TRANSITION", "message": str(exc)}}
        )

    updated_meta = _aggregate_to_meta_item(outcome.journey, ttl_epoch=ttl_epoch)
    ddb_table.put_item(Item=_to_dynamodb_decimal(updated_meta))

    correlation_id = str(
        (event.get("requestContext") or {}).get("requestId") or uuid.uuid4()
    )
    _publish_event(
        events_client,
        detail_type="JourneyCompleted",
        journey_id=journey_id,
        correlation_id=correlation_id,
        occurred_at=now_iso,
        detail={
            "journeyId": journey_id,
            "userId": session_id,
            "completedAt": now_iso,
            "finalStatus": "COMPLETED",
            "totalDelayMinutes": outcome.total_delay_minutes,
            "usedPlanBRank": outcome.journey.active_plan_b_rank,
            "legsCompleted": outcome.legs_completed,
            "stopGpsTracking": outcome.stop_gps_tracking,
            "cancelEscalations": outcome.cancel_escalations,
        },
    )

    return _json_response(
        200,
        {
            "journey": _strip_dynamo_keys(updated_meta),
            "stopGpsTracking": outcome.stop_gps_tracking,
            "cancelEscalations": outcome.cancel_escalations,
        },
    )


def _handle_update_preferences(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    session_id = _require_session_id(event)
    if not session_id:
        return _json_response(
            401,
            {"error": {"code": "UNAUTHORIZED", "message": "X-Session-Id header required."}},
        )

    body = _parse_json_body(event)
    raw_prefs = body.get("preferences") if isinstance(body.get("preferences"), dict) else body

    pref_key = {"pk": GSI1PK.user(session_id), "sk": USER_PREFS_SK}
    existing_item = ddb_table.get_item(Key=pref_key).get("Item") or {}
    existing_prefs = (
        validate_preferences(existing_item.get("preferences"))
        if existing_item.get("preferences")
        else None
    )

    try:
        validated = validate_preferences(raw_prefs, existing=existing_prefs)
    except JourneyValidationError as exc:
        return _json_response(
            400, {"error": {"code": "VALIDATION_ERROR", "message": str(exc)}}
        )

    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc(now_dt)
    ttl_epoch = int(now_dt.timestamp()) + JOURNEY_TTL_SECONDS

    pref_item = {
        "pk": GSI1PK.user(session_id),
        "sk": USER_PREFS_SK,
        "entityType": "JOURNEY",
        "createdAt": existing_item.get("createdAt") or now_iso,
        "updatedAt": now_iso,
        "ttl": ttl_epoch,
        "userId": session_id,
        "preferences": validated.to_dict(),
    }
    ddb_table.put_item(Item=_to_dynamodb_decimal(pref_item))

    return _json_response(200, {"userId": session_id, "preferences": validated.to_dict()})


def _unwrap_eventbridge(event: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    detail_type = str(event.get("detail-type") or event.get("detailType") or "")
    raw_detail = event.get("detail") or {}
    if isinstance(raw_detail, str):
        raw_detail = json.loads(raw_detail)

    if (
        isinstance(raw_detail, dict)
        and "detailType" in raw_detail
        and "detail" in raw_detail
        and isinstance(raw_detail["detail"], dict)
    ):
        detail_type = str(raw_detail["detailType"])
        inner = raw_detail["detail"]
        occurred_at = str(
            raw_detail.get("occurredAt") or event.get("time") or format_utc()
        )
        return detail_type, inner, occurred_at

    occurred_at = str(
        event.get("occurredAt") or event.get("time") or format_utc()
    )
    return detail_type, raw_detail, occurred_at


def _handle_eventbridge(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    detail_type, detail, occurred_at = _unwrap_eventbridge(event)
    if detail_type not in SUPPORTED_EVENT_TYPES:
        return {
            "status": "ignored",
            "reason": f"Unsupported detailType: {detail_type}",
        }

    journey_id = str(detail.get("journeyId") or event.get("journeyId") or "")
    if not journey_id:
        return {"status": "ignored", "reason": "Missing journeyId"}

    meta_item = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.meta()}
    ).get("Item")
    if not meta_item:
        return {"status": "ignored", "reason": f"Journey {journey_id} not found"}

    agg = _meta_item_to_aggregate(meta_item)
    if agg.status in {"COMPLETED", "CANCELLED"}:
        return {"status": "ignored", "reason": f"Journey already {agg.status}"}

    target_status = agg.status
    plan_rank: int | None = None
    booking_ref: str | None = None

    if detail_type == "BookingConfirmed":
        target_status = "RECOVERING"
        plan_rank = int(detail["rank"]) if detail.get("rank") is not None else None
        booking_ref = str(detail["bookingRef"]) if detail.get("bookingRef") else None
    elif detail_type == "AlertEscalated":
        target_status = "AT_RISK"
    elif detail_type == "ConnectionRiskEvaluated":
        risk_level = str(detail.get("overallRiskLevel") or "")
        if risk_level in {"CAUTION", "HIGH_RISK", "CRITICAL", "MISSED"}:
            if agg.status != "RECOVERING":
                target_status = "AT_RISK"
        elif risk_level == "ON_TRACK" and agg.status == "AT_RISK":
            target_status = "ACTIVE"

    if target_status == agg.status and plan_rank is None and booking_ref is None:
        return {
            "status": "unchanged",
            "journeyId": journey_id,
            "journeyStatus": agg.status,
        }

    updated = transition_journey_status(
        agg,
        target_status,
        at_utc=occurred_at,
        active_plan_b_rank=plan_rank,
        booking_ref=booking_ref,
    )
    now_dt = datetime.now(timezone.utc)
    ttl_epoch = int(now_dt.timestamp()) + JOURNEY_TTL_SECONDS
    updated_meta = _aggregate_to_meta_item(updated, ttl_epoch=ttl_epoch)
    ddb_table.put_item(Item=_to_dynamodb_decimal(updated_meta))

    return {
        "status": "ok",
        "detailType": detail_type,
        "journeyId": journey_id,
        "previousStatus": agg.status,
        "journeyStatus": updated.status,
    }


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    events_client: Any = None,
    train_feed_fetcher: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for HTTP API Gateway v2 and EventBridge triggers."""
    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)

    if _is_http_event(event):
        method, raw_path = _http_method_and_path(event)
        if method == "POST" and raw_path.endswith("/journeys"):
            return _handle_create_journey(
                event,
                ddb_table=ddb_table,
                events_client=eb_client,
                train_feed_fetcher=train_feed_fetcher,
            )
        if method == "GET" and raw_path.endswith("/journeys"):
            return _handle_list_journeys(event, ddb_table=ddb_table)
        if method == "GET" and "/journeys/" in raw_path:
            return _handle_get_journey(event, ddb_table=ddb_table)
        if method == "POST" and raw_path.endswith("/complete"):
            return _handle_complete_journey(
                event, ddb_table=ddb_table, events_client=eb_client
            )
        if method == "PATCH" and raw_path.endswith("/users/me/preferences"):
            return _handle_update_preferences(event, ddb_table=ddb_table)

        return _json_response(
            404,
            {
                "error": {
                    "code": "ROUTE_NOT_FOUND",
                    "message": f"Unsupported route: {method} {raw_path}",
                }
            },
        )

    return _handle_eventbridge(event, ddb_table=ddb_table)


if __name__ == "__main__":
    from unittest.mock import MagicMock

    store: dict[tuple[str, str], dict[str, Any]] = {}
    mock_table = MagicMock()

    mock_table.get_item.side_effect = lambda Key: (
        {"Item": store[(Key["pk"], Key["sk"])]}
        if (Key["pk"], Key["sk"]) in store
        else {}
    )
    mock_table.put_item.side_effect = lambda Item: store.__setitem__(
        (Item["pk"], Item["sk"]), Item
    ) or {}

    def _mock_query(**kwargs: Any) -> dict[str, Any]:
        expr = kwargs.get("KeyConditionExpression")
        if kwargs.get("IndexName") == "GSI1":
            target_gsi1pk = getattr(expr, "_values", [None, None])[1]
            return {
                "Items": [
                    v for v in store.values() if v.get("gsi1pk") == target_gsi1pk
                ]
            }
        vals = getattr(expr, "_values", [])
        pk_val = getattr(vals[0], "_values", [None, None])[1] if len(vals) >= 1 else None
        sk_prefix = getattr(vals[1], "_values", [None, None])[1] if len(vals) >= 2 else ""
        return {
            "Items": [
                v
                for (pk, sk), v in store.items()
                if pk == pk_val and sk.startswith(sk_prefix)
            ]
        }

    mock_table.query.side_effect = _mock_query

    mock_events = MagicMock()
    mock_events.put_events.return_value = {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-1"}]}

    # 1. Missing X-Session-Id -> 401
    unauth = lambda_handler(
        {"rawPath": "/api/v1/journeys", "requestContext": {"http": {"method": "GET"}}},
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert unauth["statusCode"] == 401

    # 2. POST /api/v1/journeys (2 legs) -> persists META + LEG#01 + LEG#02 + emits JourneyCreated
    create_res = lambda_handler(
        {
            "rawPath": "/api/v1/journeys",
            "headers": {"X-Session-Id": "sess-owner"},
            "body": json.dumps(
                {
                    "journeyId": "jrn-demo-1",
                    "legs": [
                        {
                            "trainNo": "12723",
                            "serviceDate": "2026-12-18",
                            "fromStationCode": "BZA",
                            "toStationCode": "SC",
                            "scheduledDeparture": "2026-12-18T05:00:00Z",
                            "scheduledArrival": "2026-12-18T09:00:00Z",
                        },
                        {
                            "trainNo": "12760",
                            "serviceDate": "2026-12-18",
                            "fromStationCode": "SC",
                            "toStationCode": "HYB",
                            "scheduledDeparture": "2026-12-18T09:30:00Z",
                            "scheduledArrival": "2026-12-18T10:15:00Z",
                        },
                    ],
                }
            ),
            "requestContext": {"http": {"method": "POST"}, "requestId": "req-1"},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert create_res["statusCode"] == 201
    assert ("JOURNEY#jrn-demo-1", "META") in store
    assert ("JOURNEY#jrn-demo-1", "LEG#01") in store
    assert ("JOURNEY#jrn-demo-1", "LEG#02") in store
    assert store[("JOURNEY#jrn-demo-1", "LEG#01")]["gsi1pk"] == "TRAIN#12723#2026-12-18"

    # 3. GET /api/v1/journeys and GET /api/v1/journeys/{id} (+ 403 ownership check)
    list_res = lambda_handler(
        {
            "rawPath": "/api/v1/journeys",
            "headers": {"X-Session-Id": "sess-owner"},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert list_res["statusCode"] == 200
    assert json.loads(list_res["body"])["meta"]["count"] == 1

    forbidden_res = lambda_handler(
        {
            "rawPath": "/api/v1/journeys/jrn-demo-1",
            "pathParameters": {"id": "jrn-demo-1"},
            "headers": {"X-Session-Id": "sess-other"},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert forbidden_res["statusCode"] == 403

    get_res = lambda_handler(
        {
            "rawPath": "/api/v1/journeys/jrn-demo-1",
            "pathParameters": {"id": "jrn-demo-1"},
            "headers": {"X-Session-Id": "sess-owner"},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert get_res["statusCode"] == 200
    assert len(json.loads(get_res["body"])["journey"]["legs"]) == 2

    # 4. EventBridge ConnectionRiskEvaluated -> AT_RISK, BookingConfirmed -> RECOVERING
    eb_risk = lambda_handler(
        {
            "detail-type": "ConnectionRiskEvaluated",
            "detail": {"journeyId": "jrn-demo-1", "overallRiskLevel": "HIGH_RISK"},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert eb_risk["journeyStatus"] == "AT_RISK"

    eb_book = lambda_handler(
        {
            "detail-type": "BookingConfirmed",
            "detail": {
                "journeyId": "jrn-demo-1",
                "rank": 1,
                "bookingRef": "IRCTC-777",
            },
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert eb_book["journeyStatus"] == "RECOVERING"

    # 5. PATCH /api/v1/users/me/preferences
    pref_res = lambda_handler(
        {
            "rawPath": "/api/v1/users/me/preferences",
            "headers": {"X-Session-Id": "sess-owner"},
            "body": json.dumps({"language": "hi", "gpsConsent": True}),
            "requestContext": {"http": {"method": "PATCH"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert pref_res["statusCode"] == 200
    assert json.loads(pref_res["body"])["preferences"]["language"] == "hi"

    # 6. POST /api/v1/journeys/{id}/complete -> COMPLETED + JourneyCompleted
    comp_res = lambda_handler(
        {
            "rawPath": "/api/v1/journeys/jrn-demo-1/complete",
            "pathParameters": {"id": "jrn-demo-1"},
            "headers": {"X-Session-Id": "sess-owner"},
            "body": json.dumps({"totalDelayMinutes": 12.0}),
            "requestContext": {"http": {"method": "POST"}, "requestId": "req-comp-1"},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert comp_res["statusCode"] == 200
    comp_body = json.loads(comp_res["body"])
    assert comp_body["journey"]["status"] == "COMPLETED"
    assert comp_body["stopGpsTracking"] is True

    published = [
        call.kwargs["Entries"][0]["DetailType"]
        for call in mock_events.put_events.call_args_list
    ]
    assert published == ["JourneyCreated", "JourneyCompleted"], published

    # 7. Missing TRAIN_FEED_API_KEY without explicit times -> 503 clear error (no hardcoded fallback)
    orig_key = os.environ.pop("TRAIN_FEED_API_KEY", None)
    try:
        missing_key_res = lambda_handler(
            {
                "rawPath": "/api/v1/journeys",
                "headers": {"X-Session-Id": "sess-owner"},
                "body": json.dumps(
                    {
                        "legs": [
                            {
                                "trainNo": "12951",
                                "serviceDate": "2026-12-21",
                                "fromStationCode": "MMCT",
                                "toStationCode": "KOTA",
                            }
                        ]
                    }
                ),
                "requestContext": {"http": {"method": "POST"}},
            },
            None,
            table=mock_table,
            events_client=mock_events,
        )
        assert missing_key_res["statusCode"] == 503
        assert json.loads(missing_key_res["body"])["error"]["code"] == "TRAIN_FEED_NOT_CONFIGURED"
    finally:
        if orig_key is not None:
            os.environ["TRAIN_FEED_API_KEY"] = orig_key

    # 8. Live RailCore lookup via train_feed_fetcher -> populates schedule & emits TelemetryIngested
    mock_live_events = MagicMock()
    mock_live_events.put_events.return_value = {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-2"}]}
    fake_fetcher = lambda **kw: LiveLegScheduleAndStatus(
        provider="RAILCORE",
        train_no=kw["train_no"],
        train_name="Tejas Rajdhani",
        service_date=kw["service_date"],
        from_station_code=kw["from_station_code"],
        to_station_code=kw["to_station_code"],
        scheduled_departure="2026-12-21T11:30:00Z",
        scheduled_arrival="2026-12-21T20:15:00Z",
        platform="3",
        delay_minutes=14.0,
        speed_kmph=92.0,
        latitude=25.22,
        longitude=75.87,
        current_station_code="KOTA",
        observed_at="2026-12-21T18:00:00Z",
    )
    live_create = lambda_handler(
        {
            "rawPath": "/api/v1/journeys",
            "headers": {"X-Session-Id": "sess-owner"},
            "body": json.dumps(
                {
                    "journeyId": "jrn-live-railcore",
                    "legs": [
                        {
                            "trainNo": "12951",
                            "serviceDate": "2026-12-21",
                            "fromStationCode": "MMCT",
                            "toStationCode": "KOTA",
                        }
                    ],
                }
            ),
            "requestContext": {"http": {"method": "POST"}},
        },
        None,
        table=mock_table,
        events_client=mock_live_events,
        train_feed_fetcher=fake_fetcher,
    )
    assert live_create["statusCode"] == 201
    live_pub = [c.kwargs["Entries"][0]["DetailType"] for c in mock_live_events.put_events.call_args_list]
    assert live_pub == ["JourneyCreated", "TelemetryIngested"], live_pub

    # 9. Overnight connecting leg 2 (+1 day retry): leg 1 arrives 23:30 IST (18:00Z) on 2026-12-21,
    #    leg 2 on 2026-12-21 departed at 16:00Z (<= leg 1 arr) -> retries 2026-12-22 -> succeeds
    mock_overnight_events = MagicMock()
    mock_overnight_events.put_events.return_value = {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-3"}]}
    seen_calls: list[tuple[str, str]] = []

    def _overnight_fetcher(**kw: Any) -> LiveLegScheduleAndStatus:
        seen_calls.append((kw["train_no"], kw["service_date"]))
        if kw["train_no"] == "12951":
            return LiveLegScheduleAndStatus(
                provider="RAILCORE",
                train_no="12951",
                train_name="Tejas Rajdhani",
                service_date=kw["service_date"],
                from_station_code="MMCT",
                to_station_code="KOTA",
                scheduled_departure="2026-12-21T11:30:00Z",
                scheduled_arrival="2026-12-21T18:00:00Z",  # 23:30 IST on 2026-12-21
                platform="2",
                delay_minutes=5.0,
                speed_kmph=90.0,
                latitude=25.22,
                longitude=75.87,
                current_station_code="KOTA",
                observed_at="2026-12-21T17:40:00Z",
            )
        # 12415 departs 16:00Z on given service_date
        sd = kw["service_date"]
        return LiveLegScheduleAndStatus(
            provider="RAILCORE",
            train_no="12415",
            train_name="Intercity Exp",
            service_date=sd,
            from_station_code="KOTA",
            to_station_code="NDLS",
            scheduled_departure=f"{sd}T16:00:00Z",
            scheduled_arrival=f"{sd}T22:00:00Z",
            platform="4",
            delay_minutes=0.0,
            speed_kmph=80.0,
            latitude=25.22,
            longitude=75.87,
            current_station_code="KOTA",
            observed_at="2026-12-21T17:40:00Z",
        )

    overnight_res = lambda_handler(
        {
            "rawPath": "/api/v1/journeys",
            "headers": {"X-Session-Id": "sess-owner"},
            "body": json.dumps(
                {
                    "journeyId": "jrn-overnight-1",
                    "legs": [
                        {
                            "trainNo": "12951",
                            "serviceDate": "2026-12-21",
                            "fromStationCode": "MMCT",
                            "toStationCode": "KOTA",
                        },
                        {
                            "trainNo": "12415",
                            "serviceDate": "2026-12-21",
                            "fromStationCode": "KOTA",
                            "toStationCode": "NDLS",
                        },
                    ],
                }
            ),
            "requestContext": {"http": {"method": "POST"}},
        },
        None,
        table=mock_table,
        events_client=mock_overnight_events,
        train_feed_fetcher=_overnight_fetcher,
    )
    assert overnight_res["statusCode"] == 201, overnight_res
    assert seen_calls == [
        ("12951", "2026-12-21"),
        ("12415", "2026-12-21"),
        ("12415", "2026-12-22"),
    ], seen_calls
    overnight_body = json.loads(overnight_res["body"])
    assert overnight_body["journey"]["legs"][1]["serviceDate"] == "2026-12-22"

    print(
        f"JOURNEY_HANDLER_SMOKE_TEST_OK | status_flow=ACTIVE->{eb_risk['journeyStatus']}->"
        f"{eb_book['journeyStatus']}->{comp_body['journey']['status']} | published={published} | live_pub={live_pub} | overnight={seen_calls}"
    )
