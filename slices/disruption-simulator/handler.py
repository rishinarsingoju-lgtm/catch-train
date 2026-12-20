"""AWS Lambda handler for the disruption-simulator slice and /api/v1/health."""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import boto3

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

if __package__:
    from .simulator import SimulationConfig, generate_scenario, summarize_sequence
else:
    import simulator as _sim

    SimulationConfig = _sim.SimulationConfig
    generate_scenario = _sim.generate_scenario
    summarize_sequence = _sim.summarize_sequence

from shared.schemas.dynamodb import PK, SK  # noqa: E402
from shared.schemas.events import EVENT_SOURCE  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")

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


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    s = str(raw).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _resolve_buffer_aware_target_delay(
    *,
    ddb_table: Any,
    journey_id: str | None,
    scenario: str,
) -> float | None:
    """Scale disruption delay from journey layover so wide-buffer trips enter CAUTION/CRITICAL."""
    if not journey_id or scenario in {"NORMAL", "COMPLETE_BLACKOUT_AND_RECOVERY"}:
        return None

    try:
        meta = ddb_table.get_item(Key={"pk": PK.journey(journey_id), "sk": SK.meta()}).get("Item") or {}
        legs = list(meta.get("legs") or [])
        if len(legs) < 2:
            return None

        arr1 = _parse_iso_dt(legs[0].get("scheduledArrival"))
        dep2 = _parse_iso_dt(legs[1].get("scheduledDeparture"))
        if arr1 is None or dep2 is None or dep2 <= arr1:
            return None

        risk_item = ddb_table.get_item(
            Key={"pk": PK.journey(journey_id), "sk": SK.risk_latest()}
        ).get("Item") or {}
        transfer_min = float(risk_item.get("requiredTransferMinutes", 12.0))
        scheduled_buffer_min = (dep2 - arr1).total_seconds() / 60.0
        available_margin_min = max(0.0, scheduled_buffer_min - transfer_min)

        if scenario == "CONGESTION":
            return round(max(26.0, available_margin_min - 2.0), 2)
        if scenario == "API_BLACKOUT_GPS_FALLBACK":
            return round(max(22.0, available_margin_min + 1.0), 2)
        if scenario == "DENSE_FOG":
            return round(max(31.0, available_margin_min + 8.0), 2)
        if scenario == "UNSCHEDULED_HALT":
            return round(max(48.0, available_margin_min + 22.0), 2)
    except Exception:
        return None

    return None


def _json_response(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(body),
    }


def _http_method_and_path(event: dict[str, Any]) -> tuple[str, str]:
    req_ctx = event.get("requestContext") or {}
    http_ctx = req_ctx.get("http") or {}
    method = str(http_ctx.get("method") or event.get("httpMethod") or "GET").upper()
    raw_path = str(event.get("rawPath") or event.get("path") or "")
    return method, raw_path


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    events_client: Any = None,
    **_: Any,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for GET /api/v1/health and POST /api/v1/simulator/run."""
    method, raw_path = _http_method_and_path(event)

    if method == "GET" and raw_path.endswith("/health"):
        return _json_response(
            200,
            {
                "status": "ok",
                "service": "catch-train",
                "region": AWS_REGION,
                "timestamp": datetime.now(timezone.utc)
                .isoformat()
                .replace("+00:00", "Z"),
            },
        )

    if method == "POST" and raw_path.endswith("/simulator/run"):
        raw_body = event.get("body")
        body = (
            json.loads(raw_body)
            if isinstance(raw_body, str) and raw_body
            else (raw_body if isinstance(raw_body, dict) else {})
        )
        raw_scenario = str(body.get("scenario") or "DENSE_FOG").upper()
        aliases = {
            "API_BLACKOUT": "API_BLACKOUT_GPS_FALLBACK",
            "RECOVERY": "COMPLETE_BLACKOUT_AND_RECOVERY",
        }
        scenario = aliases.get(raw_scenario, raw_scenario)
        steps = int(body.get("steps", 8))
        dispatch = bool(body.get("dispatch", True))

        now_utc = datetime.now(timezone.utc)
        service_date = str(
            body.get("serviceDate")
            or now_utc.date().isoformat()
        )
        # Anchor simulation end near current UTC time so events remain newer than
        # prior live RailRadar/GPS timestamps (never stale 06:00:00Z).
        span_seconds = max(0, steps - 1) * 5 + (
            1100 if scenario == "COMPLETE_BLACKOUT_AND_RECOVERY" else 0
        )
        default_start_iso = (
            (now_utc - timedelta(seconds=span_seconds))
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )
        journey_id = body.get("journeyId") or "jrn-sim-12723"
        explicit_delay = body.get("targetDelayMinutes")
        target_delay = (
            float(explicit_delay)
            if explicit_delay is not None
            else _resolve_buffer_aware_target_delay(
                ddb_table=_get_table(table),
                journey_id=str(journey_id) if journey_id else None,
                scenario=scenario,
            )
        )
        cfg = SimulationConfig(
            train_no=str(body.get("trainNo") or "12723"),
            service_date=service_date,
            journey_id=journey_id,
            start_time_utc=str(body.get("startTimeUtc") or default_start_iso),
            steps=steps,
            target_delay_minutes=target_delay,
        )
        try:
            events = generate_scenario(scenario, cfg)  # type: ignore[arg-type]
        except ValueError as exc:
            return _json_response(
                400, {"error": {"code": "INVALID_SCENARIO", "message": str(exc)}}
            )

        put_events_results: list[dict[str, Any]] = []
        failed_entry_count = 0

        if dispatch and events:
            eb = _get_events_client(events_client)
            entries = [
                {
                    "EventBusName": EVENT_BUS_NAME,
                    "Source": EVENT_SOURCE,
                    "DetailType": evt["detailType"],
                    "Detail": json.dumps(evt),
                }
                for evt in events
            ]
            # EventBridge PutEvents allows max 10 entries per batch
            for i in range(0, len(entries), 10):
                batch = entries[i : i + 10]
                resp = eb.put_events(Entries=batch)
                print(
                    "PUT_EVENTS_RESULT:",
                    json.dumps(
                        {
                            "eventBusName": EVENT_BUS_NAME,
                            "source": EVENT_SOURCE,
                            "batchSize": len(batch),
                            "response": resp,
                        },
                        default=str,
                    ),
                )
                failed_entry_count += int(resp.get("FailedEntryCount", 0))
                put_events_results.append(resp)

        dispatched_ok = bool(dispatch and events and failed_entry_count == 0)
        return _json_response(
            200,
            {
                "scenario": scenario,
                "dispatched": dispatched_ok,
                "eventBusName": EVENT_BUS_NAME,
                "eventSource": EVENT_SOURCE,
                "failedEntryCount": failed_entry_count,
                "putEventsResults": put_events_results,
                "requestId": str(uuid.uuid4()),
                "summary": summarize_sequence(events),
                "events": events,
            },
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


if __name__ == "__main__":
    from unittest.mock import MagicMock

    mock_table = MagicMock()
    mock_table.get_item.return_value = {}

    mock_eb = MagicMock()
    mock_eb.put_events.return_value = {"FailedEntryCount": 0}

    h_resp = lambda_handler(
        {
            "rawPath": "/api/v1/health",
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_eb,
    )
    assert h_resp["statusCode"] == 200

    s_resp = lambda_handler(
        {
            "rawPath": "/api/v1/simulator/run",
            "body": json.dumps({"scenario": "DENSE_FOG", "steps": 4}),
            "requestContext": {"http": {"method": "POST"}},
        },
        None,
        table=mock_table,
        events_client=mock_eb,
    )
    assert s_resp["statusCode"] == 200
    assert mock_eb.put_events.called

    # Buffer-aware check on 1185-minute layover journey (like 12951 -> 12415)
    wide_table = MagicMock()
    wide_table.get_item.side_effect = lambda Key: (
        {
            "Item": {
                "pk": "JOURNEY#jrn-wide",
                "sk": "META",
                "legs": [
                    {"scheduledArrival": "2026-12-20T21:45:00Z"},
                    {"scheduledDeparture": "2026-12-21T17:30:00Z"},
                ],
            }
        }
        if Key["sk"] == "META"
        else {"Item": {"requiredTransferMinutes": 12}}
    )
    wide_resp = lambda_handler(
        {
            "rawPath": "/api/v1/simulator/run",
            "body": json.dumps({"scenario": "DENSE_FOG", "journeyId": "jrn-wide", "steps": 6}),
            "requestContext": {"http": {"method": "POST"}},
        },
        None,
        table=wide_table,
        events_client=mock_eb,
    )
    wide_body = json.loads(wide_resp["body"])
    last_delay = wide_body["events"][-1]["detail"]["delayMinutes"]
    assert last_delay >= 1175.0, last_delay
    print(f"SIMULATOR_HANDLER_SMOKE_TEST_OK | wide_buffer_peak_delay={last_delay}")
