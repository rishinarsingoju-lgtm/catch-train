"""AWS Lambda handler for the telemetry-ingest slice.

Supports:
1. HTTP API Gateway v2 routes:
   - GET /api/v1/trains/{no}/status (reads pk=TRAIN#<no>#<date>, sk=STATE#LATEST, computes freshness)
   - POST /api/v1/telemetry/gps (validates consented GPS ping, writes PING#<isoTs> + STATE#LATEST,
     emits TelemetryIngested)
2. EventBridge / scheduled telemetry trigger:
   - Normalizes raw/simulated telemetry, upserts STATE#LATEST (24h TTL) + PING#<isoTs> (12h TTL),
     and emits TelemetryIngested (or DataStale when BLACKOUT) to catch-train-bus.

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

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

if __package__:
    from .domain import (
        TelemetryValidationError,
        TrainTelemetryState,
        build_train_telemetry_state,
        classify_freshness,
        format_utc,
        validate_gps_ping,
    )
    from .train_feed_port import HttpTrainFeedAdapter
    from .weather_port import OpenMeteoWeatherAdapter
else:
    import domain as _domain
    import train_feed_port as _train_feed_port
    import weather_port as _weather_port

    TelemetryValidationError = _domain.TelemetryValidationError
    TrainTelemetryState = _domain.TrainTelemetryState
    build_train_telemetry_state = _domain.build_train_telemetry_state
    classify_freshness = _domain.classify_freshness
    format_utc = _domain.format_utc
    validate_gps_ping = _domain.validate_gps_ping
    HttpTrainFeedAdapter = _train_feed_port.HttpTrainFeedAdapter
    OpenMeteoWeatherAdapter = _weather_port.OpenMeteoWeatherAdapter

from shared.schemas.dynamodb import PK, SK  # noqa: E402
from shared.schemas.events import EVENT_SCHEMA_VERSION, EVENT_SOURCE  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")

STATE_TTL_SECONDS = 24 * 60 * 60  # 24 hours
PING_TTL_SECONDS = 12 * 60 * 60  # 12 hours

_dynamodb_resource: Any = None
_events_client: Any = None
_weather_adapter: Any = None
_train_feed_adapter: Any = None


def _get_train_feed_adapter(train_feed_port: Any = None) -> Any:
    global _train_feed_adapter
    if train_feed_port is not None:
        return train_feed_port
    if _train_feed_adapter is None:
        _train_feed_adapter = HttpTrainFeedAdapter()
    return _train_feed_adapter


def _get_weather_adapter(weather_port: Any = None) -> Any:
    global _weather_adapter
    if weather_port is not None:
        return weather_port
    if _weather_adapter is None:
        _weather_adapter = OpenMeteoWeatherAdapter()
    return _weather_adapter


def _enrich_with_open_meteo(
    raw: dict[str, Any],
    *,
    lat: float | None,
    lng: float | None,
    weather_port: Any = None,
) -> tuple[dict[str, Any], float | None]:
    """Enrich telemetry with live Open-Meteo visibility if lat/lng present; fail open."""
    if lat is None or lng is None:
        return raw, None
    if raw.get("visibilityMeters") is not None or raw.get("fogSeverity") is not None:
        # Respect explicit visibility/fog values (e.g. simulator or pre-enriched payload)
        return raw, None

    adapter = _get_weather_adapter(weather_port)
    try:
        snapshot = adapter.get_visibility(lat, lng)
    except Exception:
        return raw, None

    if snapshot is None:
        return raw, None

    enriched = dict(raw)
    enriched["visibilityMeters"] = snapshot.visibility_meters
    return enriched, snapshot.fog_risk_score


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


def _extract_train_no(event: dict[str, Any]) -> str | None:
    path_params = event.get("pathParameters") or {}
    tno = path_params.get("no") or path_params.get("trainNo")
    if tno:
        return str(tno)
    raw_path = str(event.get("rawPath") or event.get("path") or "")
    parts = [p for p in raw_path.split("/") if p]
    for idx, part in enumerate(parts):
        if part == "trains" and idx + 1 < len(parts):
            return parts[idx + 1]
    return None


def _publish_event(
    events_client: Any,
    *,
    detail_type: str,
    journey_id: str | None,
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


def _persist_state_and_ping(
    ddb_table: Any,
    state: TrainTelemetryState,
    *,
    now_dt: datetime,
    previous_delay_minutes: float | None = None,
    accuracy_m: float | None = None,
    raw_payload: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    now_iso = format_utc(now_dt)
    now_epoch = int(now_dt.timestamp())
    pk = PK.train(state.train_no, state.service_date)

    state_item: dict[str, Any] = {
        "pk": pk,
        "sk": SK.state_latest(),
        "entityType": "TRAIN_STATE",
        "createdAt": now_iso,
        "updatedAt": now_iso,
        "ttl": now_epoch + STATE_TTL_SECONDS,
        "trainNo": state.train_no,
        "serviceDate": state.service_date,
        "currentStationCode": state.station_code,
        "nextStationCode": state.next_station_code,
        "currentSectionId": state.section_id,
        "delayMinutes": state.delay_minutes,
        "speedKmph": state.speed_kmph,
        "latitude": state.latitude,
        "longitude": state.longitude,
        "fogZone": state.fog_zone,
        "fogSeverity": state.fog_severity,
        "visibilityMeters": state.visibility_meters,
        "status": state.operational_status,
        "lastPingAt": state.observed_at,
        "dataAgeSeconds": state.data_age_seconds,
        "freshnessTier": state.freshness_tier,
        "showAsLive": state.show_as_live,
        "source": state.source,
        "isSimulated": state.is_simulated,
    }
    if previous_delay_minutes is not None:
        state_item["previousDelayMinutes"] = previous_delay_minutes

    ping_item: dict[str, Any] = {
        "pk": pk,
        "sk": SK.ping(state.observed_at),
        "entityType": "TELEMETRY_PING",
        "createdAt": now_iso,
        "updatedAt": now_iso,
        "ttl": now_epoch + PING_TTL_SECONDS,
        "trainNo": state.train_no,
        "serviceDate": state.service_date,
        "isoTs": state.observed_at,
        "stationCode": state.station_code,
        "sectionId": state.section_id,
        "delayMinutes": state.delay_minutes,
        "speedKmph": state.speed_kmph,
        "latitude": state.latitude,
        "longitude": state.longitude,
        "visibilityMeters": state.visibility_meters,
        "fogSeverity": state.fog_severity,
        "platform": state.platform,
        "source": state.source,
        "isSimulated": state.is_simulated,
    }
    if accuracy_m is not None:
        ping_item["accuracyM"] = accuracy_m
    if raw_payload is not None:
        ping_item["rawPayload"] = raw_payload

    ddb_table.put_item(Item=_to_dynamodb_decimal(state_item))
    ddb_table.put_item(Item=_to_dynamodb_decimal(ping_item))
    return state_item, ping_item


def _handle_get_train_status(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    train_no = _extract_train_no(event)
    if not train_no:
        return _json_response(
            400, {"error": {"code": "BAD_REQUEST", "message": "Missing train number."}}
        )

    qs = event.get("queryStringParameters") or {}
    now_dt = datetime.now(timezone.utc)
    service_date = str(qs.get("serviceDate") or now_dt.date().isoformat())

    item = ddb_table.get_item(
        Key={"pk": PK.train(train_no, service_date), "sk": SK.state_latest()}
    ).get("Item")
    if not item:
        live_pos = _get_train_feed_adapter().get_latest_position(train_no, service_date)
        if live_pos is not None:
            freshness = classify_freshness(live_pos.observed_at, now_utc=now_dt)
            return _json_response(
                200,
                {
                    "trainStatus": {
                        "trainNo": live_pos.train_no,
                        "serviceDate": live_pos.service_date,
                        "latitude": live_pos.lat,
                        "longitude": live_pos.lng,
                        "speedKmph": live_pos.speed_kmph,
                        "lastPingAt": live_pos.observed_at,
                        "source": live_pos.source,
                        "isSimulated": live_pos.is_simulated,
                        "dataAgeSeconds": freshness.data_age_seconds,
                        "freshnessTier": freshness.freshness_tier,
                        "showAsLive": freshness.show_as_live,
                    }
                },
            )
        return _json_response(
            404,
            {
                "error": {
                    "code": "TRAIN_STATE_NOT_FOUND",
                    "message": f"No telemetry found for train {train_no} on {service_date}.",
                }
            },
        )

    clean = _from_dynamodb_decimal(item)
    observed_at = clean.get("lastPingAt") or clean.get("observedAt")
    freshness = classify_freshness(observed_at, now_utc=now_dt)

    status_dto = {
        k: v
        for k, v in clean.items()
        if k not in {"pk", "sk", "gsi1pk", "gsi1sk", "entityType", "createdAt", "updatedAt", "ttl"}
    }
    status_dto["dataAgeSeconds"] = freshness.data_age_seconds
    status_dto["freshnessTier"] = freshness.freshness_tier
    status_dto["showAsLive"] = freshness.show_as_live

    return _json_response(200, {"trainStatus": status_dto})


def _handle_post_gps_ping(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    events_client: Any,
    weather_port: Any = None,
) -> dict[str, Any]:
    body = _parse_json_body(event)
    now_dt = datetime.now(timezone.utc)

    try:
        ping = validate_gps_ping(body, now_utc=now_dt)
    except TelemetryValidationError as exc:
        code = "GPS_CONSENT_REQUIRED" if "consent" in str(exc).lower() else "VALIDATION_ERROR"
        status = 403 if code == "GPS_CONSENT_REQUIRED" else 400
        return _json_response(status, {"error": {"code": code, "message": str(exc)}})

    existing_state = _from_dynamodb_decimal(
        ddb_table.get_item(
            Key={
                "pk": PK.train(ping.train_no, ping.service_date),
                "sk": SK.state_latest(),
            }
        ).get("Item")
        or {}
    )
    prev_delay = (
        float(existing_state["delayMinutes"])
        if existing_state.get("delayMinutes") is not None
        else None
    )

    gps_raw = {
        "trainNo": ping.train_no,
        "serviceDate": ping.service_date,
        "observedAt": ping.observed_at,
        "latitude": ping.latitude,
        "longitude": ping.longitude,
        "speedKmph": ping.speed_kmph,
        "stationCode": ping.station_code,
        "delayMinutes": body.get("delayMinutes", existing_state.get("delayMinutes", 0.0)),
        "visibilityMeters": body.get("visibilityMeters"),
        "fogSeverity": body.get("fogSeverity"),
        "source": "GPS",
        "isSimulated": False,
    }
    enriched_raw, fog_risk_score = _enrich_with_open_meteo(
        gps_raw,
        lat=ping.latitude,
        lng=ping.longitude,
        weather_port=weather_port,
    )
    if enriched_raw.get("visibilityMeters") is None:
        enriched_raw["visibilityMeters"] = existing_state.get("visibilityMeters")

    state = build_train_telemetry_state(enriched_raw, now_utc=now_dt)

    _persist_state_and_ping(
        ddb_table,
        state,
        now_dt=now_dt,
        previous_delay_minutes=prev_delay,
        accuracy_m=ping.accuracy_m,
        raw_payload=body,
    )

    correlation_id = str(
        (event.get("requestContext") or {}).get("requestId") or uuid.uuid4()
    )
    journey_id = body.get("journeyId")
    detail = {
        "trainNo": state.train_no,
        "serviceDate": state.service_date,
        "isoTs": state.observed_at,
        "stationCode": state.station_code,
        "delayMinutes": state.delay_minutes,
        "previousDelayMinutes": prev_delay,
        "speedKmph": state.speed_kmph,
        "latitude": state.latitude,
        "longitude": state.longitude,
        "accuracyM": ping.accuracy_m,
        "fogZone": state.fog_zone,
        "fogSeverity": state.fog_severity,
        "visibilityMeters": state.visibility_meters,
        "operationalStatus": state.operational_status,
        "source": state.source,
        "freshnessTier": state.freshness_tier,
        "dataAgeSeconds": state.data_age_seconds,
        "showAsLive": state.show_as_live,
        "isSimulated": False,
    }
    if journey_id:
        detail["affectedJourneyIds"] = [str(journey_id)]
    if fog_risk_score is not None:
        detail["fogRiskScore"] = fog_risk_score

    _publish_event(
        events_client,
        detail_type="TelemetryIngested",
        journey_id=str(journey_id) if journey_id else None,
        correlation_id=correlation_id,
        occurred_at=state.observed_at,
        detail=detail,
    )

    return _json_response(
        202,
        {
            "accepted": True,
            "trainStatus": state.to_dict(),
        },
    )


def _unwrap_telemetry_event(event: dict[str, Any]) -> tuple[dict[str, Any], str, str | None, str]:
    raw_detail = event.get("detail")
    if isinstance(raw_detail, str):
        raw_detail = json.loads(raw_detail)

    if isinstance(raw_detail, dict):
        if "detail" in raw_detail and isinstance(raw_detail["detail"], dict):
            payload = dict(raw_detail["detail"])
            correlation_id = str(raw_detail.get("correlationId") or uuid.uuid4())
            journey_id = raw_detail.get("journeyId")
            now_ref = str(raw_detail.get("occurredAt") or event.get("time") or format_utc())
            return payload, correlation_id, journey_id, now_ref
        payload = dict(raw_detail)
        correlation_id = str(
            event.get("correlationId")
            or payload.get("correlationId")
            or event.get("id")
            or uuid.uuid4()
        )
        journey_id = event.get("journeyId") or payload.get("journeyId")
        now_ref = str(event.get("occurredAt") or event.get("time") or format_utc())
        return payload, correlation_id, journey_id, now_ref

    payload = dict(event)
    correlation_id = str(event.get("correlationId") or uuid.uuid4())
    journey_id = event.get("journeyId")
    now_ref = str(event.get("evaluatedAt") or format_utc())
    return payload, correlation_id, journey_id, now_ref


def _handle_scheduled_or_event_ingest(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    events_client: Any,
    weather_port: Any = None,
) -> dict[str, Any]:
    payload, correlation_id, journey_id, now_ref = _unwrap_telemetry_event(event)
    now_dt = datetime.now(timezone.utc)
    ref_time = event.get("evaluatedAt") or payload.get("evaluatedAt") or now_ref

    raw_lat = payload.get("latitude", payload.get("lat"))
    raw_lng = payload.get("longitude", payload.get("lng", payload.get("lon")))
    lat_val = float(raw_lat) if raw_lat is not None else None
    lng_val = float(raw_lng) if raw_lng is not None else None
    enriched_payload, fog_risk_score = _enrich_with_open_meteo(
        payload,
        lat=lat_val,
        lng=lng_val,
        weather_port=weather_port,
    )

    try:
        state = build_train_telemetry_state(enriched_payload, now_utc=ref_time)
    except TelemetryValidationError as exc:
        return {"status": "ignored", "reason": str(exc)}

    existing_state = _from_dynamodb_decimal(
        ddb_table.get_item(
            Key={
                "pk": PK.train(state.train_no, state.service_date),
                "sk": SK.state_latest(),
            }
        ).get("Item")
        or {}
    )
    prev_delay = (
        float(existing_state["delayMinutes"])
        if existing_state.get("delayMinutes") is not None
        else payload.get("previousDelayMinutes")
    )

    _persist_state_and_ping(
        ddb_table,
        state,
        now_dt=now_dt,
        previous_delay_minutes=prev_delay,
        raw_payload=payload,
    )

    emitted_type = (
        "DataStale" if state.freshness_tier == "BLACKOUT" else "TelemetryIngested"
    )
    if emitted_type == "DataStale":
        detail: dict[str, Any] = {
            "trainNo": state.train_no,
            "serviceDate": state.service_date,
            "isoTs": format_utc(now_dt),
            "lastObservedAt": state.observed_at,
            "staleSeconds": state.data_age_seconds,
            "freshnessTier": state.freshness_tier,
            "showAsLive": state.show_as_live,
            "source": state.source,
            "isSimulated": state.is_simulated,
        }
    else:
        detail = {
            "trainNo": state.train_no,
            "serviceDate": state.service_date,
            "isoTs": state.observed_at,
            "stationCode": state.station_code,
            "nextStationCode": state.next_station_code,
            "sectionId": state.section_id,
            "delayMinutes": state.delay_minutes,
            "previousDelayMinutes": prev_delay,
            "speedKmph": state.speed_kmph,
            "latitude": state.latitude,
            "longitude": state.longitude,
            "fogZone": state.fog_zone,
            "fogSeverity": state.fog_severity,
            "visibilityMeters": state.visibility_meters,
            "platform": state.platform,
            "operationalStatus": state.operational_status,
            "source": state.source,
            "freshnessTier": state.freshness_tier,
            "dataAgeSeconds": state.data_age_seconds,
            "showAsLive": state.show_as_live,
            "isSimulated": state.is_simulated,
        }
        if payload.get("affectedJourneyIds"):
            detail["affectedJourneyIds"] = payload["affectedJourneyIds"]
        if fog_risk_score is not None:
            detail["fogRiskScore"] = fog_risk_score

    _publish_event(
        events_client,
        detail_type=emitted_type,
        journey_id=str(journey_id) if journey_id else None,
        correlation_id=correlation_id,
        occurred_at=state.observed_at,
        detail=detail,
    )

    return {
        "status": "ok",
        "emittedDetailType": emitted_type,
        "trainNo": state.train_no,
        "freshnessTier": state.freshness_tier,
        "source": state.source,
    }


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    events_client: Any = None,
    weather_port: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for HTTP API Gateway v2 and EventBridge/scheduled triggers."""
    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)

    if _is_http_event(event):
        method, raw_path = _http_method_and_path(event)
        if method == "GET" and raw_path.endswith("/status") and "/trains/" in raw_path:
            return _handle_get_train_status(event, ddb_table=ddb_table)
        if method == "POST" and raw_path.endswith("/telemetry/gps"):
            return _handle_post_gps_ping(
                event,
                ddb_table=ddb_table,
                events_client=eb_client,
                weather_port=weather_port,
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

    return _handle_scheduled_or_event_ingest(
        event,
        ddb_table=ddb_table,
        events_client=eb_client,
        weather_port=weather_port,
    )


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

    mock_events = MagicMock()
    mock_events.put_events.return_value = {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-1"}]}

    now_iso = format_utc(datetime.now(timezone.utc))
    today_date = now_iso[:10]

    # 1. Reject unconsented / inaccurate GPS ping
    bad_gps = lambda_handler(
        {
            "rawPath": "/api/v1/telemetry/gps",
            "body": json.dumps(
                {
                    "trainNo": "12723",
                    "serviceDate": today_date,
                    "lat": 17.43,
                    "lon": 78.50,
                    "accuracyM": 150.0,
                    "consent": True,
                }
            ),
            "requestContext": {"http": {"method": "POST"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert bad_gps["statusCode"] == 400

    # 2. POST /api/v1/telemetry/gps (valid consented ping) -> writes PING# + STATE#LATEST + TelemetryIngested
    ok_gps = lambda_handler(
        {
            "rawPath": "/api/v1/telemetry/gps",
            "body": json.dumps(
                {
                    "trainNo": "12723",
                    "serviceDate": today_date,
                    "lat": 17.4344,
                    "lon": 78.5013,
                    "accuracyM": 22.0,
                    "consent": True,
                    "speedKmph": 58.0,
                    "observedAt": now_iso,
                    "journeyId": "jrn-demo-1",
                }
            ),
            "requestContext": {"http": {"method": "POST"}, "requestId": "req-gps-1"},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert ok_gps["statusCode"] == 202
    assert (f"TRAIN#12723#{today_date}", "STATE#LATEST") in store
    assert (f"TRAIN#12723#{today_date}", f"PING#{now_iso}") in store

    # 3. GET /api/v1/trains/{no}/status -> returns FRESH status
    get_status = lambda_handler(
        {
            "rawPath": "/api/v1/trains/12723/status",
            "pathParameters": {"no": "12723"},
            "queryStringParameters": {"serviceDate": today_date},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert get_status["statusCode"] == 200
    status_body = json.loads(get_status["body"])
    assert status_body["trainStatus"]["freshnessTier"] == "FRESH"

    # 4. Scheduled blackout telemetry (>15m old) -> emits DataStale
    stale_res = lambda_handler(
        {
            "evaluatedAt": "2026-12-18T08:30:00Z",
            "detail": {
                "trainNo": "12760",
                "serviceDate": today_date,
                "isoTs": "2026-12-18T08:05:00Z",
                "source": "SIM",
                "delayMinutes": 24.0,
            },
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert stale_res["emittedDetailType"] == "DataStale"
    assert stale_res["freshnessTier"] == "BLACKOUT"

    published = [
        call.kwargs["Entries"][0]["DetailType"]
        for call in mock_events.put_events.call_args_list
    ]
    assert published == ["TelemetryIngested", "DataStale"], published

    print(
        f"TELEMETRY_HANDLER_SMOKE_TEST_OK | gps_tier={status_body['trainStatus']['freshnessTier']} | "
        f"published={published}"
    )
