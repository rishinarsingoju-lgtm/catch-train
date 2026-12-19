"""Pure-Python domain logic for the realtime-push slice.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Implements:
- WebSocket push message envelope builders aligned with shared/schemas/api.py
  (RISK_UPDATED, ALERT_TRIGGERED, ALERT_ESCALATED, PLAN_B_READY, SUBSCRIBED, PONG, ERROR)
- EventBridge -> WebSocket push message mapper
- Incoming $default client action parser (subscribe, unsubscribe, ping)
- Stale-connection detection helper (HTTP 410 / GoneException)
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Literal, Mapping, TypeAlias

CONNECTION_TTL_SECONDS = 6 * 60 * 60  # 6 hours

WsPushType: TypeAlias = Literal[
    "SUBSCRIBED",
    "RISK_UPDATED",
    "ALERT_TRIGGERED",
    "ALERT_ESCALATED",
    "PLAN_B_READY",
    "PONG",
    "ERROR",
]

ClientActionType: TypeAlias = Literal["subscribe", "unsubscribe", "ping"]

SUPPORTED_EVENTBRIDGE_TYPES: frozenset[str] = frozenset(
    {
        "ConnectionRiskEvaluated",
        "AlertTriggered",
        "AlertEscalated",
        "PlanBGenerated",
    }
)


@dataclass(frozen=True, slots=True)
class ParsedClientAction:
    """Normalized incoming WebSocket $default action."""

    action: ClientActionType
    journey_id: str | None = None
    share_token: str | None = None


@dataclass(frozen=True, slots=True)
class ClientActionParseError(ValueError):
    """Structured error raised when a $default WebSocket message is invalid."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class DeliveryOutcome:
    """Outcome of posting a payload to a single WebSocket connection."""

    conn_id: str
    pk: str
    sk: str
    delivered: bool
    stale: bool
    error: str | None = None


def format_utc(dt: datetime | None = None) -> str:
    """Format an aware UTC datetime (or current UTC time) as ISO 8601 with 'Z'."""
    target = dt or datetime.now(timezone.utc)
    utc_dt = (
        target.astimezone(timezone.utc)
        if target.tzinfo
        else target.replace(tzinfo=timezone.utc)
    )
    return utc_dt.isoformat().replace("+00:00", "Z")


def build_ws_message(
    *,
    msg_type: WsPushType,
    journey_id: str,
    payload: dict[str, Any],
    timestamp: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Build a WebSocket push envelope aligned with BaseWsPushMessage in api.py."""
    envelope: dict[str, Any] = {
        "type": msg_type,
        "journeyId": journey_id,
        "timestamp": timestamp or format_utc(),
        "payload": payload,
    }
    if correlation_id is not None:
        envelope["correlationId"] = correlation_id
    return envelope


def build_risk_updated_message(
    journey_id: str,
    risk_payload: dict[str, Any],
    *,
    timestamp: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    return build_ws_message(
        msg_type="RISK_UPDATED",
        journey_id=journey_id,
        payload=risk_payload,
        timestamp=timestamp,
        correlation_id=correlation_id,
    )


def build_alert_triggered_message(
    journey_id: str,
    alert_payload: dict[str, Any],
    *,
    timestamp: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    return build_ws_message(
        msg_type="ALERT_TRIGGERED",
        journey_id=journey_id,
        payload=alert_payload,
        timestamp=timestamp,
        correlation_id=correlation_id,
    )


def build_alert_escalated_message(
    journey_id: str,
    escalation_payload: dict[str, Any],
    *,
    timestamp: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    return build_ws_message(
        msg_type="ALERT_ESCALATED",
        journey_id=journey_id,
        payload=escalation_payload,
        timestamp=timestamp,
        correlation_id=correlation_id,
    )


def build_plan_b_ready_message(
    journey_id: str,
    plan_b_payload: dict[str, Any],
    *,
    timestamp: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    return build_ws_message(
        msg_type="PLAN_B_READY",
        journey_id=journey_id,
        payload=plan_b_payload,
        timestamp=timestamp,
        correlation_id=correlation_id,
    )


def build_subscribed_message(
    journey_id: str,
    conn_id: str,
    *,
    journey_status: str = "ACTIVE",
    timestamp: str | None = None,
) -> dict[str, Any]:
    return build_ws_message(
        msg_type="SUBSCRIBED",
        journey_id=journey_id,
        payload={"connId": conn_id, "journeyStatus": journey_status},
        timestamp=timestamp,
    )


def build_pong_message(
    journey_id: str = "",
    *,
    server_time: str | None = None,
) -> dict[str, Any]:
    now_iso = server_time or format_utc()
    return build_ws_message(
        msg_type="PONG",
        journey_id=journey_id,
        payload={"serverTime": now_iso},
        timestamp=now_iso,
    )


def build_error_message(
    code: str,
    message: str,
    *,
    journey_id: str = "",
    timestamp: str | None = None,
) -> dict[str, Any]:
    return build_ws_message(
        msg_type="ERROR",
        journey_id=journey_id,
        payload={"code": code, "message": message},
        timestamp=timestamp,
    )


def map_eventbridge_to_ws_message(
    *,
    detail_type: str,
    journey_id: str,
    detail: dict[str, Any],
    occurred_at: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any] | None:
    """Translate a supported EventBridge domain event into a WebSocket push message."""
    if detail_type == "ConnectionRiskEvaluated":
        return build_risk_updated_message(
            journey_id,
            detail,
            timestamp=occurred_at,
            correlation_id=correlation_id,
        )
    if detail_type == "AlertTriggered":
        return build_alert_triggered_message(
            journey_id,
            detail,
            timestamp=occurred_at,
            correlation_id=correlation_id,
        )
    if detail_type == "AlertEscalated":
        return build_alert_escalated_message(
            journey_id,
            detail,
            timestamp=occurred_at,
            correlation_id=correlation_id,
        )
    if detail_type == "PlanBGenerated":
        payload = {
            "triggerReason": detail.get("triggerReason", "RISK_ESCALATION"),
            "alternatives": detail.get("options") or detail.get("alternatives") or [],
        }
        return build_plan_b_ready_message(
            journey_id,
            payload,
            timestamp=occurred_at,
            correlation_id=correlation_id,
        )
    return None


def parse_client_action(raw_body: str | Mapping[str, Any] | None) -> ParsedClientAction:
    """Parse and validate incoming $default WebSocket message (subscribe, unsubscribe, ping)."""
    if raw_body is None or raw_body == "":
        raise ClientActionParseError(
            code="EMPTY_MESSAGE",
            message="WebSocket message body is empty.",
        )

    data: Mapping[str, Any]
    if isinstance(raw_body, str):
        try:
            loaded = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise ClientActionParseError(
                code="INVALID_JSON",
                message=f"Malformed JSON payload: {exc.msg}",
            ) from exc
        if not isinstance(loaded, Mapping):
            raise ClientActionParseError(
                code="INVALID_PAYLOAD",
                message="WebSocket message must be a JSON object.",
            )
        data = loaded
    elif isinstance(raw_body, Mapping):
        data = raw_body
    else:
        raise ClientActionParseError(
            code="INVALID_PAYLOAD",
            message="Unsupported WebSocket payload type.",
        )

    raw_action = str(data.get("action") or data.get("type") or "").strip().lower()
    if raw_action not in {"subscribe", "unsubscribe", "ping"}:
        raise ClientActionParseError(
            code="UNSUPPORTED_ACTION",
            message=f"Unsupported action: {raw_action or '<missing>'}.",
        )

    journey_id_raw = data.get("journeyId")
    journey_id = str(journey_id_raw).strip() if journey_id_raw else None
    share_token_raw = data.get("shareToken")
    share_token = str(share_token_raw).strip() if share_token_raw else None

    if raw_action == "subscribe" and not journey_id:
        raise ClientActionParseError(
            code="MISSING_JOURNEY_ID",
            message="subscribe action requires a non-empty journeyId.",
        )

    return ParsedClientAction(
        action=raw_action,  # type: ignore[arg-type]
        journey_id=journey_id,
        share_token=share_token,
    )


def is_stale_connection_error(exc: BaseException) -> bool:
    """Return True if an API Gateway Management API error indicates HTTP 410 / GoneException."""
    if exc.__class__.__name__ == "GoneException":
        return True

    status_code = getattr(exc, "status_code", None)
    if status_code == 410:
        return True

    response = getattr(exc, "response", None)
    if isinstance(response, Mapping):
        err = response.get("Error") or {}
        if isinstance(err, Mapping) and err.get("Code") == "GoneException":
            return True
        meta = response.get("ResponseMetadata") or {}
        if isinstance(meta, Mapping) and meta.get("HTTPStatusCode") == 410:
            return True

    return False


def filter_stale_connections(
    outcomes: Iterable[DeliveryOutcome],
) -> list[tuple[str, str, str]]:
    """Extract (conn_id, pk, sk) tuples for connections marked stale (HTTP 410 / Gone)."""
    return [(o.conn_id, o.pk, o.sk) for o in outcomes if o.stale]


if __name__ == "__main__":
    # 1. Message builder checks
    risk_msg = build_risk_updated_message(
        "jrn-1",
        {"overallRiskLevel": "HIGH_RISK", "survivalProbability": 0.44},
        timestamp="2026-12-18T08:00:00Z",
        correlation_id="corr-1",
    )
    assert risk_msg["type"] == "RISK_UPDATED" and risk_msg["journeyId"] == "jrn-1"

    alert_msg = build_alert_triggered_message("jrn-1", {"alertId": "alt-1"})
    esc_msg = build_alert_escalated_message("jrn-1", {"alertId": "alt-1", "escalationLevel": 2})
    planb_msg = build_plan_b_ready_message("jrn-1", {"alternatives": []})
    pong_msg = build_pong_message("jrn-1", server_time="2026-12-18T08:00:01Z")
    err_msg = build_error_message("INVALID_JSON", "Bad JSON", journey_id="jrn-1")
    assert alert_msg["type"] == "ALERT_TRIGGERED"
    assert esc_msg["type"] == "ALERT_ESCALATED"
    assert planb_msg["type"] == "PLAN_B_READY"
    assert pong_msg["payload"]["serverTime"] == "2026-12-18T08:00:01Z"
    assert err_msg["payload"]["code"] == "INVALID_JSON"

    # 2. Action parser checks (subscribe, unsubscribe, ping, invalid)
    p_sub = parse_client_action('{"action":"SUBSCRIBE","journeyId":"jrn-1"}')
    assert p_sub.action == "subscribe" and p_sub.journey_id == "jrn-1"
    p_unsub = parse_client_action({"action": "unsubscribe", "journeyId": "jrn-1"})
    assert p_unsub.action == "unsubscribe"
    p_ping = parse_client_action('{"action":"ping"}')
    assert p_ping.action == "ping"

    try:
        parse_client_action('{"action":"subscribe"}')
        raise AssertionError("Expected ClientActionParseError")
    except ClientActionParseError as err:
        assert err.code == "MISSING_JOURNEY_ID"

    # 3. Stale-connection detection & filtering
    class GoneException(Exception):
        pass

    class Http410Error(Exception):
        response = {"ResponseMetadata": {"HTTPStatusCode": 410}, "Error": {"Code": "GoneException"}}

    assert is_stale_connection_error(GoneException("gone"))
    assert is_stale_connection_error(Http410Error("410"))
    assert not is_stale_connection_error(RuntimeError("timeout"))

    stale = filter_stale_connections(
        [
            DeliveryOutcome("c1", "JOURNEY#jrn-1", "CONN#c1", True, False),
            DeliveryOutcome("c2", "JOURNEY#jrn-1", "CONN#c2", False, True, "GoneException"),
        ]
    )
    assert stale == [("c2", "JOURNEY#jrn-1", "CONN#c2")]

    print("REALTIME_DOMAIN_SMOKE_TEST_OK")
