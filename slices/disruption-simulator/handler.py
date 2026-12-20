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

from shared.schemas.events import EVENT_SOURCE  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")

_events_client: Any = None


def _get_events_client(events_client: Any = None) -> Any:
    global _events_client
    if events_client is not None:
        return events_client
    if _events_client is None:
        _events_client = boto3.client("events", region_name=AWS_REGION)
    return _events_client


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
        cfg = SimulationConfig(
            train_no=str(body.get("trainNo") or "12723"),
            service_date=service_date,
            journey_id=body.get("journeyId") or "jrn-sim-12723",
            start_time_utc=str(body.get("startTimeUtc") or default_start_iso),
            steps=steps,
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

    mock_eb = MagicMock()
    mock_eb.put_events.return_value = {"FailedEntryCount": 0}

    h_resp = lambda_handler(
        {
            "rawPath": "/api/v1/health",
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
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
        events_client=mock_eb,
    )
    assert s_resp["statusCode"] == 200
    assert mock_eb.put_events.called
    print("SIMULATOR_HANDLER_SMOKE_TEST_OK")
