"""Pure-Python domain math for the connection-risk slice.

Zero AWS / boto3 imports. All timestamps are ISO 8601 UTC.
Implements:
- Haversine great-circle distance (km)
- Exponential Moving Average (EMA) speed estimation
- Telemetry freshness tier classification (FRESH / SLIGHTLY_STALE / ESTIMATED / BLACKOUT)
- 5,000-run Monte Carlo connection survival simulation P(A1 + Tmin <= D2)
- Locked risk level classification (ON_TRACK / CAUTION / HIGH_RISK / CRITICAL / MISSED)
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal, Sequence, TypeAlias

EARTH_RADIUS_KM = 6371.0
MONTE_CARLO_DEFAULT_RUNS = 5000

FreshnessTier: TypeAlias = Literal[
    "FRESH",
    "SLIGHTLY_STALE",
    "ESTIMATED",
    "BLACKOUT",
]

RiskLevel: TypeAlias = Literal[
    "ON_TRACK",
    "CAUTION",
    "HIGH_RISK",
    "CRITICAL",
    "MISSED",
]

RiskColor: TypeAlias = Literal["GREEN", "AMBER", "RED"]
RiskRecommendation: TypeAlias = Literal[
    "PROCEED",
    "MONITOR",
    "PREPARE_PLAN_B",
    "SWITCH_NOW",
]
FogSeverity: TypeAlias = Literal["NONE", "LIGHT", "MODERATE", "DENSE"]
CongestionLevel: TypeAlias = Literal["CLEAR", "MODERATE", "HEAVY", "BLOCKED"]

FRESHNESS_FRESH_MAX_SECONDS = 120.0
FRESHNESS_SLIGHTLY_STALE_MAX_SECONDS = 300.0
FRESHNESS_ESTIMATED_MAX_SECONDS = 900.0


@dataclass(frozen=True, slots=True)
class FreshnessAssessment:
    """Telemetry freshness classification and live-display eligibility."""

    tier: FreshnessTier
    age_seconds: float
    show_as_live: bool
    uncertainty_multiplier: float


@dataclass(frozen=True, slots=True)
class RiskPolicy:
    """Locked operational policy associated with a RiskLevel."""

    risk_level: RiskLevel
    color: RiskColor
    recommendation: RiskRecommendation
    auto_open_plan_b: bool
    trigger_tier1_ws: bool
    trigger_step_functions: bool
    shortened_escalation_wait: bool
    immediate_recovery: bool
    notify_circle: bool


@dataclass(frozen=True, slots=True)
class RiskFactorSummary:
    """Explainable factor contributing to connection risk."""

    code: str
    description: str
    impact_minutes: float
    weight: float


@dataclass(frozen=True, slots=True)
class ConnectionRiskInput:
    """Inputs for evaluating connection survival P(A1 + Tmin <= D2)."""

    scheduled_arrival_a1: str | datetime
    scheduled_departure_d2: str | datetime
    required_transfer_minutes: float
    inbound_delay_minutes: float = 0.0
    outbound_delay_minutes: float = 0.0
    remaining_distance_km: float | None = None
    speed_samples_kmph: Sequence[float] = ()
    ema_speed_kmph: float | None = None
    observed_at: str | datetime | None = None
    evaluated_at: str | datetime | None = None
    fog_severity: FogSeverity = "NONE"
    congestion_level: CongestionLevel = "CLEAR"
    mobility_assistance: bool = False
    platform_change_penalty_minutes: float = 0.0
    outbound_hold_uncertainty_minutes: float = 2.0
    num_runs: int = MONTE_CARLO_DEFAULT_RUNS
    seed: int | None = None


@dataclass(frozen=True, slots=True)
class ConnectionRiskResult:
    """Complete connection risk assessment and Monte Carlo simulation summary."""

    evaluated_at: str
    risk_level: RiskLevel
    survival_probability: float
    survival_percentage: float
    miss_probability: float
    freshness_tier: FreshnessTier
    show_as_live: bool
    telemetry_age_seconds: float
    ema_speed_kmph: float | None
    scheduled_buffer_minutes: float
    projected_buffer_minutes: float
    raw_arrival_gap_minutes: float
    required_transfer_minutes: float
    projected_arrival_a1: str
    projected_departure_d2: str
    p10_buffer_minutes: float
    p50_buffer_minutes: float
    p90_buffer_minutes: float
    simulation_runs: int
    policy: RiskPolicy
    factors: list[RiskFactorSummary] = field(default_factory=list)


def parse_utc_datetime(value: str | datetime) -> datetime:
    """Parse an ISO 8601 UTC string or datetime into a timezone-aware UTC datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_utc_iso(dt: datetime) -> str:
    """Format a datetime as canonical ISO 8601 UTC with trailing 'Z'."""
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS-84 coordinates."""
    for name, lat in (("lat1", lat1), ("lat2", lat2)):
        if not -90.0 <= lat <= 90.0:
            raise ValueError(f"{name} must be between -90 and 90 degrees, got {lat}")
    for name, lng in (("lng1", lng1), ("lng2", lng2)):
        if not -180.0 <= lng <= 180.0:
            raise ValueError(f"{name} must be between -180 and 180 degrees, got {lng}")

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    sin_half_phi = math.sin(d_phi / 2.0)
    sin_half_lambda = math.sin(d_lambda / 2.0)
    a = (
        sin_half_phi * sin_half_phi
        + math.cos(phi1) * math.cos(phi2) * sin_half_lambda * sin_half_lambda
    )
    a_clamped = min(1.0, max(0.0, a))
    c = 2.0 * math.atan2(math.sqrt(a_clamped), math.sqrt(1.0 - a_clamped))
    return EARTH_RADIUS_KM * c


def update_ema_speed(
    previous_ema_kmph: float | None,
    observed_speed_kmph: float,
    alpha: float = 0.35,
) -> float:
    """Update Exponential Moving Average (EMA) speed with a single observation."""
    if not 0.0 < alpha <= 1.0:
        raise ValueError(f"alpha must be in (0, 1], got {alpha}")

    sanitized_speed = max(0.0, float(observed_speed_kmph))
    if previous_ema_kmph is None:
        return sanitized_speed

    sanitized_prev = max(0.0, float(previous_ema_kmph))
    return alpha * sanitized_speed + (1.0 - alpha) * sanitized_prev


def compute_ema_speed(
    speeds_kmph: Sequence[float],
    alpha: float = 0.35,
    fallback_speed_kmph: float = 45.0,
) -> float:
    """Compute EMA speed across an ordered sequence of speed samples (oldest -> newest)."""
    if not 0.0 < alpha <= 1.0:
        raise ValueError(f"alpha must be in (0, 1], got {alpha}")

    if not speeds_kmph:
        return max(0.0, float(fallback_speed_kmph))

    ema: float | None = None
    for speed in speeds_kmph:
        ema = update_ema_speed(ema, speed, alpha=alpha)
    return ema if ema is not None else max(0.0, float(fallback_speed_kmph))


def estimate_remaining_travel_minutes(
    remaining_distance_km: float,
    effective_speed_kmph: float,
    min_effective_speed_kmph: float = 5.0,
) -> float:
    """Estimate remaining travel time in minutes given distance and smoothed speed."""
    if remaining_distance_km <= 0.0:
        return 0.0
    speed = max(float(effective_speed_kmph), float(min_effective_speed_kmph))
    return (float(remaining_distance_km) / speed) * 60.0


def classify_freshness_age(age_seconds: float) -> FreshnessAssessment:
    """Classify telemetry freshness from age in seconds.

    Tiers:
    - FRESH: <= 2m (<= 120s)
    - SLIGHTLY_STALE: 2-5m (> 120s and <= 300s)
    - ESTIMATED: 5-15m (> 300s and <= 900s)
    - BLACKOUT: > 15m (> 900s, never shown as live)
    """
    clamped_age = max(0.0, float(age_seconds))
    if clamped_age <= FRESHNESS_FRESH_MAX_SECONDS:
        return FreshnessAssessment(
            tier="FRESH",
            age_seconds=clamped_age,
            show_as_live=True,
            uncertainty_multiplier=1.0,
        )
    if clamped_age <= FRESHNESS_SLIGHTLY_STALE_MAX_SECONDS:
        return FreshnessAssessment(
            tier="SLIGHTLY_STALE",
            age_seconds=clamped_age,
            show_as_live=True,
            uncertainty_multiplier=1.25,
        )
    if clamped_age <= FRESHNESS_ESTIMATED_MAX_SECONDS:
        return FreshnessAssessment(
            tier="ESTIMATED",
            age_seconds=clamped_age,
            show_as_live=True,
            uncertainty_multiplier=1.6,
        )
    return FreshnessAssessment(
        tier="BLACKOUT",
        age_seconds=clamped_age,
        show_as_live=False,
        uncertainty_multiplier=2.25,
    )


def classify_freshness(
    observed_at: str | datetime | None,
    now: str | datetime | None = None,
) -> FreshnessAssessment:
    """Classify telemetry freshness using observed_at and reference UTC timestamp."""
    if observed_at is None:
        return FreshnessAssessment(
            tier="BLACKOUT",
            age_seconds=float("inf"),
            show_as_live=False,
            uncertainty_multiplier=2.25,
        )

    obs_dt = parse_utc_datetime(observed_at)
    ref_dt = parse_utc_datetime(now) if now is not None else datetime.now(timezone.utc)
    age_seconds = max(0.0, (ref_dt - obs_dt).total_seconds())
    return classify_freshness_age(age_seconds)


def classify_risk_level(
    survival_probability: float,
    is_missed: bool = False,
) -> RiskLevel:
    """Map connection survival probability (and A1 > D2 flag) to locked RiskLevel."""
    if is_missed:
        return "MISSED"

    p = min(1.0, max(0.0, float(survival_probability)))
    if p >= 0.85:
        return "ON_TRACK"
    if p >= 0.60:
        return "CAUTION"
    if p >= 0.30:
        return "HIGH_RISK"
    return "CRITICAL"


def get_risk_policy(risk_level: RiskLevel) -> RiskPolicy:
    """Return locked UI and escalation policy for a given RiskLevel."""
    policies: dict[RiskLevel, RiskPolicy] = {
        "ON_TRACK": RiskPolicy(
            risk_level="ON_TRACK",
            color="GREEN",
            recommendation="PROCEED",
            auto_open_plan_b=False,
            trigger_tier1_ws=False,
            trigger_step_functions=False,
            shortened_escalation_wait=False,
            immediate_recovery=False,
            notify_circle=False,
        ),
        "CAUTION": RiskPolicy(
            risk_level="CAUTION",
            color="AMBER",
            recommendation="MONITOR",
            auto_open_plan_b=False,
            trigger_tier1_ws=True,
            trigger_step_functions=False,
            shortened_escalation_wait=False,
            immediate_recovery=False,
            notify_circle=False,
        ),
        "HIGH_RISK": RiskPolicy(
            risk_level="HIGH_RISK",
            color="RED",
            recommendation="PREPARE_PLAN_B",
            auto_open_plan_b=True,
            trigger_tier1_ws=True,
            trigger_step_functions=True,
            shortened_escalation_wait=False,
            immediate_recovery=False,
            notify_circle=False,
        ),
        "CRITICAL": RiskPolicy(
            risk_level="CRITICAL",
            color="RED",
            recommendation="SWITCH_NOW",
            auto_open_plan_b=True,
            trigger_tier1_ws=True,
            trigger_step_functions=True,
            shortened_escalation_wait=True,
            immediate_recovery=False,
            notify_circle=False,
        ),
        "MISSED": RiskPolicy(
            risk_level="MISSED",
            color="RED",
            recommendation="SWITCH_NOW",
            auto_open_plan_b=True,
            trigger_tier1_ws=True,
            trigger_step_functions=True,
            shortened_escalation_wait=True,
            immediate_recovery=True,
            notify_circle=True,
        ),
    }
    return policies[risk_level]


def _percentile(sorted_values: Sequence[float], pct: float) -> float:
    """Compute linear-interpolated percentile from a pre-sorted sequence."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return sorted_values[lo]
    weight = rank - lo
    return sorted_values[lo] * (1.0 - weight) + sorted_values[hi] * weight


def _fog_delay_parameters(fog_severity: FogSeverity) -> tuple[float, float]:
    """Return (expected_extra_delay_ratio, delay_sigma_minutes) for fog severity."""
    return {
        "NONE": (0.0, 2.5),
        "LIGHT": (0.06, 4.5),
        "MODERATE": (0.16, 8.0),
        "DENSE": (0.32, 14.0),
    }[fog_severity]


def _congestion_delay_parameters(
    congestion_level: CongestionLevel,
) -> tuple[float, float]:
    """Return (mean_extra_delay_minutes, delay_sigma_minutes) for section congestion."""
    return {
        "CLEAR": (0.0, 1.5),
        "MODERATE": (4.0, 4.0),
        "HEAVY": (10.0, 7.5),
        "BLOCKED": (22.0, 12.0),
    }[congestion_level]


def evaluate_connection_risk(inp: ConnectionRiskInput) -> ConnectionRiskResult:
    """Run 5,000-trial Monte Carlo connection survival simulation P(A1 + Tmin <= D2)."""
    if inp.num_runs <= 0:
        raise ValueError(f"num_runs must be positive, got {inp.num_runs}")
    if inp.required_transfer_minutes < 0.0:
        raise ValueError(
            f"required_transfer_minutes must be non-negative, got {inp.required_transfer_minutes}"
        )

    eval_dt = (
        parse_utc_datetime(inp.evaluated_at)
        if inp.evaluated_at is not None
        else datetime.now(timezone.utc)
    )
    sched_a1 = parse_utc_datetime(inp.scheduled_arrival_a1)
    sched_d2 = parse_utc_datetime(inp.scheduled_departure_d2)

    freshness = classify_freshness(inp.observed_at, eval_dt)

    # Resolve EMA speed if samples or direct EMA are supplied
    ema_speed: float | None = inp.ema_speed_kmph
    if ema_speed is None and inp.speed_samples_kmph:
        ema_speed = compute_ema_speed(inp.speed_samples_kmph)

    # Determine deterministic projected arrival A1 and departure D2
    delay_based_a1 = sched_a1 + timedelta(minutes=inp.inbound_delay_minutes)
    if (
        inp.remaining_distance_km is not None
        and inp.remaining_distance_km >= 0.0
        and ema_speed is not None
    ):
        anchor_dt = (
            parse_utc_datetime(inp.observed_at)
            if inp.observed_at is not None
            else eval_dt
        )
        eta_minutes = estimate_remaining_travel_minutes(
            remaining_distance_km=inp.remaining_distance_km,
            effective_speed_kmph=ema_speed,
        )
        kinematic_a1 = anchor_dt + timedelta(minutes=eta_minutes)
        projected_a1 = max(delay_based_a1, kinematic_a1)
    else:
        projected_a1 = delay_based_a1

    projected_d2 = sched_d2 + timedelta(minutes=inp.outbound_delay_minutes)

    effective_tmin = (
        inp.required_transfer_minutes
        + (4.0 if inp.mobility_assistance else 0.0)
        + max(0.0, inp.platform_change_penalty_minutes)
    )

    scheduled_buffer_minutes = (sched_d2 - sched_a1).total_seconds() / 60.0
    raw_arrival_gap_minutes = (projected_d2 - projected_a1).total_seconds() / 60.0
    projected_buffer_minutes = raw_arrival_gap_minutes - effective_tmin

    # Hard missed check: A1 > D2 (inbound arrival already past outbound departure)
    is_missed = projected_a1 > projected_d2

    # Remaining travel horizon scales weather/congestion cascade uncertainty
    remaining_horizon_minutes = max(
        0.0, (projected_a1 - eval_dt).total_seconds() / 60.0
    )
    horizon_scale = min(1.5, max(0.15, remaining_horizon_minutes / 60.0))

    fog_ratio, fog_sigma = _fog_delay_parameters(inp.fog_severity)
    cong_mean, cong_sigma = _congestion_delay_parameters(inp.congestion_level)

    expected_extra_fog_minutes = remaining_horizon_minutes * fog_ratio
    expected_extra_cong_minutes = cong_mean * min(1.0, max(0.25, horizon_scale))

    a1_sigma = (
        math.sqrt((fog_sigma * horizon_scale) ** 2 + (cong_sigma * horizon_scale) ** 2)
        * freshness.uncertainty_multiplier
    )
    tmin_sigma = max(1.0, 0.20 * effective_tmin)
    d2_sigma = max(0.0, inp.outbound_hold_uncertainty_minutes)

    rng = random.Random(inp.seed)
    survived_count = 0
    simulated_buffers: list[float] = []

    if is_missed:
        # Still compute simulated buffer distribution around current deficit for telemetry
        for _ in range(inp.num_runs):
            delta_a1 = max(
                -2.0,
                expected_extra_fog_minutes
                + expected_extra_cong_minutes
                + rng.gauss(0.0, max(0.5, a1_sigma)),
            )
            tmin_sample = max(
                1.0 if effective_tmin > 0 else 0.0,
                effective_tmin + rng.gauss(0.0, tmin_sigma),
            )
            d2_jitter = max(0.0, rng.gauss(0.0, d2_sigma)) if d2_sigma > 0 else 0.0
            buffer_i = (raw_arrival_gap_minutes + d2_jitter) - delta_a1 - tmin_sample
            simulated_buffers.append(buffer_i)
        survival_probability = 0.0
    else:
        for _ in range(inp.num_runs):
            # Right-skewed arrival delay cascade (small recovery possible, heavier tail delay)
            normal_shock = rng.gauss(0.0, max(0.5, a1_sigma))
            tail_shock = (
                rng.expovariate(1.0 / max(1.0, 0.5 * (expected_extra_fog_minutes + expected_extra_cong_minutes)))
                if (expected_extra_fog_minutes + expected_extra_cong_minutes) > 0.5
                else 0.0
            )
            delta_a1 = max(
                -3.0,
                0.5 * (expected_extra_fog_minutes + expected_extra_cong_minutes)
                + normal_shock
                + 0.5 * tail_shock,
            )

            tmin_sample = max(
                1.0 if effective_tmin > 0 else 0.0,
                effective_tmin + rng.gauss(0.0, tmin_sigma),
            )
            # Outbound train may hold slightly when delayed, never departs early
            d2_jitter = max(0.0, rng.gauss(0.0, d2_sigma)) if d2_sigma > 0 else 0.0

            buffer_i = (raw_arrival_gap_minutes + d2_jitter) - delta_a1 - tmin_sample
            simulated_buffers.append(buffer_i)
            if buffer_i >= 0.0:
                survived_count += 1

        survival_probability = survived_count / float(inp.num_runs)

    simulated_buffers.sort()
    p10 = _percentile(simulated_buffers, 10.0)
    p50 = _percentile(simulated_buffers, 50.0)
    p90 = _percentile(simulated_buffers, 90.0)

    risk_level = classify_risk_level(survival_probability, is_missed=is_missed)
    policy = get_risk_policy(risk_level)

    factors: list[RiskFactorSummary] = []
    if inp.inbound_delay_minutes > 0:
        factors.append(
            RiskFactorSummary(
                code="INBOUND_DELAY",
                description=f"Inbound train delayed by {inp.inbound_delay_minutes:.1f} min",
                impact_minutes=round(inp.inbound_delay_minutes, 2),
                weight=0.45,
            )
        )
    if inp.fog_severity != "NONE":
        factors.append(
            RiskFactorSummary(
                code="FOG_RISK",
                description=f"{inp.fog_severity.title()} fog along corridor",
                impact_minutes=round(expected_extra_fog_minutes, 2),
                weight=0.25,
            )
        )
    if inp.congestion_level != "CLEAR":
        factors.append(
            RiskFactorSummary(
                code="SECTION_CONGESTION",
                description=f"Section congestion is {inp.congestion_level.lower()}",
                impact_minutes=round(expected_extra_cong_minutes, 2),
                weight=0.15,
            )
        )
    if effective_tmin > 0:
        factors.append(
            RiskFactorSummary(
                code="TRANSFER_TIME",
                description=f"Required station transfer time {effective_tmin:.1f} min",
                impact_minutes=round(effective_tmin, 2),
                weight=0.15,
            )
        )

    return ConnectionRiskResult(
        evaluated_at=format_utc_iso(eval_dt),
        risk_level=risk_level,
        survival_probability=round(survival_probability, 4),
        survival_percentage=round(survival_probability * 100.0, 2),
        miss_probability=round(1.0 - survival_probability, 4),
        freshness_tier=freshness.tier,
        show_as_live=freshness.show_as_live,
        telemetry_age_seconds=round(freshness.age_seconds, 2),
        ema_speed_kmph=round(ema_speed, 2) if ema_speed is not None else None,
        scheduled_buffer_minutes=round(scheduled_buffer_minutes, 2),
        projected_buffer_minutes=round(projected_buffer_minutes, 2),
        raw_arrival_gap_minutes=round(raw_arrival_gap_minutes, 2),
        required_transfer_minutes=round(effective_tmin, 2),
        projected_arrival_a1=format_utc_iso(projected_a1),
        projected_departure_d2=format_utc_iso(projected_d2),
        p10_buffer_minutes=round(p10, 2),
        p50_buffer_minutes=round(p50, 2),
        p90_buffer_minutes=round(p90, 2),
        simulation_runs=inp.num_runs,
        policy=policy,
        factors=factors,
    )


if __name__ == "__main__":
    # Smoke test: Haversine, EMA speed, freshness tiers, and 5,000-run Monte Carlo
    dist_bza_sc = haversine_km(16.5186, 80.6199, 17.4344, 78.5013)
    assert 240.0 < dist_bza_sc < 260.0, f"Unexpected BZA-SC distance: {dist_bza_sc}"

    smoothed_speed = compute_ema_speed([68.0, 62.0, 54.0, 46.0], alpha=0.35)
    assert 45.0 < smoothed_speed < 68.0

    assert classify_freshness_age(45).tier == "FRESH"
    assert classify_freshness_age(180).tier == "SLIGHTLY_STALE"
    assert classify_freshness_age(600).tier == "ESTIMATED"
    blackout = classify_freshness_age(1200)
    assert blackout.tier == "BLACKOUT" and not blackout.show_as_live

    # Scenario 1: Healthy connection (ON_TRACK)
    on_track = evaluate_connection_risk(
        ConnectionRiskInput(
            scheduled_arrival_a1="2026-12-18T08:00:00Z",
            scheduled_departure_d2="2026-12-18T09:00:00Z",
            required_transfer_minutes=10.0,
            inbound_delay_minutes=5.0,
            observed_at="2026-12-18T07:10:00Z",
            evaluated_at="2026-12-18T07:11:00Z",
            fog_severity="NONE",
            seed=42,
        )
    )
    assert on_track.risk_level == "ON_TRACK", on_track
    assert on_track.simulation_runs == 5000

    # Scenario 2: Dense fog + delay squeezing buffer (HIGH_RISK or CRITICAL)
    at_risk = evaluate_connection_risk(
        ConnectionRiskInput(
            scheduled_arrival_a1="2026-12-18T08:00:00Z",
            scheduled_departure_d2="2026-12-18T08:40:00Z",
            required_transfer_minutes=10.0,
            inbound_delay_minutes=26.0,
            remaining_distance_km=42.0,
            speed_samples_kmph=[62.0, 55.0, 48.0, 42.0],
            observed_at="2026-12-18T07:24:00Z",
            evaluated_at="2026-12-18T07:27:00Z",
            fog_severity="DENSE",
            congestion_level="MODERATE",
            seed=42,
        )
    )
    assert at_risk.risk_level in ("HIGH_RISK", "CRITICAL"), at_risk
    assert at_risk.policy.auto_open_plan_b is True
    assert at_risk.freshness_tier == "SLIGHTLY_STALE"

    # Scenario 3: Physical miss A1 > D2 (MISSED)
    missed = evaluate_connection_risk(
        ConnectionRiskInput(
            scheduled_arrival_a1="2026-12-18T08:00:00Z",
            scheduled_departure_d2="2026-12-18T08:30:00Z",
            required_transfer_minutes=10.0,
            inbound_delay_minutes=35.0,
            observed_at="2026-12-18T07:50:00Z",
            evaluated_at="2026-12-18T08:10:00Z",
            fog_severity="DENSE",
            seed=42,
        )
    )
    assert missed.risk_level == "MISSED", missed
    assert missed.policy.immediate_recovery is True
    assert missed.policy.notify_circle is True
    assert missed.show_as_live is False

    print(
        f"SMOKE_TEST_OK | BZA-SC={dist_bza_sc:.2f}km | EMA={smoothed_speed:.2f}kmph | "
        f"on_track={on_track.survival_percentage}% ({on_track.risk_level}) | "
        f"at_risk={at_risk.survival_percentage}% ({at_risk.risk_level}) | "
        f"missed={missed.survival_percentage}% ({missed.risk_level})"
    )
