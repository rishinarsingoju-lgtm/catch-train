"""Pure-Python domain logic for the recovery-planner slice.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Implements:
- Locked Plan B lifecycle: SUGGESTED -> CONSIDERING -> BOOKED
  (tracks both original and backup trains until explicit confirmation)
- Candidate filtering & ranking (filters departed/cancelled options, computes
  transfer buffer, ranks by earliest arrival & lowest risk, with deterministic
  fallback candidates for SC, BZA, HYB, VSKP)
- External IRCTC redirect URL builder (never sells tickets or processes payments)
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Literal, Sequence, TypeAlias
from urllib.parse import urlencode

PlanBStatus: TypeAlias = Literal["SUGGESTED", "CONSIDERING", "BOOKED"]
PlanBStrategy: TypeAlias = Literal[
    "ALTERNATE_TRAIN",
    "REROUTE_HUB",
    "MULTI_MODAL",
    "WAIT_NEXT",
]
PlanBMode: TypeAlias = Literal["RAIL", "BUS", "CAB", "WALK"]
SeatAvailability: TypeAlias = Literal["AVAILABLE", "LIMITED", "WAITLIST", "UNKNOWN"]

IRCTC_BASE_URL = "https://www.irctc.co.in/nget/train-search"

ALLOWED_PLAN_B_TRANSITIONS: dict[PlanBStatus, frozenset[PlanBStatus]] = {
    "SUGGESTED": frozenset({"CONSIDERING", "BOOKED"}),
    "CONSIDERING": frozenset({"BOOKED", "CONSIDERING"}),
    "BOOKED": frozenset(),
}


class InvalidPlanBTransitionError(ValueError):
    """Raised when an invalid Plan B lifecycle transition is attempted."""


@dataclass(frozen=True, slots=True)
class PlanBCandidateInput:
    """Raw candidate leg/option from a live feed or fallback timetable."""

    plan_id: str
    strategy: PlanBStrategy
    mode: PlanBMode
    from_station_code: str
    to_station_code: str
    departure_time: str
    arrival_time: str
    train_no: str | None = None
    train_name: str | None = None
    service_date: str | None = None
    operator: str = "Indian Railways"
    platform: str | None = None
    estimated_delay_minutes: float = 0.0
    risk_score: float = 0.15  # 0 (safe) to 1 (high risk)
    seat_availability: SeatAvailability = "AVAILABLE"
    estimated_cost_inr: float | None = None
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class PlanBRequest:
    """Context for filtering, scoring, and ranking Plan B alternatives."""

    journey_id: str
    from_station_code: str
    to_station_code: str
    original_train_no: str | None
    original_scheduled_arrival: str
    projected_arrival_a1: str
    evaluated_at: str
    required_transfer_minutes: float = 10.0
    max_results: int = 5
    prefer_same_station: bool = True
    live_candidates: Sequence[PlanBCandidateInput] = ()


@dataclass(frozen=True, slots=True)
class PlanBOption:
    """Ranked Plan B alternative tracking both original and backup trains."""

    plan_id: str
    journey_id: str
    rank: int
    strategy: PlanBStrategy
    status: PlanBStatus
    summary: str
    mode: PlanBMode
    from_station_code: str
    to_station_code: str
    departure_time: str
    arrival_time: str
    original_train_no: str | None
    backup_train_no: str | None
    service_date: str
    platform: str | None
    transfer_buffer_minutes: float
    total_duration_minutes: float
    arrival_delta_minutes: float
    confidence_score: float
    risk_score: float
    seat_availability: SeatAvailability
    estimated_cost_inr: float | None
    irctc_redirect_url: str
    tracks_both_trains: bool
    selected_at: str | None = None
    booked_at: str | None = None
    booking_ref: str | None = None
    pnr: str | None = None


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
    """Format a datetime as canonical ISO 8601 UTC with trailing 'Z'."""
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def build_irctc_redirect_url(
    *,
    from_station_code: str,
    to_station_code: str,
    service_date: str,
    train_no: str | None = None,
    travel_class: str = "3A",
    quota: str = "GN",
) -> str:
    """Build an external IRCTC search/booking redirect URL (no ticket sales or payments)."""
    params: dict[str, str] = {
        "from": from_station_code.upper(),
        "to": to_station_code.upper(),
        "date": service_date,
        "class": travel_class,
        "quota": quota,
    }
    if train_no:
        params["trainNo"] = train_no
    return f"{IRCTC_BASE_URL}?{urlencode(params)}"


def can_transition_plan_b(current: PlanBStatus, target: PlanBStatus) -> bool:
    """Check whether `current -> target` is allowed in SUGGESTED -> CONSIDERING -> BOOKED."""
    return target in ALLOWED_PLAN_B_TRANSITIONS[current]


def transition_plan_b_status(
    option: PlanBOption,
    target_status: PlanBStatus,
    *,
    at_utc: str,
    booking_ref: str | None = None,
    pnr: str | None = None,
) -> PlanBOption:
    """Transition a PlanBOption across SUGGESTED -> CONSIDERING -> BOOKED."""
    if not can_transition_plan_b(option.status, target_status):
        raise InvalidPlanBTransitionError(
            f"Illegal Plan B transition {option.status} -> {target_status} for {option.plan_id}"
        )

    ts = format_utc(parse_utc(at_utc))
    if target_status == "CONSIDERING":
        return replace(
            option,
            status="CONSIDERING",
            tracks_both_trains=True,
            selected_at=ts,
        )

    # BOOKED: passenger explicitly confirmed external booking; stop tracking original train
    return replace(
        option,
        status="BOOKED",
        tracks_both_trains=False,
        booked_at=ts,
        booking_ref=booking_ref or option.booking_ref or f"EXT-{option.plan_id[-6:].upper()}",
        pnr=pnr or option.pnr,
    )


def _fallback_candidates_for_corridor(
    *,
    from_station_code: str,
    to_station_code: str,
    anchor_dt: datetime,
) -> list[PlanBCandidateInput]:
    """Deterministic fallback candidates for SC, BZA, HYB, and VSKP corridors."""
    src = from_station_code.upper()
    dst = to_station_code.upper()
    service_date = anchor_dt.date().isoformat()

    corridor_catalog: dict[tuple[str, str], list[tuple[str, str, int, int, float, SeatAvailability, float]]] = {
        ("SC", "HYB"): [
            ("12724", "Telangana Express", 25, 45, 0.08, "AVAILABLE", 220.0),
            ("17646", "Repalle - Secunderabad", 50, 75, 0.14, "AVAILABLE", 180.0),
            ("12703", "Falaknuma Express", 80, 105, 0.22, "LIMITED", 240.0),
        ],
        ("SC", "BZA"): [
            ("12714", "Satavahana Express", 30, 330, 0.12, "AVAILABLE", 560.0),
            ("12704", "Falaknuma Express", 55, 365, 0.18, "AVAILABLE", 610.0),
            ("12728", "Godavari Express", 95, 415, 0.25, "LIMITED", 590.0),
        ],
        ("SC", "VSKP"): [
            ("12728", "Godavari Express", 35, 725, 0.16, "AVAILABLE", 980.0),
            ("12740", "Garib Rath Express", 65, 735, 0.20, "LIMITED", 840.0),
            ("12704", "Falaknuma Express", 110, 795, 0.28, "AVAILABLE", 1020.0),
        ],
        ("BZA", "SC"): [
            ("12713", "Satavahana Express", 25, 315, 0.10, "AVAILABLE", 560.0),
            ("12703", "Falaknuma Express", 50, 355, 0.18, "AVAILABLE", 610.0),
            ("12727", "Godavari Express", 90, 410, 0.24, "LIMITED", 590.0),
        ],
        ("BZA", "HYB"): [
            ("12759", "Charminar Express", 30, 345, 0.12, "AVAILABLE", 590.0),
            ("12703", "Falaknuma Express", 65, 385, 0.19, "AVAILABLE", 610.0),
        ],
        ("BZA", "VSKP"): [
            ("12718", "Ratnachal Express", 25, 360, 0.11, "AVAILABLE", 580.0),
            ("12806", "Janmabhoomi Express", 55, 395, 0.17, "AVAILABLE", 540.0),
            ("17239", "Simhadri Express", 95, 470, 0.26, "AVAILABLE", 430.0),
        ],
        ("HYB", "SC"): [
            ("17017", "Rajkot Express", 20, 42, 0.08, "AVAILABLE", 160.0),
            ("12723", "Telangana Express", 45, 68, 0.12, "AVAILABLE", 210.0),
        ],
        ("HYB", "BZA"): [
            ("12760", "Charminar Express", 30, 340, 0.14, "AVAILABLE", 590.0),
            ("17256", "Narasapur Express", 70, 405, 0.22, "LIMITED", 540.0),
        ],
        ("HYB", "VSKP"): [
            ("12728", "Godavari Express", 40, 740, 0.16, "AVAILABLE", 990.0),
            ("12738", "Gowthami Express", 85, 795, 0.23, "AVAILABLE", 960.0),
        ],
        ("VSKP", "BZA"): [
            ("12717", "Ratnachal Express", 25, 355, 0.11, "AVAILABLE", 580.0),
            ("12805", "Janmabhoomi Express", 60, 400, 0.18, "AVAILABLE", 540.0),
        ],
        ("VSKP", "SC"): [
            ("12727", "Godavari Express", 30, 710, 0.15, "AVAILABLE", 980.0),
            ("12739", "Garib Rath Express", 75, 730, 0.22, "LIMITED", 840.0),
        ],
        ("VSKP", "HYB"): [
            ("12727", "Godavari Express", 35, 730, 0.16, "AVAILABLE", 990.0),
            ("12737", "Gowthami Express", 80, 790, 0.24, "AVAILABLE", 960.0),
        ],
    }

    entries = corridor_catalog.get((src, dst))
    if entries is None:
        # Generic deterministic fallback across SC/BZA/HYB/VSKP or any station
        entries = [
            (f"127{src[:2]}1", f"{src}-{dst} Superfast", 30, 210, 0.14, "AVAILABLE", 520.0),
            (f"127{src[:2]}3", f"{src}-{dst} Express", 65, 260, 0.21, "AVAILABLE", 460.0),
        ]

    candidates: list[PlanBCandidateInput] = []
    # Include an already-departed candidate in fallback when testing filtering? No—keep clean feasible + one tight/fast multi-modal option
    for idx, (train_no, train_name, dep_offset_min, arr_offset_min, risk, seat, cost) in enumerate(
        entries, start=1
    ):
        dep_dt = anchor_dt + timedelta(minutes=dep_offset_min)
        arr_dt = anchor_dt + timedelta(minutes=arr_offset_min)
        candidates.append(
            PlanBCandidateInput(
                plan_id=f"planb-{src.lower()}-{dst.lower()}-{idx:02d}",
                strategy="ALTERNATE_TRAIN",
                mode="RAIL",
                from_station_code=src,
                to_station_code=dst,
                departure_time=format_utc(dep_dt),
                arrival_time=format_utc(arr_dt),
                train_no=train_no,
                train_name=train_name,
                service_date=service_date,
                operator="Indian Railways",
                platform=str((idx % 6) + 1),
                estimated_delay_minutes=round(risk * 15.0, 1),
                risk_score=risk,
                seat_availability=seat,
                estimated_cost_inr=cost,
                cancelled=False,
            )
        )

    # Add a hub / multi-modal cab/bus backup for short hops (e.g. SC<->HYB) or hub transfer
    if (src, dst) in {("SC", "HYB"), ("HYB", "SC")}:
        candidates.append(
            PlanBCandidateInput(
                plan_id=f"planb-{src.lower()}-{dst.lower()}-mm",
                strategy="MULTI_MODAL",
                mode="CAB",
                from_station_code=src,
                to_station_code=dst,
                departure_time=format_utc(anchor_dt + timedelta(minutes=15)),
                arrival_time=format_utc(anchor_dt + timedelta(minutes=52)),
                train_no=None,
                train_name="Direct Station Cab",
                service_date=service_date,
                operator="TSRTC / Metro Cab",
                estimated_delay_minutes=5.0,
                risk_score=0.18,
                seat_availability="AVAILABLE",
                estimated_cost_inr=380.0,
                cancelled=False,
            )
        )

    return candidates


def generate_ranked_plan_b(req: PlanBRequest) -> list[PlanBOption]:
    """Filter departed/cancelled candidates, compute buffers, and rank by arrival & risk."""
    if req.max_results <= 0:
        return []

    eval_dt = parse_utc(req.evaluated_at)
    proj_a1_dt = parse_utc(req.projected_arrival_a1)
    orig_arr_dt = parse_utc(req.original_scheduled_arrival)
    earliest_board_dt = max(eval_dt, proj_a1_dt) + timedelta(
        minutes=max(0.0, req.required_transfer_minutes)
    )

    pool = (
        list(req.live_candidates)
        if req.live_candidates
        else _fallback_candidates_for_corridor(
            from_station_code=req.from_station_code,
            to_station_code=req.to_station_code,
            anchor_dt=earliest_board_dt,
        )
    )

    scored: list[tuple[tuple[float, float, float], PlanBCandidateInput, float, float, float]] = []
    for cand in pool:
        if cand.cancelled:
            continue

        dep_dt = parse_utc(cand.departure_time)
        arr_dt = parse_utc(cand.arrival_time)

        # Exclude options whose departure has already passed or falls inside transfer window
        if dep_dt < eval_dt:
            continue
        transfer_buffer = (dep_dt - proj_a1_dt).total_seconds() / 60.0 - req.required_transfer_minutes
        if transfer_buffer < 0.0:
            continue
        if arr_dt <= dep_dt:
            continue

        effective_arr_dt = arr_dt + timedelta(minutes=max(0.0, cand.estimated_delay_minutes))
        duration_min = (effective_arr_dt - dep_dt).total_seconds() / 60.0
        arrival_delta_min = (effective_arr_dt - orig_arr_dt).total_seconds() / 60.0

        # Composite ranking key: earliest arrival timestamp, then lowest risk score, then buffer comfort
        rank_key = (
            effective_arr_dt.timestamp(),
            cand.risk_score,
            -min(transfer_buffer, 30.0),
        )
        scored.append((rank_key, cand, transfer_buffer, duration_min, arrival_delta_min))

    scored.sort(key=lambda item: item[0])

    options: list[PlanBOption] = []
    for rank_idx, (_, cand, transfer_buf, duration_min, arr_delta) in enumerate(
        scored[: req.max_results], start=1
    ):
        svc_date = cand.service_date or parse_utc(cand.departure_time).date().isoformat()
        confidence = round(max(0.05, min(0.99, 1.0 - cand.risk_score)), 2)
        summary_label = (
            f"Train {cand.train_no} ({cand.train_name})"
            if cand.train_no and cand.train_name
            else (f"Train {cand.train_no}" if cand.train_no else cand.operator)
        )
        summary = (
            f"{summary_label} {cand.from_station_code}->{cand.to_station_code}, "
            f"{transfer_buf:.0f}m buffer"
        )
        irctc_url = build_irctc_redirect_url(
            from_station_code=cand.from_station_code,
            to_station_code=cand.to_station_code,
            service_date=svc_date,
            train_no=cand.train_no,
        )

        options.append(
            PlanBOption(
                plan_id=cand.plan_id,
                journey_id=req.journey_id,
                rank=rank_idx,
                strategy=cand.strategy,
                status="SUGGESTED",
                summary=summary,
                mode=cand.mode,
                from_station_code=cand.from_station_code.upper(),
                to_station_code=cand.to_station_code.upper(),
                departure_time=format_utc(parse_utc(cand.departure_time)),
                arrival_time=format_utc(parse_utc(cand.arrival_time)),
                original_train_no=req.original_train_no,
                backup_train_no=cand.train_no,
                service_date=svc_date,
                platform=cand.platform,
                transfer_buffer_minutes=round(transfer_buf, 2),
                total_duration_minutes=round(duration_min, 2),
                arrival_delta_minutes=round(arr_delta, 2),
                confidence_score=confidence,
                risk_score=round(cand.risk_score, 3),
                seat_availability=cand.seat_availability,
                estimated_cost_inr=cand.estimated_cost_inr,
                irctc_redirect_url=irctc_url,
                tracks_both_trains=True,
            )
        )

    return options


if __name__ == "__main__":
    # 1. Candidate filtering (departed & cancelled removed) + ranking by earliest arrival & lowest risk
    live = [
        PlanBCandidateInput(
            plan_id="p-departed",
            strategy="ALTERNATE_TRAIN",
            mode="RAIL",
            from_station_code="SC",
            to_station_code="BZA",
            departure_time="2026-12-18T08:10:00Z",
            arrival_time="2026-12-18T12:40:00Z",
            train_no="11111",
        ),
        PlanBCandidateInput(
            plan_id="p-cancelled",
            strategy="ALTERNATE_TRAIN",
            mode="RAIL",
            from_station_code="SC",
            to_station_code="BZA",
            departure_time="2026-12-18T09:00:00Z",
            arrival_time="2026-12-18T13:30:00Z",
            train_no="22222",
            cancelled=True,
        ),
        PlanBCandidateInput(
            plan_id="p-later-safe",
            strategy="ALTERNATE_TRAIN",
            mode="RAIL",
            from_station_code="SC",
            to_station_code="BZA",
            departure_time="2026-12-18T09:30:00Z",
            arrival_time="2026-12-18T14:40:00Z",
            train_no="12714",
            risk_score=0.10,
        ),
        PlanBCandidateInput(
            plan_id="p-earliest",
            strategy="ALTERNATE_TRAIN",
            mode="RAIL",
            from_station_code="SC",
            to_station_code="BZA",
            departure_time="2026-12-18T08:55:00Z",
            arrival_time="2026-12-18T13:55:00Z",
            train_no="12704",
            risk_score=0.14,
        ),
    ]
    ranked = generate_ranked_plan_b(
        PlanBRequest(
            journey_id="jrn-1",
            from_station_code="SC",
            to_station_code="BZA",
            original_train_no="12760",
            original_scheduled_arrival="2026-12-18T13:20:00Z",
            projected_arrival_a1="2026-12-18T08:30:00Z",
            evaluated_at="2026-12-18T08:15:00Z",
            required_transfer_minutes=12.0,
            live_candidates=live,
        )
    )
    assert len(ranked) == 2
    assert ranked[0].plan_id == "p-earliest" and ranked[0].rank == 1
    assert ranked[1].plan_id == "p-later-safe" and ranked[1].rank == 2
    assert ranked[0].tracks_both_trains is True
    assert "irctc.co.in" in ranked[0].irctc_redirect_url
    assert "trainNo=12704" in ranked[0].irctc_redirect_url

    # 2. Fallback corridor generation for BZA -> VSKP
    fallback = generate_ranked_plan_b(
        PlanBRequest(
            journey_id="jrn-2",
            from_station_code="BZA",
            to_station_code="VSKP",
            original_train_no="12728",
            original_scheduled_arrival="2026-12-18T16:00:00Z",
            projected_arrival_a1="2026-12-18T09:00:00Z",
            evaluated_at="2026-12-18T08:30:00Z",
        )
    )
    assert len(fallback) >= 3 and fallback[0].from_station_code == "BZA"

    # 3. Lifecycle transitions: SUGGESTED -> CONSIDERING -> BOOKED
    considering = transition_plan_b_status(
        ranked[0], "CONSIDERING", at_utc="2026-12-18T08:16:00Z"
    )
    assert considering.status == "CONSIDERING" and considering.tracks_both_trains is True

    booked = transition_plan_b_status(
        considering,
        "BOOKED",
        at_utc="2026-12-18T08:20:00Z",
        booking_ref="IRCTC-88991",
        pnr="4512987654",
    )
    assert booked.status == "BOOKED" and booked.tracks_both_trains is False
    assert booked.booking_ref == "IRCTC-88991"

    try:
        transition_plan_b_status(booked, "CONSIDERING", at_utc="2026-12-18T08:21:00Z")
        raise AssertionError("Expected InvalidPlanBTransitionError")
    except InvalidPlanBTransitionError:
        pass

    print(
        f"RECOVERY_DOMAIN_SMOKE_TEST_OK | top={ranked[0].backup_train_no} "
        f"({ranked[0].status}->{considering.status}->{booked.status}) | "
        f"fallback_bza_vskp={len(fallback)}"
    )
