"""Pure-Python domain logic for the alert-lifecycle slice.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Implements:
- Locked 6-state lifecycle: OPEN -> SEEN -> ACKED | ACTED | ESCALATED | EXPIRED
- Trigger rules on risk-level transitions (CAUTION, HIGH_RISK, CRITICAL, MISSED)
  or >20-point survival probability drop within 5 minutes
- 10-minute post-dismissal cooldown (bypassed for PLATFORM_CHANGE, CANCELLATION, MISSED_CONNECTION)
- 5-point / 30-second hysteresis buffer before upgrading a risk level to a healthier tier
- Superseding older OPEN/SEEN alerts on the same journey/train (-> EXPIRED)
- Deterministic EN + HI fallback alert wording templates
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Literal, Sequence, TypeAlias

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

AlertCategory: TypeAlias = Literal[
    "CONNECTION_RISK",
    "FOG_DELAY",
    "PLATFORM_CHANGE",
    "CANCELLATION",
    "MISSED_CONNECTION",
    "DISRUPTION_DETECTED",
    "TRAIN_RESCHEDULED",
]

AlertSeverity: TypeAlias = Literal["INFO", "WARNING", "CRITICAL"]
LanguageCode: TypeAlias = Literal["en", "hi"]

COOLDOWN_SECONDS = 10 * 60.0  # 10 minutes
RAPID_DROP_THRESHOLD_POINTS = 20.0
RAPID_DROP_WINDOW_SECONDS = 5 * 60.0  # 5 minutes
HYSTERESIS_BUFFER_POINTS = 5.0
HYSTERESIS_HOLD_SECONDS = 30.0

COOLDOWN_BYPASS_TYPES: frozenset[AlertCategory] = frozenset(
    {
        "PLATFORM_CHANGE",
        "CANCELLATION",
        "MISSED_CONNECTION",
    }
)

ALERTABLE_RISK_LEVELS: frozenset[RiskLevel] = frozenset(
    {
        "CAUTION",
        "HIGH_RISK",
        "CRITICAL",
        "MISSED",
    }
)

RISK_ORDER: dict[RiskLevel, int] = {
    "ON_TRACK": 0,
    "CAUTION": 1,
    "HIGH_RISK": 2,
    "CRITICAL": 3,
    "MISSED": 4,
}

# Lower survival-percentage boundary for entering each risk level
RISK_HEALTHIER_THRESHOLDS: dict[RiskLevel, float] = {
    "ON_TRACK": 85.0,
    "CAUTION": 60.0,
    "HIGH_RISK": 30.0,
    "CRITICAL": 0.0,
    "MISSED": 0.0,
}

ALLOWED_STATE_TRANSITIONS: dict[AlertState, frozenset[AlertState]] = {
    "OPEN": frozenset({"SEEN", "ACKED", "ACTED", "ESCALATED", "EXPIRED"}),
    "SEEN": frozenset({"ACKED", "ACTED", "ESCALATED", "EXPIRED"}),
    "ESCALATED": frozenset({"ACKED", "ACTED", "EXPIRED"}),
    "ACKED": frozenset(),
    "ACTED": frozenset(),
    "EXPIRED": frozenset(),
}


class InvalidStateTransitionError(ValueError):
    """Raised when attempting an illegal alert lifecycle state transition."""


@dataclass(frozen=True, slots=True)
class AlertRecord:
    """Domain representation of an alert across its 6-state lifecycle."""

    alert_id: str
    journey_id: str
    alert_type: AlertCategory
    severity: AlertSeverity
    state: AlertState
    title: str
    message: str
    triggered_at: str
    train_no: str | None = None
    leg_index: int | None = None
    risk_level: RiskLevel | None = None
    survival_percentage: float | None = None
    escalation_level: int = 0
    seen_at: str | None = None
    acked_at: str | None = None
    acted_at: str | None = None
    escalated_at: str | None = None
    expired_at: str | None = None
    actor_id: str | None = None
    superseded_by: str | None = None


@dataclass(frozen=True, slots=True)
class RiskHysteresisState:
    """Previous risk evaluation state used for hysteresis and rapid-drop detection."""

    risk_level: RiskLevel
    survival_percentage: float
    evaluated_at: str
    recovery_candidate_since: str | None = None


@dataclass(frozen=True, slots=True)
class HysteresisResult:
    """Output of risk-level stabilization with 5-point / 30-second hysteresis."""

    effective_risk_level: RiskLevel
    raw_risk_level: RiskLevel
    hysteresis_held: bool
    recovery_candidate_since: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class AlertEvaluationInput:
    """Inputs for deciding whether to trigger, suppress, or supersede alerts."""

    journey_id: str
    new_alert_id: str
    evaluated_at: str
    alert_type: AlertCategory
    raw_risk_level: RiskLevel | None = None
    survival_percentage: float | None = None
    train_no: str | None = None
    leg_index: int | None = None
    language: LanguageCode = "en"
    station_code: str | None = None
    old_platform: str | None = None
    new_platform: str | None = None
    delay_minutes: float | None = None
    previous_risk_state: RiskHysteresisState | None = None
    existing_alerts: Sequence[AlertRecord] = ()


@dataclass(frozen=True, slots=True)
class AlertEvaluationDecision:
    """Pure decision result for an incoming risk or disruption event."""

    should_trigger: bool
    reason: str
    suppressed_by_cooldown: bool
    cooldown_bypassed: bool
    effective_risk_level: RiskLevel | None
    hysteresis_held: bool
    next_hysteresis_state: RiskHysteresisState | None
    new_alert: AlertRecord | None
    superseded_alerts: list[AlertRecord] = field(default_factory=list)


def parse_utc(value: str | datetime) -> datetime:
    """Parse ISO 8601 UTC string or datetime into an aware UTC datetime."""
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
    """Format a datetime as ISO 8601 UTC with trailing 'Z'."""
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def can_transition(current: AlertState, target: AlertState) -> bool:
    """Check whether `current -> target` is permitted in the 6-state lifecycle."""
    return target in ALLOWED_STATE_TRANSITIONS[current]


def transition_alert_state(
    alert: AlertRecord,
    target_state: AlertState,
    *,
    at_utc: str,
    actor_id: str | None = None,
    superseded_by: str | None = None,
) -> AlertRecord:
    """Transition an AlertRecord to a new lifecycle state with validation."""
    if not can_transition(alert.state, target_state):
        raise InvalidStateTransitionError(
            f"Illegal alert transition {alert.state} -> {target_state} for {alert.alert_id}"
        )

    ts = format_utc(parse_utc(at_utc))
    updates: dict[str, object] = {"state": target_state}
    if actor_id is not None:
        updates["actor_id"] = actor_id

    if target_state == "SEEN":
        updates["seen_at"] = ts
    elif target_state == "ACKED":
        updates["acked_at"] = ts
    elif target_state == "ACTED":
        updates["acted_at"] = ts
    elif target_state == "ESCALATED":
        updates["escalated_at"] = ts
        updates["escalation_level"] = alert.escalation_level + 1
    elif target_state == "EXPIRED":
        updates["expired_at"] = ts
        if superseded_by is not None:
            updates["superseded_by"] = superseded_by

    return replace(alert, **updates)  # type: ignore[arg-type]


def _raw_risk_level_from_survival(survival_percentage: float) -> RiskLevel:
    if survival_percentage >= 85.0:
        return "ON_TRACK"
    if survival_percentage >= 60.0:
        return "CAUTION"
    if survival_percentage >= 30.0:
        return "HIGH_RISK"
    return "CRITICAL"


def apply_risk_hysteresis(
    *,
    previous: RiskHysteresisState | None,
    raw_risk_level: RiskLevel,
    survival_percentage: float,
    evaluated_at: str,
) -> HysteresisResult:
    """Apply a 5-point / 30-second hysteresis buffer when upgrading to a healthier tier.

    Worsening transitions apply immediately. Upgrades back to a healthier tier
    require both:
    - survival_percentage >= target_threshold + 5.0 points
    - sustained for >= 30 seconds
    """
    eval_dt = parse_utc(evaluated_at)
    eval_iso = format_utc(eval_dt)

    if previous is None:
        return HysteresisResult(
            effective_risk_level=raw_risk_level,
            raw_risk_level=raw_risk_level,
            hysteresis_held=False,
            recovery_candidate_since=None,
            reason="initial_evaluation",
        )

    prev_rank = RISK_ORDER[previous.risk_level]
    raw_rank = RISK_ORDER[raw_risk_level]

    # Worsening or unchanged risk applies immediately with no hysteresis buffer
    if raw_rank >= prev_rank:
        return HysteresisResult(
            effective_risk_level=raw_risk_level,
            raw_risk_level=raw_risk_level,
            hysteresis_held=False,
            recovery_candidate_since=None,
            reason="worsened_or_unchanged",
        )

    # Cannot leave MISSED automatically via probability recovery
    if previous.risk_level == "MISSED":
        return HysteresisResult(
            effective_risk_level="MISSED",
            raw_risk_level=raw_risk_level,
            hysteresis_held=True,
            recovery_candidate_since=None,
            reason="missed_locked",
        )

    # Upgrading to a healthier tier: step one tier healthier or check target threshold + 5 pts
    healthier_target = raw_risk_level
    required_pct = RISK_HEALTHIER_THRESHOLDS[healthier_target] + HYSTERESIS_BUFFER_POINTS
    if survival_percentage < required_pct:
        # Try intermediate tier if jumping multiple tiers (e.g. CRITICAL -> ON_TRACK at 86%)
        for candidate in ("CAUTION", "HIGH_RISK"):
            if RISK_ORDER[candidate] < prev_rank and RISK_ORDER[candidate] > raw_rank:
                cand_req = RISK_HEALTHIER_THRESHOLDS[candidate] + HYSTERESIS_BUFFER_POINTS
                if survival_percentage >= cand_req:
                    healthier_target = candidate
                    required_pct = cand_req
                    break

    if survival_percentage < required_pct:
        return HysteresisResult(
            effective_risk_level=previous.risk_level,
            raw_risk_level=raw_risk_level,
            hysteresis_held=True,
            recovery_candidate_since=None,
            reason=(
                f"hysteresis_points_not_met: {survival_percentage:.1f}% < "
                f"{required_pct:.1f}% required for {healthier_target}"
            ),
        )

    candidate_since = previous.recovery_candidate_since or eval_iso
    elapsed = (eval_dt - parse_utc(candidate_since)).total_seconds()
    if elapsed < HYSTERESIS_HOLD_SECONDS:
        return HysteresisResult(
            effective_risk_level=previous.risk_level,
            raw_risk_level=raw_risk_level,
            hysteresis_held=True,
            recovery_candidate_since=candidate_since,
            reason=(
                f"hysteresis_duration_not_met: {elapsed:.1f}s < "
                f"{HYSTERESIS_HOLD_SECONDS:.0f}s"
            ),
        )

    return HysteresisResult(
        effective_risk_level=healthier_target,
        raw_risk_level=raw_risk_level,
        hysteresis_held=False,
        recovery_candidate_since=None,
        reason=f"upgraded_to_{healthier_target}",
    )


def format_fallback_alert_wording(
    *,
    alert_type: AlertCategory,
    risk_level: RiskLevel | None = None,
    survival_percentage: float | None = None,
    language: LanguageCode = "en",
    train_no: str | None = None,
    station_code: str | None = None,
    old_platform: str | None = None,
    new_platform: str | None = None,
    delay_minutes: float | None = None,
) -> tuple[str, str]:
    """Deterministic EN/HI alert title & message templates (no Bedrock dependency)."""
    train_label = f"Train {train_no}" if train_no else "Your train"
    train_label_hi = f"ट्रेन {train_no}" if train_no else "आपकी ट्रेन"
    stn = station_code or "junction"
    prob_txt = f"{survival_percentage:.0f}%" if survival_percentage is not None else "low"
    delay_txt = f"{delay_minutes:.0f} min" if delay_minutes is not None else "some"

    if language == "hi":
        if alert_type == "PLATFORM_CHANGE":
            old_p = old_platform or "?"
            new_p = new_platform or "?"
            return (
                f"{stn} पर प्लेटफॉर्म बदला गया",
                f"{train_label_hi} का प्लेटफॉर्म {stn} पर PF {old_p} से बदलकर PF {new_p} हो गया है।",
            )
        if alert_type == "CANCELLATION":
            return (
                "ट्रेन रद्द होने की सूचना",
                f"{train_label_hi} रद्द कर दी गई है। कृपया तुरंत Plan B विकल्प देखें।",
            )
        if alert_type == "MISSED_CONNECTION" or risk_level == "MISSED":
            return (
                f"{stn} पर कनेक्शन छूट गया",
                f"{train_label_hi} की देरी के कारण {stn} पर अगली ट्रेन छूटना तय है। तुरंत Plan B देखें।",
            )
        if alert_type == "TRAIN_RESCHEDULED":
            return (
                "ट्रेन समय में बदलाव",
                f"{train_label_hi} का समय {delay_txt} आगे बढ़ाया गया है।",
            )
        if alert_type == "DISRUPTION_DETECTED":
            return (
                "कोहरे/रूट में व्यवधान",
                f"{train_label_hi} मार्ग में कोहरे या भीड़ के कारण {delay_txt} देरी से चल रही है।",
            )
        # CONNECTION_RISK / FOG_DELAY
        return (
            f"कनेक्शन जोखिम चेतावनी ({risk_level or 'ALERT'})",
            f"{train_label_hi} में {delay_txt} देरी है। {stn} पर कनेक्शन बचने की संभावना {prob_txt} है।",
        )

    # English templates
    if alert_type == "PLATFORM_CHANGE":
        old_p = old_platform or "?"
        new_p = new_platform or "?"
        return (
            f"Platform Changed at {stn}",
            f"{train_label} moved from Platform {old_p} to Platform {new_p} at {stn}.",
        )
    if alert_type == "CANCELLATION":
        return (
            "Train Cancelled",
            f"{train_label} has been cancelled. Open Plan B options immediately.",
        )
    if alert_type == "MISSED_CONNECTION" or risk_level == "MISSED":
        return (
            f"Missed Connection at {stn}",
            f"{train_label} delay exceeds your transfer window at {stn}. Immediate Plan B recovery active.",
        )
    if alert_type == "TRAIN_RESCHEDULED":
        return (
            "Train Rescheduled",
            f"{train_label} has been rescheduled by {delay_txt}. Check your transfer buffer.",
        )
    if alert_type == "DISRUPTION_DETECTED":
        return (
            "Corridor Disruption Detected",
            f"{train_label} is experiencing {delay_txt} disruption on approach to {stn}.",
        )
    return (
        f"Connection Risk: {risk_level or 'CAUTION'}",
        f"{train_label} is delayed ({delay_txt}). Connection survival at {stn} is {prob_txt}.",
    )


def _severity_for_event(
    alert_type: AlertCategory,
    risk_level: RiskLevel | None,
) -> AlertSeverity:
    if alert_type in ("CANCELLATION", "MISSED_CONNECTION"):
        return "CRITICAL"
    if risk_level in ("CRITICAL", "MISSED"):
        return "CRITICAL"
    if risk_level in ("HIGH_RISK", "CAUTION") or alert_type in (
        "PLATFORM_CHANGE",
        "DISRUPTION_DETECTED",
        "TRAIN_RESCHEDULED",
    ):
        return "WARNING"
    return "INFO"


def _latest_dismissal_utc(
    existing_alerts: Sequence[AlertRecord],
    train_no: str | None,
) -> datetime | None:
    dismissed_times: list[datetime] = []
    for alert in existing_alerts:
        if train_no and alert.train_no and alert.train_no != train_no:
            continue
        if alert.state == "ACKED" and alert.acked_at:
            dismissed_times.append(parse_utc(alert.acked_at))
        elif alert.state == "ACTED" and alert.acted_at:
            dismissed_times.append(parse_utc(alert.acted_at))
    return max(dismissed_times) if dismissed_times else None


def evaluate_alert_trigger(inp: AlertEvaluationInput) -> AlertEvaluationDecision:
    """Evaluate whether an incoming event triggers an alert under anti-spam & hysteresis."""
    eval_dt = parse_utc(inp.evaluated_at)
    eval_iso = format_utc(eval_dt)

    # Determine effective alert type (promote MISSED risk level to MISSED_CONNECTION)
    effective_alert_type: AlertCategory = inp.alert_type
    if inp.raw_risk_level == "MISSED":
        effective_alert_type = "MISSED_CONNECTION"

    hyst_result: HysteresisResult | None = None
    effective_risk = inp.raw_risk_level
    next_hyst_state = inp.previous_risk_state

    if inp.raw_risk_level is not None and inp.survival_percentage is not None:
        hyst_result = apply_risk_hysteresis(
            previous=inp.previous_risk_state,
            raw_risk_level=inp.raw_risk_level,
            survival_percentage=inp.survival_percentage,
            evaluated_at=eval_iso,
        )
        effective_risk = hyst_result.effective_risk_level
        if effective_risk == "MISSED":
            effective_alert_type = "MISSED_CONNECTION"
        next_hyst_state = RiskHysteresisState(
            risk_level=effective_risk,
            survival_percentage=inp.survival_percentage,
            evaluated_at=eval_iso,
            recovery_candidate_since=hyst_result.recovery_candidate_since,
        )

    # 1. Check whether event meets trigger criteria
    should_trigger = False
    trigger_reason = "no_trigger_condition_met"

    if effective_alert_type in (
        "PLATFORM_CHANGE",
        "CANCELLATION",
        "MISSED_CONNECTION",
        "DISRUPTION_DETECTED",
        "TRAIN_RESCHEDULED",
    ):
        should_trigger = True
        trigger_reason = f"operational_event:{effective_alert_type}"
    elif effective_risk in ALERTABLE_RISK_LEVELS:
        prev = inp.previous_risk_state
        if prev is None:
            should_trigger = True
            trigger_reason = f"initial_risk_level:{effective_risk}"
        elif RISK_ORDER[effective_risk] > RISK_ORDER[prev.risk_level]:
            should_trigger = True
            trigger_reason = f"risk_escalated:{prev.risk_level}->{effective_risk}"
        elif (
            prev.risk_level != effective_risk
            and effective_risk in ALERTABLE_RISK_LEVELS
        ):
            should_trigger = True
            trigger_reason = f"risk_transition:{prev.risk_level}->{effective_risk}"
        elif inp.survival_percentage is not None:
            drop_points = prev.survival_percentage - inp.survival_percentage
            elapsed_since_prev = (eval_dt - parse_utc(prev.evaluated_at)).total_seconds()
            if (
                drop_points > RAPID_DROP_THRESHOLD_POINTS
                and 0.0 <= elapsed_since_prev <= RAPID_DROP_WINDOW_SECONDS
            ):
                should_trigger = True
                trigger_reason = (
                    f"rapid_probability_drop:-{drop_points:.1f}pts_in_{elapsed_since_prev:.0f}s"
                )

    if not should_trigger:
        return AlertEvaluationDecision(
            should_trigger=False,
            reason=trigger_reason,
            suppressed_by_cooldown=False,
            cooldown_bypassed=False,
            effective_risk_level=effective_risk,
            hysteresis_held=bool(hyst_result and hyst_result.hysteresis_held),
            next_hysteresis_state=next_hyst_state,
            new_alert=None,
            superseded_alerts=[],
        )

    # 2. Check 10-minute post-dismissal cooldown (bypassed for critical operational types)
    bypassed = effective_alert_type in COOLDOWN_BYPASS_TYPES
    last_dismissed = _latest_dismissal_utc(inp.existing_alerts, inp.train_no)
    if last_dismissed is not None:
        since_dismissal = (eval_dt - last_dismissed).total_seconds()
        if 0.0 <= since_dismissal < COOLDOWN_SECONDS and not bypassed:
            return AlertEvaluationDecision(
                should_trigger=False,
                reason=f"suppressed_by_10m_cooldown:{since_dismissal:.0f}s<{COOLDOWN_SECONDS:.0f}s",
                suppressed_by_cooldown=True,
                cooldown_bypassed=False,
                effective_risk_level=effective_risk,
                hysteresis_held=bool(hyst_result and hyst_result.hysteresis_held),
                next_hysteresis_state=next_hyst_state,
                new_alert=None,
                superseded_alerts=[],
            )

    # 3. Supersede older OPEN / SEEN alerts on same journey/train -> EXPIRED
    superseded: list[AlertRecord] = []
    for existing in inp.existing_alerts:
        if existing.journey_id != inp.journey_id:
            continue
        if inp.train_no and existing.train_no and existing.train_no != inp.train_no:
            continue
        if existing.state in ("OPEN", "SEEN"):
            superseded.append(
                transition_alert_state(
                    existing,
                    "EXPIRED",
                    at_utc=eval_iso,
                    superseded_by=inp.new_alert_id,
                )
            )

    title, message = format_fallback_alert_wording(
        alert_type=effective_alert_type,
        risk_level=effective_risk,
        survival_percentage=inp.survival_percentage,
        language=inp.language,
        train_no=inp.train_no,
        station_code=inp.station_code,
        old_platform=inp.old_platform,
        new_platform=inp.new_platform,
        delay_minutes=inp.delay_minutes,
    )

    new_alert = AlertRecord(
        alert_id=inp.new_alert_id,
        journey_id=inp.journey_id,
        alert_type=effective_alert_type,
        severity=_severity_for_event(effective_alert_type, effective_risk),
        state="OPEN",
        title=title,
        message=message,
        triggered_at=eval_iso,
        train_no=inp.train_no,
        leg_index=inp.leg_index,
        risk_level=effective_risk,
        survival_percentage=inp.survival_percentage,
        escalation_level=0,
    )

    return AlertEvaluationDecision(
        should_trigger=True,
        reason=trigger_reason,
        suppressed_by_cooldown=False,
        cooldown_bypassed=bypassed and last_dismissed is not None,
        effective_risk_level=effective_risk,
        hysteresis_held=bool(hyst_result and hyst_result.hysteresis_held),
        next_hysteresis_state=next_hyst_state,
        new_alert=new_alert,
        superseded_alerts=superseded,
    )


if __name__ == "__main__":
    # 1. State transition checks (OPEN -> SEEN -> ACKED, and invalid terminal transition)
    a1 = AlertRecord(
        alert_id="alt-1",
        journey_id="jrn-1",
        alert_type="CONNECTION_RISK",
        severity="WARNING",
        state="OPEN",
        title="Risk",
        message="Risk",
        triggered_at="2026-12-18T07:00:00Z",
        train_no="12723",
        risk_level="CAUTION",
        survival_percentage=72.0,
    )
    a1_seen = transition_alert_state(a1, "SEEN", at_utc="2026-12-18T07:00:20Z")
    assert a1_seen.state == "SEEN"
    a1_acked = transition_alert_state(
        a1_seen, "ACKED", at_utc="2026-12-18T07:01:00Z", actor_id="usr-1"
    )
    assert a1_acked.state == "ACKED"

    try:
        transition_alert_state(a1_acked, "ESCALATED", at_utc="2026-12-18T07:02:00Z")
        raise AssertionError("Expected InvalidStateTransitionError")
    except InvalidStateTransitionError:
        pass

    # 2. 10-minute cooldown suppression vs bypass for PLATFORM_CHANGE
    suppressed = evaluate_alert_trigger(
        AlertEvaluationInput(
            journey_id="jrn-1",
            new_alert_id="alt-2",
            evaluated_at="2026-12-18T07:05:00Z",
            alert_type="CONNECTION_RISK",
            raw_risk_level="HIGH_RISK",
            survival_percentage=52.0,
            train_no="12723",
            station_code="SC",
            previous_risk_state=RiskHysteresisState("CAUTION", 72.0, "2026-12-18T07:00:00Z"),
            existing_alerts=[a1_acked],
        )
    )
    assert not suppressed.should_trigger and suppressed.suppressed_by_cooldown

    bypassed = evaluate_alert_trigger(
        AlertEvaluationInput(
            journey_id="jrn-1",
            new_alert_id="alt-3",
            evaluated_at="2026-12-18T07:05:30Z",
            alert_type="PLATFORM_CHANGE",
            train_no="12723",
            station_code="SC",
            old_platform="1",
            new_platform="7",
            language="hi",
            existing_alerts=[a1_acked],
        )
    )
    assert bypassed.should_trigger and bypassed.cooldown_bypassed
    assert bypassed.new_alert is not None and "PF 7" in bypassed.new_alert.message

    # 3. Superseding older OPEN/SEEN alert + >20-pt drop within 5 min
    open_alert = bypassed.new_alert
    supersede_dec = evaluate_alert_trigger(
        AlertEvaluationInput(
            journey_id="jrn-1",
            new_alert_id="alt-4",
            evaluated_at="2026-12-18T07:14:00Z",
            alert_type="CONNECTION_RISK",
            raw_risk_level="HIGH_RISK",
            survival_percentage=34.0,
            train_no="12723",
            station_code="SC",
            delay_minutes=28.0,
            previous_risk_state=RiskHysteresisState("HIGH_RISK", 58.0, "2026-12-18T07:11:00Z"),
            existing_alerts=[open_alert],
        )
    )
    assert supersede_dec.should_trigger
    assert "rapid_probability_drop" in supersede_dec.reason
    assert len(supersede_dec.superseded_alerts) == 1
    assert supersede_dec.superseded_alerts[0].state == "EXPIRED"
    assert supersede_dec.superseded_alerts[0].superseded_by == "alt-4"

    # 4. Hysteresis: 62% (< 65% = 60+5) holds HIGH_RISK; 67% < 30s holds; 67% >= 30s upgrades
    h_prev = RiskHysteresisState("HIGH_RISK", 52.0, "2026-12-18T07:15:00Z")
    h1 = apply_risk_hysteresis(
        previous=h_prev,
        raw_risk_level="CAUTION",
        survival_percentage=62.0,
        evaluated_at="2026-12-18T07:16:00Z",
    )
    assert h1.hysteresis_held and h1.effective_risk_level == "HIGH_RISK"

    h2 = apply_risk_hysteresis(
        previous=h_prev,
        raw_risk_level="CAUTION",
        survival_percentage=67.0,
        evaluated_at="2026-12-18T07:16:10Z",
    )
    assert h2.hysteresis_held and h2.recovery_candidate_since == "2026-12-18T07:16:10Z"

    h3 = apply_risk_hysteresis(
        previous=RiskHysteresisState(
            "HIGH_RISK", 67.0, "2026-12-18T07:16:10Z", h2.recovery_candidate_since
        ),
        raw_risk_level="CAUTION",
        survival_percentage=67.0,
        evaluated_at="2026-12-18T07:16:45Z",
    )
    assert not h3.hysteresis_held and h3.effective_risk_level == "CAUTION"

    print("ALERT_DOMAIN_SMOKE_TEST_OK")
