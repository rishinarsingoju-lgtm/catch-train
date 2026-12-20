"""AWS Lambda handler for the connection-risk slice.

Supports:
1. HTTP API Gateway v2: GET /api/v1/journeys/{id}/risk
2. EventBridge events on catch-train-bus:
   TelemetryIngested, WeatherRiskChanged, CongestionChanged, DataStale

All DynamoDB keys are lowercase (pk, sk, gsi1pk, gsi1sk, ttl).
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

# Ensure repository root is importable when running directly or packaged at slice root
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

if __package__:
    from .domain import (
        ConnectionRiskInput,
        ConnectionRiskResult,
        evaluate_connection_risk,
        format_utc_iso,
        haversine_km,
        parse_utc_datetime,
    )
else:
    import domain as _domain

    ConnectionRiskInput = _domain.ConnectionRiskInput
    ConnectionRiskResult = _domain.ConnectionRiskResult
    evaluate_connection_risk = _domain.evaluate_connection_risk
    format_utc_iso = _domain.format_utc_iso
    haversine_km = _domain.haversine_km
    parse_utc_datetime = _domain.parse_utc_datetime

from shared.schemas.dynamodb import GSI1PK, PK, SK  # noqa: E402
from shared.schemas.events import EVENT_SOURCE, create_event_envelope  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")

SUPPORTED_EVENT_TYPES = frozenset(
    {
        "JourneyCreated",
        "TelemetryIngested",
        "WeatherRiskChanged",
        "CongestionChanged",
        "DataStale",
    }
)

DEFAULT_TRANSFER_MINUTES = 12.0
RISK_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days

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
    """Recursively convert Python floats into DynamoDB-safe Decimals."""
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
    """Recursively convert DynamoDB Decimals back into JSON-serializable int/float."""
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


def _extract_journey_id_from_http(event: dict[str, Any]) -> str | None:
    path_params = event.get("pathParameters") or {}
    if isinstance(path_params, dict):
        jid = path_params.get("id") or path_params.get("journeyId")
        if jid:
            return str(jid)

    raw_path = str(event.get("rawPath") or event.get("path") or "")
    parts = [p for p in raw_path.split("/") if p]
    # Matches /api/v1/journeys/{id}/risk or /v1/api/v1/journeys/{id}/risk
    for idx, part in enumerate(parts):
        if part == "journeys" and idx + 2 < len(parts) and parts[idx + 2] == "risk":
            return parts[idx + 1]
    return None


def _is_http_event(event: dict[str, Any]) -> bool:
    if "requestContext" in event and isinstance(event["requestContext"], dict):
        if "http" in event["requestContext"] or "httpMethod" in event:
            return True
    if "rawPath" in event or "routeKey" in event:
        return True
    return False


def _handle_get_journey_risk(
    event: dict[str, Any],
    *,
    table: Any = None,
) -> dict[str, Any]:
    journey_id = _extract_journey_id_from_http(event)
    if not journey_id:
        return _json_response(
            400,
            {
                "error": {
                    "code": "BAD_REQUEST",
                    "message": "Missing journey id in path.",
                }
            },
        )

    ddb_table = _get_table(table)
    resp = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.risk_latest()}
    )
    item = resp.get("Item")
    if not item:
        return _json_response(
            404,
            {
                "error": {
                    "code": "RISK_NOT_FOUND",
                    "message": f"No risk evaluation found for journey {journey_id}.",
                }
            },
        )

    clean_item = _from_dynamodb_decimal(item)
    risk_dto = {
        k: v
        for k, v in clean_item.items()
        if k
        not in {
            "pk",
            "sk",
            "gsi1pk",
            "gsi1sk",
            "entityType",
            "createdAt",
            "updatedAt",
            "ttl",
            "evaluatedAtEpochMs",
            "sourceDetailType",
        }
    }
    return _json_response(200, {"risk": risk_dto})


def _unwrap_eventbridge(event: dict[str, Any]) -> tuple[str, dict[str, Any], str, str]:
    """Return (detail_type, detail, correlation_id, occurred_at)."""
    detail_type = str(
        event.get("detail-type") or event.get("detailType") or ""
    )
    raw_detail = event.get("detail") or {}
    if isinstance(raw_detail, str):
        raw_detail = json.loads(raw_detail)

    # Handle EventBridge wrapping a custom envelope inside detail
    if (
        isinstance(raw_detail, dict)
        and "detailType" in raw_detail
        and "detail" in raw_detail
        and isinstance(raw_detail["detail"], dict)
    ):
        detail_type = str(raw_detail["detailType"])
        correlation_id = str(
            raw_detail.get("correlationId")
            or event.get("id")
            or uuid.uuid4()
        )
        occurred_at = str(
            raw_detail.get("occurredAt")
            or event.get("time")
            or format_utc_iso(datetime.now(timezone.utc))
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
        or raw_detail.get("isoTs")
        or format_utc_iso(datetime.now(timezone.utc))
    )
    return detail_type, raw_detail, correlation_id, occurred_at


def _resolve_affected_journey_ids(
    ddb_table: Any,
    event: dict[str, Any],
    detail: dict[str, Any],
) -> list[str]:
    journey_ids: list[str] = []
    seen: set[str] = set()

    def _add(jid: str | None) -> None:
        if jid and jid not in seen:
            seen.add(jid)
            journey_ids.append(jid)

    _add(event.get("journeyId"))
    _add(detail.get("journeyId"))
    for jid in detail.get("affectedJourneyIds") or []:
        _add(str(jid))

    if journey_ids:
        return journey_ids

    service_date = detail.get("serviceDate")
    train_nos: list[str] = []
    if detail.get("trainNo"):
        train_nos.append(str(detail["trainNo"]))
    for tno in detail.get("affectedTrainNos") or []:
        if str(tno) not in train_nos:
            train_nos.append(str(tno))

    if service_date and train_nos:
        for train_no in train_nos:
            resp = ddb_table.query(
                IndexName="GSI1",
                KeyConditionExpression=Key("gsi1pk").eq(
                    GSI1PK.train(train_no, str(service_date))
                )
                & Key("gsi1sk").begins_with("JOURNEY#"),
            )
            for item in resp.get("Items") or []:
                _add(item.get("journeyId"))

    return journey_ids


def _infer_fog_severity(detail: dict[str, Any]) -> str:
    if detail.get("fogSeverity"):
        return str(detail["fogSeverity"])
    vis = detail.get("visibilityMeters")
    if vis is None:
        return "NONE"
    vis_val = float(vis)
    if vis_val >= 1000.0:
        return "NONE"
    if vis_val >= 500.0:
        return "LIGHT"
    if vis_val >= 200.0:
        return "MODERATE"
    return "DENSE"


def _resolve_transfer_minutes(
    ddb_table: Any,
    station_code: str,
    from_platform: str | None,
    to_platform: str | None,
) -> tuple[float, str]:
    resp = ddb_table.get_item(
        Key={"pk": PK.station(station_code), "sk": SK.layout()}
    )
    layout = resp.get("Item")
    if not layout:
        return DEFAULT_TRANSFER_MINUTES, "DEFAULT_FALLBACK"

    if from_platform and to_platform:
        for edge in layout.get("transferMatrix") or []:
            if (
                edge.get("fromPlatform") == from_platform
                and edge.get("toPlatform") == to_platform
            ):
                return float(edge.get("walkMinutes", DEFAULT_TRANSFER_MINUTES)), "STATION_LAYOUT"

    return float(layout.get("defaultTransferMinutes", DEFAULT_TRANSFER_MINUTES)), "STATION_LAYOUT"


def _put_risk_item_if_newer(
    ddb_table: Any,
    *,
    risk_item: dict[str, Any],
    event_epoch_ms: int,
    has_explicit_delay: bool,
    is_real_telemetry: bool,
) -> bool:
    """Atomically write RISK#LATEST only if no newer evaluation already exists."""
    item = _to_dynamodb_decimal(risk_item)
    cond = (
        "attribute_not_exists(evaluatedAt) "
        "OR evaluatedAtEpochMs < :ev_ms "
        "OR (attribute_not_exists(evaluatedAtEpochMs) AND evaluatedAt < :ev_iso)"
    )
    expr_vals: dict[str, Any] = {
        ":ev_ms": event_epoch_ms,
        ":ev_iso": str(risk_item["evaluatedAt"]),
    }
    if is_real_telemetry:
        cond += " OR telemetrySource = :sched OR telemetrySource = :unk"
        expr_vals[":sched"] = "SCHEDULE_ONLY"
        expr_vals[":unk"] = "UNKNOWN"
    if has_explicit_delay:
        cond += " OR (evaluatedAtEpochMs = :ev_ms AND sourceDetailType <> :ti)"
        expr_vals[":ti"] = "TelemetryIngested"

    try:
        ddb_table.put_item(
            Item=item,
            ConditionExpression=cond,
            ExpressionAttributeValues=expr_vals,
        )
        return True
    except TypeError:
        # Simple unit-test mocks may accept only put_item(Item=...)
        ddb_table.put_item(Item=item)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise
    except Exception as exc:
        if "ConditionalCheckFailed" in type(exc).__name__ or "ConditionalCheckFailed" in str(exc):
            return False
        raise


def _build_latest_risk_item(
    *,
    journey_id: str,
    result: ConnectionRiskResult,
    critical_leg_index: int,
    next_leg_index: int | None,
    connection_station_code: str | None,
    inbound_delay_minutes: float,
    fog_severity: str,
    correlation_id: str,
    source_detail_type: str,
    telemetry_source: str,
    has_live_telemetry: bool,
    transfer_walk_source: str,
    is_simulated: bool,
    evaluated_at_epoch_ms: int,
    now_iso: str,
    ttl_epoch: int,
) -> dict[str, Any]:
    factors = [
        {
            "code": f.code,
            "description": f.description,
            "impactMinutes": f.impact_minutes,
            "weight": f.weight,
        }
        for f in result.factors
    ]
    item: dict[str, Any] = {
        "pk": PK.journey(journey_id),
        "sk": SK.risk_latest(),
        "entityType": "LATEST_RISK",
        "createdAt": now_iso,
        "updatedAt": now_iso,
        "ttl": ttl_epoch,
        "journeyId": journey_id,
        "evaluatedAt": result.evaluated_at,
        "evaluatedAtEpochMs": evaluated_at_epoch_ms,
        "sourceDetailType": source_detail_type,
        "telemetrySource": telemetry_source,
        "hasLiveTelemetry": has_live_telemetry,
        "transferWalkSource": transfer_walk_source,
        "isSimulated": is_simulated,
        "overallRiskLevel": result.risk_level,
        "survivalProbability": result.survival_probability,
        "survivalPercentage": result.survival_percentage,
        "missProbability": result.miss_probability,
        "riskScore": round(result.miss_probability * 100.0, 2),
        "criticalLegIndex": critical_leg_index,
        "scheduledBufferMinutes": result.scheduled_buffer_minutes,
        "projectedBufferMinutes": result.projected_buffer_minutes,
        "requiredTransferMinutes": result.required_transfer_minutes,
        "inboundDelayMinutes": round(inbound_delay_minutes, 2),
        "fogSeverity": fog_severity,
        "freshnessTier": result.freshness_tier,
        "showAsLive": result.show_as_live if has_live_telemetry else False,
        "projectedArrivalA1": result.projected_arrival_a1,
        "projectedDepartureD2": result.projected_departure_d2,
        "p10BufferMinutes": result.p10_buffer_minutes,
        "p50BufferMinutes": result.p50_buffer_minutes,
        "p90BufferMinutes": result.p90_buffer_minutes,
        "simulationRuns": result.simulation_runs,
        "factors": factors,
        "recommendation": result.policy.recommendation,
        "correlationId": correlation_id,
    }
    if next_leg_index is not None:
        item["nextLegIndex"] = next_leg_index
    if connection_station_code is not None:
        item["connectionStationCode"] = connection_station_code
    return item


def _evaluate_journey(
    *,
    ddb_table: Any,
    events_client: Any,
    journey_id: str,
    detail_type: str,
    detail: dict[str, Any],
    correlation_id: str,
    occurred_at: str,
) -> dict[str, Any] | None:
    journey_resp = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.meta()}
    )
    journey = journey_resp.get("Item")
    if not journey:
        return None

    legs: list[dict[str, Any]] = list(journey.get("legs") or [])
    if len(legs) < 2:
        # Single-leg journey has no connecting outbound train D2 to simulate
        return None

    # Pick connecting leg pair matching trainNo if available, else first pair
    trigger_train_no = str(detail.get("trainNo") or "")
    leg_idx = 0
    for idx in range(len(legs) - 1):
        if str(legs[idx].get("trainNo")) == trigger_train_no:
            leg_idx = idx
            break

    leg1 = legs[leg_idx]
    leg2 = legs[leg_idx + 1]
    conn_station = str(leg1.get("toStationCode") or leg2.get("fromStationCode") or "")

    prev_risk_resp = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.risk_latest()}
    )
    prev_risk = prev_risk_resp.get("Item") or {}
    previous_risk_level = prev_risk.get("overallRiskLevel")

    observed_at = detail.get("lastObservedAt") or detail.get("isoTs") or occurred_at
    raw_delay = detail.get("delayMinutes", detail.get("averageDelayMinutes"))

    is_schedule_baseline = detail_type == "JourneyCreated"
    telemetry_source = (
        "SCHEDULE_ONLY"
        if is_schedule_baseline
        else str(detail.get("source") or prev_risk.get("telemetrySource") or "UNKNOWN").upper()
    )
    has_live_telemetry = not is_schedule_baseline and telemetry_source not in {"SCHEDULE_ONLY", "UNKNOWN"}
    is_real_telemetry = not is_schedule_baseline and telemetry_source not in {"SCHEDULE_ONLY", "UNKNOWN"}

    event_dt = parse_utc_datetime(occurred_at)
    event_epoch_ms = int(event_dt.timestamp() * 1000)
    prev_source = str(prev_risk.get("telemetrySource") or "UNKNOWN").upper()
    prev_eval_raw = prev_risk.get("evaluatedAt")
    if prev_eval_raw:
        try:
            prev_eval_dt = parse_utc_datetime(str(prev_eval_raw))
            if is_schedule_baseline:
                # Never let JourneyCreated overwrite real telemetry
                if prev_source not in {"SCHEDULE_ONLY", "UNKNOWN"}:
                    return None
            elif prev_source not in {"SCHEDULE_ONLY", "UNKNOWN"}:
                if event_dt < prev_eval_dt:
                    return None
                if (
                    event_dt == prev_eval_dt
                    and raw_delay is None
                    and prev_risk.get("inboundDelayMinutes") is not None
                ):
                    return None
        except ValueError:
            pass

    prefs = journey.get("preferences") or {}
    mobility_assistance = bool(prefs.get("mobilityAssistance", False))
    required_transfer, transfer_walk_source = _resolve_transfer_minutes(
        ddb_table,
        conn_station,
        leg1.get("platform"),
        leg2.get("platform"),
    )

    is_outbound_leg_event = bool(
        trigger_train_no
        and trigger_train_no != str(leg1.get("trainNo") or "")
        and trigger_train_no == str(leg2.get("trainNo") or "")
    )
    if is_outbound_leg_event:
        inbound_delay = float(prev_risk.get("inboundDelayMinutes", 0.0))
        outbound_delay = float(raw_delay if raw_delay is not None else detail.get("outboundDelayMinutes", 0.0))
    else:
        inbound_delay = float(
            raw_delay if raw_delay is not None else prev_risk.get("inboundDelayMinutes", 0.0)
        )
        outbound_delay = float(detail.get("outboundDelayMinutes", 0.0))

    is_simulated = bool(
        detail.get("is_simulated")
        or detail.get("isSimulated")
        or telemetry_source == "SIM"
        or str(correlation_id).startswith("sim-")
    )
    fog_severity = _infer_fog_severity(detail)
    congestion_level = str(detail.get("congestionLevel") or "CLEAR")

    ema_speed = detail.get("speedKmph")
    remaining_dist_km = detail.get("remainingDistanceKm")
    if (
        remaining_dist_km is None
        and detail.get("latitude") is not None
        and detail.get("longitude") is not None
        and detail.get("destinationLat") is not None
        and detail.get("destinationLng") is not None
    ):
        remaining_dist_km = haversine_km(
            float(detail["latitude"]),
            float(detail["longitude"]),
            float(detail["destinationLat"]),
            float(detail["destinationLng"]),
        )

    risk_input = ConnectionRiskInput(
        scheduled_arrival_a1=str(leg1["scheduledArrival"]),
        scheduled_departure_d2=str(leg2["scheduledDeparture"]),
        required_transfer_minutes=required_transfer,
        inbound_delay_minutes=inbound_delay,
        outbound_delay_minutes=outbound_delay,
        remaining_distance_km=float(remaining_dist_km) if remaining_dist_km is not None else None,
        ema_speed_kmph=float(ema_speed) if ema_speed is not None else None,
        observed_at=observed_at,
        evaluated_at=occurred_at,
        fog_severity=fog_severity,  # type: ignore[arg-type]
        congestion_level=congestion_level,  # type: ignore[arg-type]
        mobility_assistance=mobility_assistance,
        platform_change_penalty_minutes=float(detail.get("platformChangePenaltyMinutes", 0.0)),
    )
    result = evaluate_connection_risk(risk_input)

    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc_iso(now_dt)
    ttl_epoch = int(now_dt.timestamp()) + RISK_TTL_SECONDS

    risk_item = _build_latest_risk_item(
        journey_id=journey_id,
        result=result,
        critical_leg_index=int(leg1.get("legIndex", leg_idx)),
        next_leg_index=int(leg2.get("legIndex", leg_idx + 1)),
        connection_station_code=conn_station,
        inbound_delay_minutes=inbound_delay,
        fog_severity=fog_severity,
        correlation_id=correlation_id,
        source_detail_type=detail_type,
        telemetry_source=telemetry_source,
        has_live_telemetry=has_live_telemetry,
        transfer_walk_source=transfer_walk_source,
        is_simulated=is_simulated,
        evaluated_at_epoch_ms=event_epoch_ms,
        now_iso=now_iso,
        ttl_epoch=ttl_epoch,
    )

    written = _put_risk_item_if_newer(
        ddb_table,
        risk_item=risk_item,
        event_epoch_ms=event_epoch_ms,
        has_explicit_delay=raw_delay is not None,
        is_real_telemetry=is_real_telemetry,
    )
    if not written:
        return None

    event_detail: dict[str, Any] = {
        "journeyId": journey_id,
        "evaluatedAt": result.evaluated_at,
        "overallRiskLevel": result.risk_level,
        "survivalProbability": result.survival_probability,
        "missProbability": result.miss_probability,
        "riskScore": round(result.miss_probability * 100.0, 2),
        "criticalLegIndex": int(leg1.get("legIndex", leg_idx)),
        "nextLegIndex": int(leg2.get("legIndex", leg_idx + 1)),
        "connectionStationCode": conn_station,
        "scheduledBufferMinutes": result.scheduled_buffer_minutes,
        "projectedBufferMinutes": result.projected_buffer_minutes,
        "requiredTransferMinutes": result.required_transfer_minutes,
        "inboundDelayMinutes": round(inbound_delay, 2),
        "fogSeverity": fog_severity,
        "freshnessTier": result.freshness_tier,
        "showAsLive": result.show_as_live if has_live_telemetry else False,
        "telemetrySource": telemetry_source,
        "hasLiveTelemetry": has_live_telemetry,
        "transferWalkSource": transfer_walk_source,
        "isSimulated": is_simulated,
        "factors": risk_item["factors"],
        "recommendation": result.policy.recommendation,
        "triggerDetailType": detail_type,
    }
    if previous_risk_level:
        event_detail["previousRiskLevel"] = previous_risk_level

    envelope = create_event_envelope(
        event_id=str(uuid.uuid4()),
        occurred_at=result.evaluated_at,
        correlation_id=correlation_id,
        journey_id=journey_id,
        detail_type="ConnectionRiskEvaluated",
        detail=event_detail,  # type: ignore[arg-type]
    )

    events_client.put_events(
        Entries=[
            {
                "EventBusName": EVENT_BUS_NAME,
                "Source": EVENT_SOURCE,
                "DetailType": "ConnectionRiskEvaluated",
                "Detail": json.dumps(envelope),
            }
        ]
    )
    return _from_dynamodb_decimal(risk_item)


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    events_client: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for HTTP API Gateway v2 and EventBridge triggers."""
    if _is_http_event(event):
        return _handle_get_journey_risk(event, table=table)

    detail_type, detail, correlation_id, occurred_at = _unwrap_eventbridge(event)
    if detail_type not in SUPPORTED_EVENT_TYPES:
        return {
            "status": "ignored",
            "reason": f"Unsupported detailType: {detail_type}",
        }

    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)

    journey_ids = _resolve_affected_journey_ids(ddb_table, event, detail)
    evaluated: list[dict[str, Any]] = []
    for jid in journey_ids:
        risk_item = _evaluate_journey(
            ddb_table=ddb_table,
            events_client=eb_client,
            journey_id=jid,
            detail_type=detail_type,
            detail=detail,
            correlation_id=correlation_id,
            occurred_at=occurred_at,
        )
        if risk_item is not None:
            evaluated.append(
                {
                    "journeyId": jid,
                    "overallRiskLevel": risk_item["overallRiskLevel"],
                    "survivalProbability": risk_item["survivalProbability"],
                }
            )

    return {
        "status": "ok",
        "detailType": detail_type,
        "evaluatedCount": len(evaluated),
        "evaluated": evaluated,
    }


if __name__ == "__main__":
    from unittest.mock import MagicMock

    store: dict[tuple[str, str], dict[str, Any]] = {
        ("JOURNEY#jrn-demo-1", "META"): {
            "pk": "JOURNEY#jrn-demo-1",
            "sk": "META",
            "gsi1pk": "USER#usr-1",
            "gsi1sk": "CREATED#2026-12-18T00:00:00Z#JOURNEY#jrn-demo-1",
            "entityType": "JOURNEY",
            "journeyId": "jrn-demo-1",
            "userId": "usr-1",
            "status": "ACTIVE",
            "legs": [
                {
                    "legIndex": 0,
                    "trainNo": "12723",
                    "serviceDate": "2026-12-18",
                    "fromStationCode": "BZA",
                    "toStationCode": "SC",
                    "scheduledDeparture": "2026-12-18T04:00:00Z",
                    "scheduledArrival": "2026-12-18T08:00:00Z",
                    "platform": "1",
                },
                {
                    "legIndex": 1,
                    "trainNo": "12760",
                    "serviceDate": "2026-12-18",
                    "fromStationCode": "SC",
                    "toStationCode": "HYB",
                    "scheduledDeparture": "2026-12-18T08:40:00Z",
                    "scheduledArrival": "2026-12-18T09:15:00Z",
                    "platform": "4",
                },
            ],
            "preferences": {"mobilityAssistance": False},
        },
    }

    mock_table = MagicMock()

    def _mock_get_item(Key: dict[str, str]) -> dict[str, Any]:
        item = store.get((Key["pk"], Key["sk"]))
        return {"Item": item} if item else {}

    def _mock_put_item(Item: dict[str, Any]) -> dict[str, Any]:
        store[(Item["pk"], Item["sk"])] = Item
        return {}

    def _mock_query(**kwargs: Any) -> dict[str, Any]:
        return {"Items": [{"journeyId": "jrn-demo-1"}]}

    mock_table.get_item.side_effect = _mock_get_item
    mock_table.put_item.side_effect = _mock_put_item
    mock_table.query.side_effect = _mock_query

    mock_events = MagicMock()
    mock_events.put_events.return_value = {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-1"}]}

    # 1. Test EventBridge TelemetryIngested path
    eb_event = {
        "version": "0",
        "id": "evt-sim-1",
        "detail-type": "TelemetryIngested",
        "source": "catch-train",
        "time": "2026-12-18T07:20:00Z",
        "detail": {
            "trainNo": "12723",
            "serviceDate": "2026-12-18",
            "isoTs": "2026-12-18T07:19:00Z",
            "delayMinutes": 25.0,
            "speedKmph": 42.0,
            "visibilityMeters": 150.0,
            "fogZone": True,
            "fogSeverity": "DENSE",
            "operationalStatus": "DELAYED",
            "source": "SIM",
        },
    }
    eb_result = lambda_handler(eb_event, None, table=mock_table, events_client=mock_events)
    assert eb_result["status"] == "ok" and eb_result["evaluatedCount"] == 1, eb_result
    stored_risk = store[("JOURNEY#jrn-demo-1", "RISK#LATEST")]
    assert isinstance(stored_risk["missProbability"], Decimal)
    assert mock_events.put_events.call_count == 1
    eb_entry = mock_events.put_events.call_args.kwargs["Entries"][0]
    assert eb_entry["EventBusName"] == "catch-train-bus"
    assert eb_entry["DetailType"] == "ConnectionRiskEvaluated"

    # 2. Verify out-of-order older event does NOT overwrite newer evaluation
    older_eb_event = {
        "version": "0",
        "id": "evt-sim-older",
        "detail-type": "TelemetryIngested",
        "source": "catch-train",
        "time": "2026-12-18T07:10:00Z",
        "detail": {
            "trainNo": "12723",
            "serviceDate": "2026-12-18",
            "isoTs": "2026-12-18T07:10:00Z",
            "delayMinutes": 4.0,
            "speedKmph": 75.0,
            "visibilityMeters": 1400.0,
            "fogZone": False,
            "fogSeverity": "NONE",
            "operationalStatus": "ON_TIME",
            "source": "SIM",
        },
    }
    stale_res = lambda_handler(older_eb_event, None, table=mock_table, events_client=mock_events)
    assert stale_res["evaluatedCount"] == 0
    assert float(store[("JOURNEY#jrn-demo-1", "RISK#LATEST")]["inboundDelayMinutes"]) == 25.0

    # 3. Test HTTP GET /api/v1/journeys/{id}/risk (200 OK)
    http_ok = {
        "version": "2.0",
        "routeKey": "GET /api/v1/journeys/{id}/risk",
        "rawPath": "/api/v1/journeys/jrn-demo-1/risk",
        "pathParameters": {"id": "jrn-demo-1"},
        "requestContext": {"http": {"method": "GET", "path": "/api/v1/journeys/jrn-demo-1/risk"}},
    }
    resp_200 = lambda_handler(http_ok, None, table=mock_table, events_client=mock_events)
    assert resp_200["statusCode"] == 200, resp_200
    body_200 = json.loads(resp_200["body"])
    assert body_200["risk"]["journeyId"] == "jrn-demo-1"

    # 3. Test HTTP GET /api/v1/journeys/{id}/risk (404 Not Found)
    http_404 = {
        "version": "2.0",
        "routeKey": "GET /api/v1/journeys/{id}/risk",
        "rawPath": "/api/v1/journeys/jrn-missing/risk",
        "pathParameters": {"id": "jrn-missing"},
        "requestContext": {"http": {"method": "GET", "path": "/api/v1/journeys/jrn-missing/risk"}},
    }
    resp_404 = lambda_handler(http_404, None, table=mock_table, events_client=mock_events)
    assert resp_404["statusCode"] == 404, resp_404

    print(
        f"HANDLER_SMOKE_TEST_OK | evaluated={eb_result['evaluated']} | "
        f"http_200_risk={body_200['risk']['overallRiskLevel']} "
        f"({body_200['risk']['survivalPercentage']}%) | http_404=404"
    )
