"""AWS Lambda handler for the recovery-planner slice.

Supports:
1. EventBridge triggers on catch-train-bus:
   - PlanBTriggerRequested
   - AlertEscalated
   - ConnectionRiskEvaluated (for HIGH_RISK, CRITICAL, MISSED)
   Generates ranked Plan B options, persists PLANB#<rank> under pk=JOURNEY#<jrn>,
   and emits PlanBGenerated to catch-train-bus.
2. HTTP API Gateway v2 routes:
   - GET /api/v1/journeys/{id}/alternatives (works at any risk level)
   - POST /api/v1/journeys/{id}/alternatives/select (-> CONSIDERING + IRCTC redirect URL)
   - POST /api/v1/journeys/{id}/alternatives/{pid}/confirm (-> BOOKED + BookingConfirmed)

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
        InvalidPlanBTransitionError,
        PlanBOption,
        PlanBRequest,
        build_irctc_redirect_url,
        format_utc,
        generate_ranked_plan_b,
        transition_plan_b_status,
    )
else:
    import domain as _domain

    InvalidPlanBTransitionError = _domain.InvalidPlanBTransitionError
    PlanBOption = _domain.PlanBOption
    PlanBRequest = _domain.PlanBRequest
    build_irctc_redirect_url = _domain.build_irctc_redirect_url
    format_utc = _domain.format_utc
    generate_ranked_plan_b = _domain.generate_ranked_plan_b
    transition_plan_b_status = _domain.transition_plan_b_status

from shared.schemas.dynamodb import PK, SK  # noqa: E402
from shared.schemas.events import EVENT_SCHEMA_VERSION, EVENT_SOURCE  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")

ACTIONABLE_RISK_LEVELS = frozenset({"HIGH_RISK", "CRITICAL", "MISSED"})
SUPPORTED_EVENT_TYPES = frozenset(
    {
        "PlanBTriggerRequested",
        "AlertEscalated",
        "ConnectionRiskEvaluated",
    }
)

PLAN_B_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days
PLAN_B_EXPIRY_HOURS = 4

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


def _extract_route_params(event: dict[str, Any]) -> tuple[str | None, str | None]:
    path_params = event.get("pathParameters") or {}
    journey_id = path_params.get("id") or path_params.get("journeyId")
    plan_id = path_params.get("pid") or path_params.get("planId")

    raw_path = str(event.get("rawPath") or event.get("path") or "")
    parts = [p for p in raw_path.split("/") if p]
    for idx, part in enumerate(parts):
        if part == "journeys" and idx + 1 < len(parts):
            journey_id = journey_id or parts[idx + 1]
        if part == "alternatives" and idx + 1 < len(parts):
            candidate = parts[idx + 1]
            if candidate not in {"select"}:
                plan_id = plan_id or candidate

    return (str(journey_id) if journey_id else None, str(plan_id) if plan_id else None)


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


def _option_to_dynamo_item(
    option: PlanBOption,
    *,
    now_iso: str,
    expires_at: str,
    ttl_epoch: int,
    created_at: str | None = None,
) -> dict[str, Any]:
    leg = {
        "legIndex": 0,
        "mode": option.mode,
        "trainNo": option.backup_train_no,
        "serviceDate": option.service_date,
        "operator": "Indian Railways" if option.mode == "RAIL" else "Multi-Modal",
        "fromStationCode": option.from_station_code,
        "toStationCode": option.to_station_code,
        "departureTime": option.departure_time,
        "arrivalTime": option.arrival_time,
        "platform": option.platform,
    }
    item: dict[str, Any] = {
        "pk": PK.journey(option.journey_id),
        "sk": SK.plan_b(option.rank),
        "entityType": "PLAN_B",
        "createdAt": created_at or now_iso,
        "updatedAt": now_iso,
        "ttl": ttl_epoch,
        "journeyId": option.journey_id,
        "planId": option.plan_id,
        "rank": option.rank,
        "strategy": option.strategy,
        "status": option.status,
        "summary": option.summary,
        "legs": [leg],
        "mode": option.mode,
        "fromStationCode": option.from_station_code,
        "toStationCode": option.to_station_code,
        "departureTime": option.departure_time,
        "arrivalTime": option.arrival_time,
        "originalTrainNo": option.original_train_no,
        "backupTrainNo": option.backup_train_no,
        "serviceDate": option.service_date,
        "platform": option.platform,
        "transferBufferMinutes": option.transfer_buffer_minutes,
        "totalDurationMinutes": option.total_duration_minutes,
        "arrivalDeltaMinutes": option.arrival_delta_minutes,
        "confidenceScore": option.confidence_score,
        "riskScore": option.risk_score,
        "seatAvailability": option.seat_availability,
        "irctcRedirectUrl": option.irctc_redirect_url,
        "tracksBothTrains": option.tracks_both_trains,
        "generatedAt": created_at or now_iso,
        "expiresAt": expires_at,
    }
    if option.estimated_cost_inr is not None:
        item["estimatedCost"] = {
            "amount": option.estimated_cost_inr,
            "currency": "INR",
        }
    if option.selected_at is not None:
        item["selectedAt"] = option.selected_at
    if option.booked_at is not None:
        item["bookedAt"] = option.booked_at
    if option.booking_ref is not None:
        item["bookingRef"] = option.booking_ref
    if option.pnr is not None:
        item["pnr"] = option.pnr
    return item


def _dynamo_item_to_option(item: dict[str, Any]) -> PlanBOption:
    clean = _from_dynamodb_decimal(item)
    legs = clean.get("legs") or [{}]
    leg0 = legs[0] if legs else {}
    est_cost = clean.get("estimatedCost") or {}

    from_stn = str(clean.get("fromStationCode") or leg0.get("fromStationCode") or "SC")
    to_stn = str(clean.get("toStationCode") or leg0.get("toStationCode") or "HYB")
    svc_date = str(clean.get("serviceDate") or leg0.get("serviceDate") or "2026-12-18")
    backup_train = clean.get("backupTrainNo") or leg0.get("trainNo")

    return PlanBOption(
        plan_id=str(clean["planId"]),
        journey_id=str(clean["journeyId"]),
        rank=int(clean["rank"]),
        strategy=clean.get("strategy", "ALTERNATE_TRAIN"),
        status=clean.get("status", "SUGGESTED"),
        summary=str(clean.get("summary") or ""),
        mode=clean.get("mode") or leg0.get("mode") or "RAIL",
        from_station_code=from_stn,
        to_station_code=to_stn,
        departure_time=str(clean.get("departureTime") or leg0.get("departureTime") or ""),
        arrival_time=str(clean.get("arrivalTime") or leg0.get("arrivalTime") or ""),
        original_train_no=clean.get("originalTrainNo"),
        backup_train_no=backup_train,
        service_date=svc_date,
        platform=clean.get("platform") or leg0.get("platform"),
        transfer_buffer_minutes=float(clean.get("transferBufferMinutes", 0.0)),
        total_duration_minutes=float(clean.get("totalDurationMinutes", 0.0)),
        arrival_delta_minutes=float(clean.get("arrivalDeltaMinutes", 0.0)),
        confidence_score=float(clean.get("confidenceScore", 0.8)),
        risk_score=float(clean.get("riskScore", 0.2)),
        seat_availability=clean.get("seatAvailability", "AVAILABLE"),
        estimated_cost_inr=(
            float(est_cost["amount"]) if est_cost.get("amount") is not None else None
        ),
        irctc_redirect_url=str(
            clean.get("irctcRedirectUrl")
            or build_irctc_redirect_url(
                from_station_code=from_stn,
                to_station_code=to_stn,
                service_date=svc_date,
                train_no=backup_train,
            )
        ),
        tracks_both_trains=bool(clean.get("tracksBothTrains", clean.get("status") != "BOOKED")),
        selected_at=clean.get("selectedAt"),
        booked_at=clean.get("bookedAt"),
        booking_ref=clean.get("bookingRef"),
        pnr=clean.get("pnr"),
    )


def _item_to_dto(item: dict[str, Any]) -> dict[str, Any]:
    clean = _from_dynamodb_decimal(item)
    return {
        k: v
        for k, v in clean.items()
        if k not in {"pk", "sk", "gsi1pk", "gsi1sk", "entityType", "createdAt", "updatedAt", "ttl"}
    }


def _build_plan_b_request_from_journey(
    *,
    journey_id: str,
    journey_item: dict[str, Any],
    risk_item: dict[str, Any],
    now_iso: str,
    critical_leg_index: int | None = None,
) -> PlanBRequest:
    legs: list[dict[str, Any]] = list(journey_item.get("legs") or [])
    if len(legs) >= 2:
        idx = (
            critical_leg_index
            if critical_leg_index is not None
            else int(risk_item.get("criticalLegIndex", 0))
        )
        idx = max(0, min(idx, len(legs) - 2))
        inbound = legs[idx]
        outbound = legs[idx + 1]
        from_stn = str(outbound.get("fromStationCode") or inbound.get("toStationCode") or "SC")
        to_stn = str(journey_item.get("destinationStationCode") or outbound.get("toStationCode") or "HYB")
        orig_train = outbound.get("trainNo")
        orig_arr = str(
            journey_item.get("arrivalTime")
            or outbound.get("scheduledArrival")
            or now_iso
        )
        proj_a1 = str(
            risk_item.get("projectedArrivalA1")
            or inbound.get("scheduledArrival")
            or now_iso
        )
        req_transfer = float(risk_item.get("requiredTransferMinutes", 10.0))
    elif len(legs) == 1:
        leg0 = legs[0]
        from_stn = str(leg0.get("fromStationCode") or "BZA")
        to_stn = str(leg0.get("toStationCode") or "SC")
        orig_train = leg0.get("trainNo")
        orig_arr = str(leg0.get("scheduledArrival") or now_iso)
        proj_a1 = now_iso
        req_transfer = 10.0
    else:
        from_stn = str(journey_item.get("originStationCode") or "SC")
        to_stn = str(journey_item.get("destinationStationCode") or "HYB")
        orig_train = None
        orig_arr = str(journey_item.get("arrivalTime") or now_iso)
        proj_a1 = now_iso
        req_transfer = 10.0

    return PlanBRequest(
        journey_id=journey_id,
        from_station_code=from_stn,
        to_station_code=to_stn,
        original_train_no=str(orig_train) if orig_train else None,
        original_scheduled_arrival=orig_arr,
        projected_arrival_a1=proj_a1,
        evaluated_at=now_iso,
        required_transfer_minutes=req_transfer,
    )


def _generate_and_persist_plan_b(
    *,
    ddb_table: Any,
    events_client: Any | None,
    journey_id: str,
    trigger_reason: str,
    correlation_id: str,
    now_dt: datetime,
    critical_leg_index: int | None = None,
    emit_event: bool = True,
) -> list[dict[str, Any]]:
    now_iso = format_utc(now_dt)
    expires_at = format_utc(now_dt + timedelta(hours=PLAN_B_EXPIRY_HOURS))
    ttl_epoch = int(now_dt.timestamp()) + PLAN_B_TTL_SECONDS

    journey_item = _from_dynamodb_decimal(
        ddb_table.get_item(
            Key={"pk": PK.journey(journey_id), "sk": SK.meta()}
        ).get("Item")
        or {}
    )
    risk_item = _from_dynamodb_decimal(
        ddb_table.get_item(
            Key={"pk": PK.journey(journey_id), "sk": SK.risk_latest()}
        ).get("Item")
        or {}
    )

    req = _build_plan_b_request_from_journey(
        journey_id=journey_id,
        journey_item=journey_item,
        risk_item=risk_item,
        now_iso=now_iso,
        critical_leg_index=critical_leg_index,
    )
    options = generate_ranked_plan_b(req)

    stored_items: list[dict[str, Any]] = []
    for opt in options:
        item = _option_to_dynamo_item(
            opt,
            now_iso=now_iso,
            expires_at=expires_at,
            ttl_epoch=ttl_epoch,
        )
        ddb_table.put_item(Item=_to_dynamodb_decimal(item))
        stored_items.append(item)

    if emit_event and events_client is not None and stored_items:
        _publish_event(
            events_client,
            detail_type="PlanBGenerated",
            journey_id=journey_id,
            correlation_id=correlation_id,
            occurred_at=now_iso,
            detail={
                "journeyId": journey_id,
                "generatedAt": now_iso,
                "triggerReason": trigger_reason,
                "criticalLegIndex": critical_leg_index,
                "options": [_item_to_dto(it) for it in stored_items],
                "expiresAt": expires_at,
            },
        )

    return stored_items


def _query_plan_b_items(ddb_table: Any, journey_id: str) -> list[dict[str, Any]]:
    resp = ddb_table.query(
        KeyConditionExpression=Key("pk").eq(PK.journey(journey_id))
        & Key("sk").begins_with("PLANB#"),
    )
    items = list(resp.get("Items") or [])
    items.sort(key=lambda it: int(_from_dynamodb_decimal(it.get("rank", 99))))
    return items


def _unwrap_eventbridge(event: dict[str, Any]) -> tuple[str, dict[str, Any], str, str]:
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
        correlation_id = str(
            raw_detail.get("correlationId") or event.get("id") or uuid.uuid4()
        )
        occurred_at = str(
            raw_detail.get("occurredAt")
            or event.get("time")
            or format_utc(datetime.now(timezone.utc))
        )
        return detail_type, raw_detail["detail"], correlation_id, occurred_at

    correlation_id = str(
        event.get("correlationId")
        or raw_detail.get("correlationId")
        or event.get("id")
        or uuid.uuid4()
    )
    occurred_at = str(
        event.get("occurredAt")
        or event.get("time")
        or raw_detail.get("evaluatedAt")
        or raw_detail.get("escalatedAt")
        or format_utc(datetime.now(timezone.utc))
    )
    return detail_type, raw_detail, correlation_id, occurred_at


def _handle_eventbridge(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    events_client: Any,
) -> dict[str, Any]:
    detail_type, detail, correlation_id, _ = _unwrap_eventbridge(event)
    if detail_type not in SUPPORTED_EVENT_TYPES:
        return {
            "status": "ignored",
            "reason": f"Unsupported detailType: {detail_type}",
        }

    if detail_type == "ConnectionRiskEvaluated":
        risk_level = str(detail.get("overallRiskLevel") or "")
        if risk_level not in ACTIONABLE_RISK_LEVELS:
            return {
                "status": "ignored",
                "reason": f"Risk level {risk_level} does not auto-trigger Plan B",
            }

    journey_id = str(detail.get("journeyId") or event.get("journeyId") or "")
    if not journey_id:
        return {"status": "ignored", "reason": "Missing journeyId"}

    now_dt = datetime.now(timezone.utc)
    trigger_reason = str(detail.get("triggerReason") or detail_type)
    crit_leg = detail.get("criticalLegIndex")

    items = _generate_and_persist_plan_b(
        ddb_table=ddb_table,
        events_client=events_client,
        journey_id=journey_id,
        trigger_reason=trigger_reason,
        correlation_id=correlation_id,
        now_dt=now_dt,
        critical_leg_index=int(crit_leg) if crit_leg is not None else None,
        emit_event=True,
    )
    return {
        "status": "ok",
        "detailType": detail_type,
        "journeyId": journey_id,
        "generatedCount": len(items),
        "planIds": [it["planId"] for it in items],
    }


def _handle_get_alternatives(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    journey_id, _ = _extract_route_params(event)
    if not journey_id:
        return _json_response(
            400, {"error": {"code": "BAD_REQUEST", "message": "Missing journey id."}}
        )

    items = _query_plan_b_items(ddb_table, journey_id)
    if not items:
        # Allowed at ANY risk level: generate on demand for passenger preview
        items = _generate_and_persist_plan_b(
            ddb_table=ddb_table,
            events_client=None,
            journey_id=journey_id,
            trigger_reason="ON_DEMAND_PREVIEW",
            correlation_id=str(
                (event.get("requestContext") or {}).get("requestId") or uuid.uuid4()
            ),
            now_dt=datetime.now(timezone.utc),
            emit_event=False,
        )

    alternatives = [_item_to_dto(it) for it in items]
    return _json_response(
        200,
        {
            "journeyId": journey_id,
            "alternatives": alternatives,
        },
    )


def _find_plan_item(
    items: list[dict[str, Any]],
    *,
    plan_id: str | None = None,
    rank: int | None = None,
) -> dict[str, Any] | None:
    for item in items:
        if plan_id and str(item.get("planId")) == plan_id:
            return item
        if rank is not None and int(_from_dynamodb_decimal(item.get("rank", -1))) == rank:
            return item
    return None


def _handle_select_alternative(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    journey_id, _ = _extract_route_params(event)
    if not journey_id:
        return _json_response(
            400, {"error": {"code": "BAD_REQUEST", "message": "Missing journey id."}}
        )

    body = _parse_json_body(event)
    plan_id = str(body["planId"]) if body.get("planId") else None
    rank = int(body["rank"]) if body.get("rank") is not None else None
    if not plan_id and rank is None:
        return _json_response(
            400,
            {
                "error": {
                    "code": "BAD_REQUEST",
                    "message": "Provide planId or rank to select an alternative.",
                }
            },
        )

    items = _query_plan_b_items(ddb_table, journey_id)
    target = _find_plan_item(items, plan_id=plan_id, rank=rank)
    if not target:
        return _json_response(
            404,
            {
                "error": {
                    "code": "ALTERNATIVE_NOT_FOUND",
                    "message": f"Plan B alternative not found for journey {journey_id}.",
                }
            },
        )

    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc(now_dt)
    ttl_epoch = int(now_dt.timestamp()) + PLAN_B_TTL_SECONDS
    option = _dynamo_item_to_option(target)

    try:
        updated_opt = transition_plan_b_status(option, "CONSIDERING", at_utc=now_iso)
    except InvalidPlanBTransitionError as exc:
        return _json_response(
            409, {"error": {"code": "INVALID_STATE_TRANSITION", "message": str(exc)}}
        )

    updated_item = _option_to_dynamo_item(
        updated_opt,
        now_iso=now_iso,
        expires_at=str(target.get("expiresAt") or now_iso),
        ttl_epoch=ttl_epoch,
        created_at=target.get("createdAt"),
    )
    ddb_table.put_item(Item=_to_dynamodb_decimal(updated_item))

    return _json_response(
        200,
        {
            "alternative": _item_to_dto(updated_item),
            "redirectUrl": updated_opt.irctc_redirect_url,
            "tracksBothTrains": updated_opt.tracks_both_trains,
        },
    )


def _handle_confirm_alternative(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    events_client: Any,
) -> dict[str, Any]:
    journey_id, plan_id_param = _extract_route_params(event)
    body = _parse_json_body(event)
    plan_id = plan_id_param or (str(body["planId"]) if body.get("planId") else None)
    if not journey_id or not plan_id:
        return _json_response(
            400,
            {
                "error": {
                    "code": "BAD_REQUEST",
                    "message": "Missing journey id or plan id.",
                }
            },
        )

    items = _query_plan_b_items(ddb_table, journey_id)
    target = _find_plan_item(items, plan_id=plan_id)
    if not target:
        return _json_response(
            404,
            {
                "error": {
                    "code": "ALTERNATIVE_NOT_FOUND",
                    "message": f"Plan B {plan_id} not found for journey {journey_id}.",
                }
            },
        )

    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc(now_dt)
    ttl_epoch = int(now_dt.timestamp()) + PLAN_B_TTL_SECONDS
    option = _dynamo_item_to_option(target)

    headers = {
        str(k).lower(): str(v)
        for k, v in (event.get("headers") or {}).items()
        if v is not None
    }
    actor_id = str(body.get("actorId") or headers.get("x-session-id") or "anonymous")
    booking_ref = str(
        body.get("bookingRef") or f"IRCTC-{option.plan_id[-6:].upper()}"
    )
    pnr = str(body["pnr"]) if body.get("pnr") else None

    try:
        booked_opt = transition_plan_b_status(
            option,
            "BOOKED",
            at_utc=now_iso,
            booking_ref=booking_ref,
            pnr=pnr,
        )
    except InvalidPlanBTransitionError as exc:
        return _json_response(
            409, {"error": {"code": "INVALID_STATE_TRANSITION", "message": str(exc)}}
        )

    updated_item = _option_to_dynamo_item(
        booked_opt,
        now_iso=now_iso,
        expires_at=str(target.get("expiresAt") or now_iso),
        ttl_epoch=ttl_epoch,
        created_at=target.get("createdAt"),
    )
    ddb_table.put_item(Item=_to_dynamodb_decimal(updated_item))

    # Update Journey META if present
    journey_item = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.meta()}
    ).get("Item")
    if journey_item:
        updated_journey = dict(_from_dynamodb_decimal(journey_item))
        updated_journey.update(
            {
                "activePlanBRank": booked_opt.rank,
                "bookingRef": booking_ref,
                "status": "RECOVERING",
                "updatedAt": now_iso,
            }
        )
        ddb_table.put_item(Item=_to_dynamodb_decimal(updated_journey))

    correlation_id = str(
        (event.get("requestContext") or {}).get("requestId") or uuid.uuid4()
    )
    _publish_event(
        events_client,
        detail_type="BookingConfirmed",
        journey_id=journey_id,
        correlation_id=correlation_id,
        occurred_at=now_iso,
        detail={
            "journeyId": journey_id,
            "planId": booked_opt.plan_id,
            "rank": booked_opt.rank,
            "bookingRef": booking_ref,
            "pnr": pnr,
            "confirmedAt": now_iso,
            "confirmedBy": actor_id,
            "legs": updated_item["legs"],
        },
    )

    return _json_response(
        200,
        {
            "alternative": _item_to_dto(updated_item),
            "bookingRef": booking_ref,
            "tracksBothTrains": booked_opt.tracks_both_trains,
        },
    )


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    events_client: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for EventBridge and HTTP API Gateway v2."""
    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)

    if _is_http_event(event):
        method, raw_path = _http_method_and_path(event)
        if method == "GET" and raw_path.endswith("/alternatives"):
            return _handle_get_alternatives(event, ddb_table=ddb_table)
        if method == "POST" and raw_path.endswith("/alternatives/select"):
            return _handle_select_alternative(event, ddb_table=ddb_table)
        if method == "POST" and raw_path.endswith("/confirm"):
            return _handle_confirm_alternative(
                event, ddb_table=ddb_table, events_client=eb_client
            )
        return _json_response(
            404,
            {
                "error": {
                    "code": "ROUTE_NOT_FOUND",
                    "message": f"Unsupported route: {method} {raw_path}",
                }
            },
        )

    return _handle_eventbridge(
        event, ddb_table=ddb_table, events_client=eb_client
    )


if __name__ == "__main__":
    from unittest.mock import MagicMock

    store: dict[tuple[str, str], dict[str, Any]] = {
        ("JOURNEY#jrn-demo-1", "META"): {
            "pk": "JOURNEY#jrn-demo-1",
            "sk": "META",
            "entityType": "JOURNEY",
            "journeyId": "jrn-demo-1",
            "userId": "usr-1",
            "status": "AT_RISK",
            "originStationCode": "BZA",
            "destinationStationCode": "HYB",
            "arrivalTime": "2026-12-18T11:30:00Z",
            "legs": [
                {
                    "legIndex": 0,
                    "trainNo": "12723",
                    "serviceDate": "2026-12-18",
                    "fromStationCode": "BZA",
                    "toStationCode": "SC",
                    "scheduledDeparture": "2026-12-18T05:00:00Z",
                    "scheduledArrival": "2026-12-18T09:00:00Z",
                },
                {
                    "legIndex": 1,
                    "trainNo": "12760",
                    "serviceDate": "2026-12-18",
                    "fromStationCode": "SC",
                    "toStationCode": "HYB",
                    "scheduledDeparture": "2026-12-18T09:20:00Z",
                    "scheduledArrival": "2026-12-18T10:15:00Z",
                },
            ],
        }
    }

    mock_table = MagicMock()
    mock_table.get_item.side_effect = lambda Key: (
        {"Item": store[(Key["pk"], Key["sk"])]}
        if (Key["pk"], Key["sk"]) in store
        else {}
    )
    mock_table.put_item.side_effect = lambda Item: store.__setitem__(
        (Item["pk"], Item["sk"]), Item
    ) or {}
    mock_table.query.side_effect = lambda **kwargs: {
        "Items": [
            v
            for (pk, sk), v in store.items()
            if pk == "JOURNEY#jrn-demo-1" and sk.startswith("PLANB#")
        ]
    }

    mock_events = MagicMock()
    mock_events.put_events.return_value = {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-1"}]}

    # 1. EventBridge ConnectionRiskEvaluated (HIGH_RISK) -> persists PLANB# + emits PlanBGenerated
    eb_res = lambda_handler(
        {
            "id": "evt-risk-planb-1",
            "detail-type": "ConnectionRiskEvaluated",
            "detail": {
                "journeyId": "jrn-demo-1",
                "overallRiskLevel": "HIGH_RISK",
                "criticalLegIndex": 0,
            },
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert eb_res["status"] == "ok" and eb_res["generatedCount"] >= 3, eb_res
    top_plan_id = eb_res["planIds"][0]

    # 2. GET /api/v1/journeys/{id}/alternatives
    get_res = lambda_handler(
        {
            "rawPath": "/api/v1/journeys/jrn-demo-1/alternatives",
            "pathParameters": {"id": "jrn-demo-1"},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert get_res["statusCode"] == 200
    alts = json.loads(get_res["body"])["alternatives"]
    assert len(alts) == eb_res["generatedCount"]

    # 3. POST /api/v1/journeys/{id}/alternatives/select -> CONSIDERING + IRCTC URL
    sel_res = lambda_handler(
        {
            "rawPath": "/api/v1/journeys/jrn-demo-1/alternatives/select",
            "pathParameters": {"id": "jrn-demo-1"},
            "body": json.dumps({"planId": top_plan_id}),
            "requestContext": {"http": {"method": "POST"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert sel_res["statusCode"] == 200
    sel_body = json.loads(sel_res["body"])
    assert sel_body["alternative"]["status"] == "CONSIDERING"
    assert sel_body["tracksBothTrains"] is True
    assert "irctc.co.in" in sel_body["redirectUrl"]

    # 4. POST /api/v1/journeys/{id}/alternatives/{pid}/confirm -> BOOKED + BookingConfirmed
    conf_res = lambda_handler(
        {
            "rawPath": f"/api/v1/journeys/jrn-demo-1/alternatives/{top_plan_id}/confirm",
            "pathParameters": {"id": "jrn-demo-1", "pid": top_plan_id},
            "headers": {"X-Session-Id": "sess-123"},
            "body": json.dumps({"pnr": "4512987654"}),
            "requestContext": {"http": {"method": "POST"}, "requestId": "req-conf-1"},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert conf_res["statusCode"] == 200
    conf_body = json.loads(conf_res["body"])
    assert conf_body["alternative"]["status"] == "BOOKED"
    assert conf_body["tracksBothTrains"] is False
    assert store[("JOURNEY#jrn-demo-1", "META")]["status"] == "RECOVERING"

    published = [
        call.kwargs["Entries"][0]["DetailType"]
        for call in mock_events.put_events.call_args_list
    ]
    assert published == ["PlanBGenerated", "BookingConfirmed"], published

    print(
        f"RECOVERY_HANDLER_SMOKE_TEST_OK | generated={eb_res['generatedCount']} | "
        f"top={top_plan_id} | published={published}"
    )
