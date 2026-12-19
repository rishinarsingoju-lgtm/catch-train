"""Pure-Python domain logic for the escalation-orchestrator slice.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Implements:
- Escalation wait timer calculation:
  - HIGH_RISK: 120s prod / 10s demo mode
  - CRITICAL / MISSED: 30s prod / 5s demo mode
- State evaluation decision: CANCEL | ESCALATE_TIER2 | WAIT
- Deterministic SNS notification payload formatting (plain text + JSON metadata)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, TypeAlias

AlertState: TypeAlias = Literal[
    "OPEN",
    "SEEN",
    "ACKED",
    "ACTED",
    "ESCALATED",
    "EXPIRED",
]

RiskLevel: TypeAlias = Literal[
    "ON_TRACK",
    "CAUTION",
    "HIGH_RISK",
    "CRITICAL",
    "MISSED",
]

EscalationAction: TypeAlias = Literal[
    "CANCEL",
    "WAIT",
    "ESCALATE_TIER2",
]

HIGH_RISK_WAIT_PROD_SECONDS = 120
HIGH_RISK_WAIT_DEMO_SECONDS = 10
CRITICAL_WAIT_PROD_SECONDS = 30
CRITICAL_WAIT_DEMO_SECONDS = 5

TERMINAL_OR_CANCEL_STATES: frozenset[str] = frozenset({"ACKED", "ACTED", "EXPIRED"})
SHORTENED_RISK_LEVELS: frozenset[str] = frozenset({"CRITICAL", "MISSED"})


@dataclass(frozen=True, slots=True)
class EscalationPolicy:
    """Computed escalation wait policy for an alert."""

    risk_level: RiskLevel
    demo_mode: bool
    wait_seconds: int
    shortened_wait: bool
    trigger_plan_b: bool


@dataclass(frozen=True, slots=True)
class EscalationInput:
    """Inputs for deciding whether to CANCEL, WAIT, or ESCALATE_TIER2."""

    journey_id: str
    alert_id: str
    alert_state: AlertState
    risk_level: RiskLevel
    triggered_at: str
    evaluated_at: str
    demo_mode: bool = False
    escalation_level: int = 0
    alert_title: str = "Connection Risk Alert"
    alert_message: str = "Your train connection is at risk."
    connection_station_code: str | None = None
    survival_percentage: float | None = None
    already_escalated_tier2: bool = False


@dataclass(frozen=True, slots=True)
class SnsNotificationPayload:
    """Deterministic SNS notification payload for Tier-2 push escalation."""

    subject: str
    plain_text: str
    metadata: dict[str, Any]
    default_message: str


@dataclass(frozen=True, slots=True)
class EscalationDecision:
    """Outcome of evaluating an alert against escalation timers and lifecycle state."""

    action: EscalationAction
    reason: str
    wait_seconds: int
    elapsed_seconds: float
    remaining_wait_seconds: int
    should_cancel: bool
    should_escalate_tier2: bool
    should_trigger_plan_b: bool
    escalate_after_utc: str
    target_channels: list[str] = field(default_factory=list)
    sns_payload: SnsNotificationPayload | None = None


def parse_utc(value: str | datetime) -> datetime:
    """Parse an ISO 8601 UTC string or datetime into an aware UTC datetime."""
    if isinstance(value, datetime):
        return (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def format_utc(dt: datetime) -> str:
    """Format a datetime as canonical ISO 8601 UTC with trailing 'Z'."""
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def compute_escalation_policy(
    risk_level: RiskLevel,
    *,
    demo_mode: bool = False,
) -> EscalationPolicy:
    """Calculate escalation wait timer and Plan B policy for a risk level."""
    if risk_level in SHORTENED_RISK_LEVELS:
        wait_seconds = (
            CRITICAL_WAIT_DEMO_SECONDS if demo_mode else CRITICAL_WAIT_PROD_SECONDS
        )
        return EscalationPolicy(
            risk_level=risk_level,
            demo_mode=demo_mode,
            wait_seconds=wait_seconds,
            shortened_wait=True,
            trigger_plan_b=True,
        )

    wait_seconds = (
        HIGH_RISK_WAIT_DEMO_SECONDS if demo_mode else HIGH_RISK_WAIT_PROD_SECONDS
    )
    return EscalationPolicy(
        risk_level=risk_level,
        demo_mode=demo_mode,
        wait_seconds=wait_seconds,
        shortened_wait=False,
        trigger_plan_b=risk_level == "HIGH_RISK",
    )


def format_sns_notification(
    *,
    journey_id: str,
    alert_id: str,
    risk_level: RiskLevel,
    title: str,
    message: str,
    escalated_at: str,
    escalation_level: int = 2,
    connection_station_code: str | None = None,
    survival_percentage: float | None = None,
) -> SnsNotificationPayload:
    """Build deterministic SNS plain-text and JSON metadata payload."""
    station_part = f" at {connection_station_code}" if connection_station_code else ""
    prob_part = (
        f" (survival {survival_percentage:.0f}%)"
        if survival_percentage is not None
        else ""
    )
    subject = f"[catch-train] {risk_level}{station_part}: {title}"[:100]
    plain_text = (
        f"{title}{station_part}{prob_part}\n"
        f"{message}\n"
        f"Journey: {journey_id} | Alert: {alert_id} | Escalated: {escalated_at}"
    )

    metadata: dict[str, Any] = {
        "project": "catch-train",
        "journeyId": journey_id,
        "alertId": alert_id,
        "riskLevel": risk_level,
        "escalationLevel": escalation_level,
        "escalatedAt": escalated_at,
        "action": "OPEN_PLAN_B",
    }
    if connection_station_code is not None:
        metadata["connectionStationCode"] = connection_station_code
    if survival_percentage is not None:
        metadata["survivalPercentage"] = round(survival_percentage, 2)

    envelope = {
        "title": title,
        "message": message,
        "plainText": plain_text,
        "metadata": metadata,
    }
    return SnsNotificationPayload(
        subject=subject,
        plain_text=plain_text,
        metadata=metadata,
        default_message=json.dumps(envelope, ensure_ascii=False),
    )


def evaluate_escalation(inp: EscalationInput) -> EscalationDecision:
    """Evaluate whether an alert should CANCEL, WAIT, or ESCALATE_TIER2."""
    policy = compute_escalation_policy(inp.risk_level, demo_mode=inp.demo_mode)
    triggered_dt = parse_utc(inp.triggered_at)
    eval_dt = parse_utc(inp.evaluated_at)
    eval_iso = format_utc(eval_dt)
    escalate_after_dt = triggered_dt + timedelta(seconds=policy.wait_seconds)
    escalate_after_iso = format_utc(escalate_after_dt)

    elapsed_seconds = max(0.0, (eval_dt - triggered_dt).total_seconds())
    remaining_wait = max(0, int((escalate_after_dt - eval_dt).total_seconds()))

    if inp.alert_state in TERMINAL_OR_CANCEL_STATES:
        return EscalationDecision(
            action="CANCEL",
            reason=f"alert_already_{inp.alert_state.lower()}",
            wait_seconds=policy.wait_seconds,
            elapsed_seconds=round(elapsed_seconds, 2),
            remaining_wait_seconds=0,
            should_cancel=True,
            should_escalate_tier2=False,
            should_trigger_plan_b=False,
            escalate_after_utc=escalate_after_iso,
            target_channels=[],
            sns_payload=None,
        )

    if inp.already_escalated_tier2 or inp.alert_state == "ESCALATED":
        return EscalationDecision(
            action="CANCEL",
            reason="already_escalated_tier2",
            wait_seconds=policy.wait_seconds,
            elapsed_seconds=round(elapsed_seconds, 2),
            remaining_wait_seconds=0,
            should_cancel=True,
            should_escalate_tier2=False,
            should_trigger_plan_b=False,
            escalate_after_utc=escalate_after_iso,
            target_channels=[],
            sns_payload=None,
        )

    if elapsed_seconds < policy.wait_seconds:
        return EscalationDecision(
            action="WAIT",
            reason=(
                f"awaiting_ack_window:{elapsed_seconds:.0f}s<{policy.wait_seconds}s"
            ),
            wait_seconds=policy.wait_seconds,
            elapsed_seconds=round(elapsed_seconds, 2),
            remaining_wait_seconds=remaining_wait,
            should_cancel=False,
            should_escalate_tier2=False,
            should_trigger_plan_b=False,
            escalate_after_utc=escalate_after_iso,
            target_channels=["WS"],
            sns_payload=None,
        )

    target_channels = ["PUSH", "WS"]
    if inp.risk_level == "MISSED":
        target_channels.append("CIRCLE")

    sns_payload = format_sns_notification(
        journey_id=inp.journey_id,
        alert_id=inp.alert_id,
        risk_level=inp.risk_level,
        title=inp.alert_title,
        message=inp.alert_message,
        escalated_at=eval_iso,
        escalation_level=max(2, inp.escalation_level + 1),
        connection_station_code=inp.connection_station_code,
        survival_percentage=inp.survival_percentage,
    )

    return EscalationDecision(
        action="ESCALATE_TIER2",
        reason=(
            f"unacknowledged_after_{elapsed_seconds:.0f}s_limit_{policy.wait_seconds}s"
        ),
        wait_seconds=policy.wait_seconds,
        elapsed_seconds=round(elapsed_seconds, 2),
        remaining_wait_seconds=0,
        should_cancel=False,
        should_escalate_tier2=True,
        should_trigger_plan_b=policy.trigger_plan_b,
        escalate_after_utc=escalate_after_iso,
        target_channels=target_channels,
        sns_payload=sns_payload,
    )


if __name__ == "__main__":
    # 1. Policy timer checks (prod vs demo mode)
    p_high_prod = compute_escalation_policy("HIGH_RISK", demo_mode=False)
    p_high_demo = compute_escalation_policy("HIGH_RISK", demo_mode=True)
    p_crit_prod = compute_escalation_policy("CRITICAL", demo_mode=False)
    p_crit_demo = compute_escalation_policy("CRITICAL", demo_mode=True)
    p_miss_prod = compute_escalation_policy("MISSED", demo_mode=False)
    assert p_high_prod.wait_seconds == 120 and not p_high_prod.shortened_wait
    assert p_high_demo.wait_seconds == 10
    assert p_crit_prod.wait_seconds == 30 and p_crit_prod.shortened_wait
    assert p_crit_demo.wait_seconds == 5 and p_crit_demo.shortened_wait
    assert p_miss_prod.wait_seconds == 30 and p_miss_prod.trigger_plan_b

    # 2. Normal WAIT before 120s window expires
    wait_dec = evaluate_escalation(
        EscalationInput(
            journey_id="jrn-1",
            alert_id="alt-1",
            alert_state="OPEN",
            risk_level="HIGH_RISK",
            triggered_at="2026-12-18T07:00:00Z",
            evaluated_at="2026-12-18T07:00:45Z",
            demo_mode=False,
        )
    )
    assert wait_dec.action == "WAIT" and wait_dec.remaining_wait_seconds == 75

    # 3. Shortened CRITICAL wait expires at 30s -> ESCALATE_TIER2 + SNS payload
    crit_dec = evaluate_escalation(
        EscalationInput(
            journey_id="jrn-1",
            alert_id="alt-2",
            alert_state="SEEN",
            risk_level="CRITICAL",
            triggered_at="2026-12-18T07:00:00Z",
            evaluated_at="2026-12-18T07:00:35Z",
            demo_mode=False,
            connection_station_code="SC",
            survival_percentage=22.0,
        )
    )
    assert crit_dec.action == "ESCALATE_TIER2"
    assert crit_dec.should_escalate_tier2 and crit_dec.should_trigger_plan_b
    assert crit_dec.sns_payload is not None
    assert "SC" in crit_dec.sns_payload.plain_text
    assert crit_dec.sns_payload.metadata["action"] == "OPEN_PLAN_B"

    # 4. CANCEL when alert is ACKED / ACTED / EXPIRED
    cancel_dec = evaluate_escalation(
        EscalationInput(
            journey_id="jrn-1",
            alert_id="alt-2",
            alert_state="ACKED",
            risk_level="CRITICAL",
            triggered_at="2026-12-18T07:00:00Z",
            evaluated_at="2026-12-18T07:00:40Z",
        )
    )
    assert cancel_dec.action == "CANCEL" and cancel_dec.should_cancel

    print(
        f"ESCALATION_DOMAIN_SMOKE_TEST_OK | wait={wait_dec.action}({wait_dec.remaining_wait_seconds}s) | "
        f"crit={crit_dec.action}({crit_dec.wait_seconds}s) | cancel={cancel_dec.action}"
    )
