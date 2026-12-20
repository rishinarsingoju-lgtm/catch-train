"""Local development HTTP server for catch-train across all 10 vertical slices.

Uses Python 3.12 stdlib (http.server, importlib, threading, urllib) + unittest.mock
with zero extra dependencies.

Features:
- Shared in-memory DynamoDB store (get_item, put_item, query on pk/sk & GSI1,
  update_item, delete_item)
- Synchronous in-memory EventBridge bus dispatching to the exact consumer slices
  defined in infra/template.yaml
- HTTP router on http://localhost:8000 with CORS enabled (*)
- GET /api/v1/local/events returning the last 20 emitted EventBridge events
"""

from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
import re
import sys
import threading
import types
import uuid
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SLICES_DIR = REPO_ROOT / "slices"


def _load_dotenv(env_path: Path | None = None) -> dict[str, str]:
    """Load key=value pairs from .env into os.environ without overwriting existing vars."""
    target = env_path or (REPO_ROOT / ".env")
    loaded: dict[str, str] = {}
    if not target.is_file():
        return loaded

    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and (
            (value.startswith('"') and value.endswith('"'))
            or (value.startswith("'") and value.endswith("'"))
        ):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)
            loaded[key] = os.environ[key]
    return loaded


_load_dotenv()


def _load_slice_module(slice_folder: str, module_name: str = "handler") -> Any:
    """Load a slice module inside an isolated synthetic package to avoid name collisions."""
    pkg_name = "slice_" + slice_folder.replace("-", "_")
    slice_path = SLICES_DIR / slice_folder

    if pkg_name not in sys.modules:
        pkg_mod = types.ModuleType(pkg_name)
        pkg_mod.__path__ = [str(slice_path)]
        pkg_mod.__package__ = pkg_name
        sys.modules[pkg_name] = pkg_mod

    domain_file = slice_path / "domain.py"
    domain_full = f"{pkg_name}.domain"
    if domain_file.exists() and domain_full not in sys.modules:
        d_spec = importlib.util.spec_from_file_location(domain_full, domain_file)
        assert d_spec and d_spec.loader
        d_mod = importlib.util.module_from_spec(d_spec)
        d_mod.__package__ = pkg_name
        sys.modules[domain_full] = d_mod
        d_spec.loader.exec_module(d_mod)

    target_file = slice_path / f"{module_name}.py"
    target_full = f"{pkg_name}.{module_name}"
    if target_full in sys.modules:
        return sys.modules[target_full]

    spec = importlib.util.spec_from_file_location(target_full, target_file)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = pkg_name
    sys.modules[target_full] = mod
    spec.loader.exec_module(mod)
    return mod


def _matches_key_condition(item: dict[str, Any], expr: Any) -> bool:
    """Evaluate boto3.dynamodb.conditions.Key expressions against an item dict."""
    if expr is None:
        return True
    if not hasattr(expr, "get_expression"):
        return True

    parsed = expr.get_expression()
    op = parsed.get("operator")
    values = parsed.get("values", ())

    if op == "AND":
        return all(_matches_key_condition(item, sub) for sub in values)
    if op == "OR":
        return any(_matches_key_condition(item, sub) for sub in values)

    if len(values) != 2:
        return True

    key_obj, target_val = values
    attr_name = getattr(key_obj, "name", str(key_obj))
    if attr_name not in item:
        return False
    actual = item[attr_name]

    if op == "=":
        return actual == target_val
    if op == "begins_with":
        return str(actual).startswith(str(target_val))
    if op == "<":
        return actual < target_val
    if op == "<=":
        return actual <= target_val
    if op == ">":
        return actual > target_val
    if op == ">=":
        return actual >= target_val
    return True


class ConditionalCheckFailedException(Exception):
    """Mimics botocore ConditionalCheckFailedException for DynamoDB put_item."""


class InMemoryDynamoTable:
    """Thread-safe in-memory DynamoDB single-table store supporting pk/sk and GSI1."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: dict[tuple[str, str], dict[str, Any]] = {}

    def get_item(self, *, Key: dict[str, str], **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            item = self._items.get((Key["pk"], Key["sk"]))
            return {"Item": copy.deepcopy(item)} if item is not None else {}

    def put_item(self, *, Item: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        key = (str(Item["pk"]), str(Item["sk"]))
        cond = str(kwargs.get("ConditionExpression") or "")
        expr_vals = kwargs.get("ExpressionAttributeValues") or {}
        with self._lock:
            existing = self._items.get(key)
            if existing is not None and cond:
                if "evaluatedAtEpochMs" in cond and ":ev_ms" in expr_vals:
                    prev_src = str(existing.get("telemetrySource") or "UNKNOWN").upper()
                    allow_override_sched = (
                        "telemetrySource = :sched" in cond
                        and prev_src in {"SCHEDULE_ONLY", "UNKNOWN"}
                    )
                    prev_ms = existing.get("evaluatedAtEpochMs")
                    new_ms = int(expr_vals[":ev_ms"])
                    if not allow_override_sched:
                        if prev_ms is not None and int(prev_ms) > new_ms:
                            raise ConditionalCheckFailedException(
                                f"ConditionalCheckFailedException: stale evaluatedAtEpochMs {new_ms} < {prev_ms}"
                            )
                        if (
                            prev_ms is not None
                            and int(prev_ms) == new_ms
                            and "sourceDetailType <> :ti" not in cond
                        ):
                            raise ConditionalCheckFailedException(
                                "ConditionalCheckFailedException: same-second lower-precedence event"
                            )
                elif "attribute_not_exists" in cond:
                    raise ConditionalCheckFailedException(
                        f"ConditionalCheckFailedException: item {key} already exists"
                    )
            self._items[key] = copy.deepcopy(Item)
            return {}

    def delete_item(self, *, Key: dict[str, str], **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            self._items.pop((Key["pk"], Key["sk"]), None)
            return {}

    def update_item(
        self,
        *,
        Key: dict[str, str],
        UpdateExpression: str = "",
        ExpressionAttributeNames: dict[str, str] | None = None,
        ExpressionAttributeValues: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        names = ExpressionAttributeNames or {}
        vals = ExpressionAttributeValues or {}
        with self._lock:
            key = (Key["pk"], Key["sk"])
            item = copy.deepcopy(
                self._items.get(key) or {"pk": Key["pk"], "sk": Key["sk"]}
            )
            expr = UpdateExpression.strip()
            if expr.upper().startswith("SET "):
                assignments = expr[4:].split(",")
                for assign in assignments:
                    if "=" not in assign:
                        continue
                    lhs, rhs = [part.strip() for part in assign.split("=", 1)]
                    attr = names.get(lhs, lhs)
                    if rhs in vals:
                        item[attr] = copy.deepcopy(vals[rhs])
            self._items[key] = item
            return {"Attributes": copy.deepcopy(item)}

    def query(
        self,
        *,
        KeyConditionExpression: Any = None,
        IndexName: str | None = None,
        ScanIndexForward: bool = True,
        Limit: int | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        with self._lock:
            matched: list[dict[str, Any]] = []
            for item in self._items.values():
                if IndexName == "GSI1" and "gsi1pk" not in item:
                    continue
                if _matches_key_condition(item, KeyConditionExpression):
                    matched.append(copy.deepcopy(item))

        sort_field = "gsi1sk" if IndexName == "GSI1" else "sk"
        matched.sort(key=lambda it: str(it.get(sort_field) or ""), reverse=not ScanIndexForward)
        if Limit is not None and Limit > 0:
            matched = matched[:Limit]
        return {"Items": matched, "Count": len(matched)}

    def find_alert_by_id(self, alert_id: str) -> dict[str, Any] | None:
        """Helper to resolve /api/v1/alerts/{id}/ack to its owning journey."""
        with self._lock:
            target_sk = f"ALERT#{alert_id}"
            for (pk, sk), item in self._items.items():
                if sk == target_sk and pk.startswith("JOURNEY#"):
                    return copy.deepcopy(item)
        return None


class LocalCatchTrainRuntime:
    """Wires all 10 vertical slices to shared in-memory DynamoDB & synchronous EventBridge."""

    # Exact consumer mapping from infra/template.yaml (+ initial risk on JourneyCreated)
    EVENT_CONSUMERS: dict[str, tuple[str, ...]] = {
        "JourneyCreated": ("connection-risk",),
        "TelemetryIngested": ("connection-risk",),
        "ConnectionRiskEvaluated": (
            "alert-lifecycle",
            "realtime-push",
            "journey-manager",
        ),
        "AlertTriggered": ("escalation-orchestrator", "realtime-push"),
        "AlertEscalated": ("recovery-planner", "journey-manager", "realtime-push"),
        "BookingConfirmed": ("journey-manager", "realtime-push"),
        "PlanBGenerated": ("realtime-push",),
        # Simulator convenience dispatchers
        "WeatherRiskChanged": ("connection-risk",),
        "CongestionChanged": ("connection-risk",),
        "DataStale": ("connection-risk",),
    }

    def __init__(self) -> None:
        self.table = InMemoryDynamoTable()
        self.event_log: deque[dict[str, Any]] = deque(maxlen=20)
        self._lock = threading.RLock()
        self._depth = 0

        self.mock_sns = MagicMock()
        self.mock_sns.publish.return_value = {"MessageId": "local-sns-msg"}

        self.mock_apigw = MagicMock()
        self.mock_apigw.post_to_connection.return_value = {}

        self.events_client = self

        # Load all 10 slices cleanly
        self.slices: dict[str, Any] = {
            "journey-manager": _load_slice_module("journey-manager"),
            "telemetry-ingest": _load_slice_module("telemetry-ingest"),
            "connection-risk": _load_slice_module("connection-risk"),
            "alert-lifecycle": _load_slice_module("alert-lifecycle"),
            "escalation-orchestrator": _load_slice_module("escalation-orchestrator"),
            "recovery-planner": _load_slice_module("recovery-planner"),
            "realtime-push": _load_slice_module("realtime-push"),
            "station-assist": _load_slice_module("station-assist"),
            "journey-circle": _load_slice_module("journey-circle"),
            "disruption-simulator": _load_slice_module(
                "disruption-simulator", module_name="simulator"
            ),
        }

    def put_events(self, *, Entries: list[dict[str, Any]]) -> dict[str, Any]:
        """Synchronously record and dispatch EventBridge events to subscribed slices."""
        results: list[dict[str, Any]] = []
        for entry in Entries:
            detail_type = str(entry.get("DetailType") or "")
            raw_detail = entry.get("Detail") or "{}"
            parsed_detail = (
                json.loads(raw_detail)
                if isinstance(raw_detail, str)
                else raw_detail
            )
            consumers = self.EVENT_CONSUMERS.get(detail_type, ())

            log_record = {
                "eventId": str(
                    (parsed_detail.get("eventId") if isinstance(parsed_detail, dict) else None)
                    or uuid.uuid4()
                ),
                "emittedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "eventBusName": entry.get("EventBusName", "catch-train-bus"),
                "source": entry.get("Source", "catch-train"),
                "detailType": detail_type,
                "dispatchedTo": list(consumers),
                "detail": parsed_detail,
            }
            with self._lock:
                self.event_log.append(log_record)
            results.append({"EventId": log_record["eventId"]})

            if self._depth >= 16:
                continue

            eb_payload = {
                "version": "0",
                "id": log_record["eventId"],
                "detail-type": detail_type,
                "source": log_record["source"],
                "time": log_record["emittedAt"],
                "detail": parsed_detail,
            }

            self._depth += 1
            try:
                for slice_name in consumers:
                    self._invoke_slice_event(slice_name, eb_payload)
            finally:
                self._depth -= 1

        return {"FailedEntryCount": 0, "Entries": results}

    def _invoke_slice_event(self, slice_name: str, eb_payload: dict[str, Any]) -> None:
        mod = self.slices[slice_name]
        handler = mod.lambda_handler
        if slice_name == "escalation-orchestrator":
            handler(
                eb_payload,
                None,
                table=self.table,
                events_client=self.events_client,
                sns_client=self.mock_sns,
            )
        elif slice_name == "realtime-push":
            handler(
                eb_payload,
                None,
                table=self.table,
                apigw_client=self.mock_apigw,
            )
        elif slice_name == "station-assist":
            handler(eb_payload, None, table=self.table)
        else:
            handler(
                eb_payload,
                None,
                table=self.table,
                events_client=self.events_client,
            )

    def get_recent_events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.event_log)

    def dispatch_http(
        self,
        *,
        method: str,
        raw_path: str,
        query_params: dict[str, str],
        headers: dict[str, str],
        body_text: str,
    ) -> tuple[int, dict[str, Any]]:
        if raw_path == "/api/v1/local/events" and method == "GET":
            events = self.get_recent_events()
            return 200, {"count": len(events), "events": events}

        if raw_path in {"/health", "/api/v1/health"} and method == "GET":
            return 200, {"status": "ok", "service": "catch-train-local"}

        if raw_path == "/api/v1/simulator/run" and method == "POST":
            return self._handle_simulator_run(body_text)

        event: dict[str, Any] = {
            "version": "2.0",
            "rawPath": raw_path,
            "queryStringParameters": query_params,
            "headers": headers,
            "body": body_text,
            "pathParameters": {},
            "requestContext": {
                "requestId": str(uuid.uuid4()),
                "http": {"method": method, "path": raw_path},
            },
        }

        slice_name = self._match_http_route(method, raw_path, event)
        if slice_name is None:
            return 404, {
                "error": {
                    "code": "ROUTE_NOT_FOUND",
                    "message": f"No local route for {method} {raw_path}",
                }
            }

        mod = self.slices[slice_name]
        if slice_name == "station-assist":
            resp = mod.lambda_handler(event, None, table=self.table)
        else:
            resp = mod.lambda_handler(
                event, None, table=self.table, events_client=self.events_client
            )

        status_code = int(resp.get("statusCode", 200))
        resp_body = resp.get("body") or "{}"
        parsed_body = (
            json.loads(resp_body) if isinstance(resp_body, str) else resp_body
        )
        return status_code, parsed_body

    def _match_http_route(
        self,
        method: str,
        raw_path: str,
        event: dict[str, Any],
    ) -> str | None:
        # Journey Manager
        if raw_path == "/api/v1/journeys" and method in {"POST", "GET"}:
            return "journey-manager"
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)", raw_path):
            if method == "GET":
                event["pathParameters"] = {"id": m.group(1)}
                return "journey-manager"
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/complete", raw_path):
            if method == "POST":
                event["pathParameters"] = {"id": m.group(1)}
                return "journey-manager"
        if raw_path == "/api/v1/users/me/preferences" and method == "PATCH":
            return "journey-manager"

        # Telemetry Ingest
        if m := re.fullmatch(r"/api/v1/trains/([^/]+)/status", raw_path):
            if method == "GET":
                event["pathParameters"] = {"no": m.group(1)}
                return "telemetry-ingest"
        if raw_path == "/api/v1/telemetry/gps" and method == "POST":
            return "telemetry-ingest"

        # Connection Risk
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/risk", raw_path):
            if method == "GET":
                event["pathParameters"] = {"id": m.group(1)}
                return "connection-risk"

        # Alert Lifecycle
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/alerts", raw_path):
            if method == "GET":
                event["pathParameters"] = {"id": m.group(1)}
                return "alert-lifecycle"
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/alerts/([^/]+)/ack", raw_path):
            if method == "POST":
                event["pathParameters"] = {"id": m.group(1), "aid": m.group(2)}
                return "alert-lifecycle"
        if m := re.fullmatch(r"/api/v1/alerts/([^/]+)/ack", raw_path):
            if method == "POST":
                alert_id = m.group(1)
                found = self.table.find_alert_by_id(alert_id)
                jid = str(found["journeyId"]) if found else ""
                event["pathParameters"] = {"id": jid, "aid": alert_id}
                event["rawPath"] = f"/api/v1/journeys/{jid}/alerts/{alert_id}/ack"
                return "alert-lifecycle"

        # Recovery Planner
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/alternatives", raw_path):
            if method == "GET":
                event["pathParameters"] = {"id": m.group(1)}
                return "recovery-planner"
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/alternatives/select", raw_path):
            if method == "POST":
                event["pathParameters"] = {"id": m.group(1)}
                return "recovery-planner"
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/alternatives/([^/]+)/confirm", raw_path):
            if method == "POST":
                event["pathParameters"] = {"id": m.group(1), "pid": m.group(2)}
                return "recovery-planner"
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/plan-b", raw_path):
            if method == "POST":
                event["pathParameters"] = {"id": m.group(1)}
                event["rawPath"] = f"/api/v1/journeys/{m.group(1)}/alternatives"
                event["requestContext"]["http"]["method"] = "GET"
                return "recovery-planner"
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/plan-b/confirm", raw_path):
            if method == "POST":
                body = json.loads(event["body"] or "{}")
                pid = str(body.get("planId") or "")
                event["pathParameters"] = {"id": m.group(1), "pid": pid}
                event["rawPath"] = (
                    f"/api/v1/journeys/{m.group(1)}/alternatives/{pid}/confirm"
                )
                return "recovery-planner"

        # Station Assist
        if m := re.fullmatch(r"/api/v1/stations/([^/]+)/layout", raw_path):
            if method == "GET":
                event["pathParameters"] = {"code": m.group(1)}
                return "station-assist"

        # Journey Circle
        if m := re.fullmatch(r"/api/v1/journeys/([^/]+)/share", raw_path):
            if method == "POST":
                event["pathParameters"] = {"id": m.group(1)}
                return "journey-circle"
        if m := re.fullmatch(r"/api/v1/shared/([^/]+)", raw_path):
            if method == "GET":
                event["pathParameters"] = {"token": m.group(1)}
                return "journey-circle"

        return None

    def _handle_simulator_run(self, body_text: str) -> tuple[int, dict[str, Any]]:
        sim_mod = self.slices["disruption-simulator"]
        body = json.loads(body_text) if body_text else {}
        raw_scenario = str(body.get("scenario") or "DENSE_FOG").upper()
        scenario_aliases = {
            "API_BLACKOUT": "API_BLACKOUT_GPS_FALLBACK",
            "RECOVERY": "COMPLETE_BLACKOUT_AND_RECOVERY",
        }
        scenario = scenario_aliases.get(raw_scenario, raw_scenario)
        steps = int(body.get("steps", 6))
        dispatch = bool(body.get("dispatch", True))

        cfg = sim_mod.SimulationConfig(
            train_no=str(body.get("trainNo") or "12723"),
            service_date=str(body.get("serviceDate") or "2026-12-18"),
            journey_id=body.get("journeyId", "jrn-sim-12723"),
            steps=steps,
        )
        try:
            events = sim_mod.generate_scenario(scenario, cfg)
        except ValueError as exc:
            return 400, {"error": {"code": "INVALID_SCENARIO", "message": str(exc)}}

        if dispatch and events:
            entries = [
                {
                    "EventBusName": "catch-train-bus",
                    "Source": "catch-train",
                    "DetailType": evt["detailType"],
                    "Detail": json.dumps(evt),
                }
                for evt in events
            ]
            self.put_events(Entries=entries)

        return 200, {
            "scenario": scenario,
            "dispatched": dispatch,
            "summary": sim_mod.summarize_sequence(events),
            "events": events,
        }


def make_http_handler(runtime: LocalCatchTrainRuntime) -> type[BaseHTTPRequestHandler]:
    """Bind a ThreadingHTTPServer request handler class to the shared runtime."""

    class CatchTrainHttpHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send_cors_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Session-Id")

        def _write_json(self, status_code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status_code)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _handle_request(self, method: str) -> None:
            parsed = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
            headers = {k: v for k, v in self.headers.items()}
            length = int(self.headers.get("Content-Length") or 0)
            body_text = self.rfile.read(length).decode("utf-8") if length > 0 else ""

            status_code, payload = runtime.dispatch_http(
                method=method,
                raw_path=parsed.path,
                query_params=qs,
                headers=headers,
                body_text=body_text,
            )
            self._write_json(status_code, payload)

        def do_GET(self) -> None:  # noqa: N802
            self._handle_request("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle_request("POST")

        def do_PATCH(self) -> None:  # noqa: N802
            self._handle_request("PATCH")

        def log_message(self, format: str, *args: Any) -> None:
            sys.stdout.write(f"[local_server] {self.address_string()} - {format % args}\n")

    return CatchTrainHttpHandler


def run_smoke_test() -> None:
    """Start local server on an ephemeral port, verify /api/v1/health, /stations/BZA/layout & /local/events."""
    from urllib.request import ProxyHandler, Request, build_opener

    _load_dotenv()
    opener = build_opener(ProxyHandler({}))
    runtime = LocalCatchTrainRuntime()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_http_handler(runtime))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with opener.open(f"{base}/api/v1/health") as health_resp:
            assert health_resp.status == 200
            health_data = json.loads(health_resp.read().decode("utf-8"))
            assert health_data["status"] == "ok"

        with opener.open(f"{base}/api/v1/stations/BZA/layout?from=1&to=6&stepFree=true") as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["layout"]["stationCode"] == "BZA"
            assert data["recommendedTransfer"]["stepFree"] is True

        req = Request(
            f"{base}/api/v1/simulator/run",
            data=json.dumps({"scenario": "DENSE_FOG", "steps": 3}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req) as sim_resp:
            assert sim_resp.status == 200

        with opener.open(f"{base}/api/v1/local/events") as ev_resp:
            assert ev_resp.status == 200
            ev_data = json.loads(ev_resp.read().decode("utf-8"))
            assert ev_data["count"] > 0

        print(
            f"LOCAL_SERVER_SMOKE_TEST_OK | station=BZA(200) | "
            f"local_events={ev_data['count']}"
        )
    finally:
        server.shutdown()
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="catch-train local development server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Run a quick startup smoke test and exit.",
    )
    args = parser.parse_args()

    _load_dotenv()
    if args.smoke_test:
        run_smoke_test()
        return

    runtime = LocalCatchTrainRuntime()
    server = ThreadingHTTPServer((args.host, args.port), make_http_handler(runtime))
    print(f"catch-train local server listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down local server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
