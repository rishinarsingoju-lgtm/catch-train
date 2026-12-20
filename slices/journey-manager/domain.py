"""Pure-Python domain logic for the journey-manager slice.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Implements:
- Journey creation & validation for single-leg (1) and connecting (2) journeys
- Journey status lifecycle: DRAFT | ACTIVE | AT_RISK | RECOVERING | COMPLETED | CANCELLED
- Completion rules (marks COMPLETED, flags GPS tracking termination & escalation cancellation)
- User preference validation (language: en | hi, batterySaver, gpsConsent, notificationsEnabled)
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Literal, Mapping, Sequence, TypeAlias

JourneyStatus: TypeAlias = Literal[
    "DRAFT",
    "ACTIVE",
    "AT_RISK",
    "RECOVERING",
    "COMPLETED",
    "CANCELLED",
]

LanguageCode: TypeAlias = Literal["en", "hi"]

ALLOWED_STATUS_TRANSITIONS: dict[JourneyStatus, frozenset[JourneyStatus]] = {
    "DRAFT": frozenset({"ACTIVE", "AT_RISK", "RECOVERING", "COMPLETED", "CANCELLED"}),
    "ACTIVE": frozenset({"AT_RISK", "RECOVERING", "COMPLETED", "CANCELLED"}),
    "AT_RISK": frozenset({"ACTIVE", "RECOVERING", "COMPLETED", "CANCELLED"}),
    "RECOVERING": frozenset({"ACTIVE", "AT_RISK", "COMPLETED", "CANCELLED"}),
    "COMPLETED": frozenset(),
    "CANCELLED": frozenset(),
}


class JourneyValidationError(ValueError):
    """Raised when journey creation or preference validation fails."""


class InvalidJourneyTransitionError(ValueError):
    """Raised when an invalid journey status transition is attempted."""


@dataclass(frozen=True, slots=True)
class UserPreferences:
    """Validated passenger preferences."""

    language: LanguageCode = "en"
    battery_saver: bool = False
    gps_consent: bool = False
    notifications_enabled: bool = True
    mobility_assistance: bool = False
    prefer_same_station: bool = True
    auto_generate_plan_b: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "batterySaver": self.battery_saver,
            "gpsConsent": self.gps_consent,
            "notificationsEnabled": self.notifications_enabled,
            "mobilityAssistance": self.mobility_assistance,
            "preferSameStation": self.prefer_same_station,
            "autoGeneratePlanB": self.auto_generate_plan_b,
        }


@dataclass(frozen=True, slots=True)
class JourneyLeg:
    """Validated single train leg (1-based index: 1 or 2)."""

    leg_index: int
    train_no: str
    service_date: str
    from_station_code: str
    to_station_code: str
    scheduled_departure: str
    scheduled_arrival: str
    train_name: str | None = None
    platform: str | None = None
    coach: str | None = None
    seat: str | None = None
    pnr: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "legIndex": self.leg_index,
            "trainNo": self.train_no,
            "serviceDate": self.service_date,
            "fromStationCode": self.from_station_code,
            "toStationCode": self.to_station_code,
            "scheduledDeparture": self.scheduled_departure,
            "scheduledArrival": self.scheduled_arrival,
        }
        if self.train_name is not None:
            data["trainName"] = self.train_name
        if self.platform is not None:
            data["platform"] = self.platform
        if self.coach is not None:
            data["coach"] = self.coach
        if self.seat is not None:
            data["seat"] = self.seat
        if self.pnr is not None:
            data["pnr"] = self.pnr
        return data


@dataclass(frozen=True, slots=True)
class JourneyAggregate:
    """Validated journey domain aggregate."""

    journey_id: str
    user_id: str
    status: JourneyStatus
    origin_station_code: str
    destination_station_code: str
    departure_time: str
    arrival_time: str
    passenger_count: int
    legs: tuple[JourneyLeg, ...]
    preferences: UserPreferences
    created_at: str
    updated_at: str
    title: str | None = None
    active_plan_b_rank: int | None = None
    booking_ref: str | None = None
    completed_at: str | None = None


@dataclass(frozen=True, slots=True)
class JourneyCompletionOutcome:
    """Result of completing a journey, including side-effect directives."""

    journey: JourneyAggregate
    stop_gps_tracking: bool
    cancel_escalations: bool
    total_delay_minutes: float
    legs_completed: int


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


def format_utc(dt: datetime | None = None) -> str:
    """Format an aware UTC datetime (or current UTC time) as ISO 8601 with 'Z'."""
    target = dt or datetime.now(timezone.utc)
    utc_dt = (
        target.astimezone(timezone.utc)
        if target.tzinfo
        else target.replace(tzinfo=timezone.utc)
    )
    return utc_dt.isoformat().replace("+00:00", "Z")


def validate_preferences(
    raw: Mapping[str, Any] | None,
    *,
    existing: UserPreferences | None = None,
) -> UserPreferences:
    """Validate and normalize user preferences."""
    base = existing or UserPreferences()
    if raw is None:
        return base
    if not isinstance(raw, Mapping):
        raise JourneyValidationError("preferences must be an object.")

    language = raw.get("language", base.language)
    if language not in ("en", "hi"):
        raise JourneyValidationError(
            f"Unsupported language {language!r}; expected 'en' or 'hi'."
        )

    def _bool_field(key: str, default: bool) -> bool:
        if key not in raw:
            return default
        val = raw[key]
        if not isinstance(val, bool):
            raise JourneyValidationError(f"Preference {key} must be a boolean.")
        return val

    return UserPreferences(
        language=language,
        battery_saver=_bool_field("batterySaver", base.battery_saver),
        gps_consent=_bool_field("gpsConsent", base.gps_consent),
        notifications_enabled=_bool_field(
            "notificationsEnabled", base.notifications_enabled
        ),
        mobility_assistance=_bool_field(
            "mobilityAssistance", base.mobility_assistance
        ),
        prefer_same_station=_bool_field(
            "preferSameStation", base.prefer_same_station
        ),
        auto_generate_plan_b=_bool_field(
            "autoGeneratePlanB", base.auto_generate_plan_b
        ),
    )


def _validate_leg(raw: Mapping[str, Any], leg_index: int) -> JourneyLeg:
    required_fields = (
        "trainNo",
        "serviceDate",
        "fromStationCode",
        "toStationCode",
        "scheduledDeparture",
        "scheduledArrival",
    )
    for field_name in required_fields:
        if not raw.get(field_name):
            raise JourneyValidationError(
                f"Leg {leg_index} missing required field {field_name!r}."
            )

    from_stn = str(raw["fromStationCode"]).strip().upper()
    to_stn = str(raw["toStationCode"]).strip().upper()
    if from_stn == to_stn:
        raise JourneyValidationError(
            f"Leg {leg_index} origin and destination station cannot be identical ({from_stn})."
        )

    dep_dt = parse_utc(str(raw["scheduledDeparture"]))
    arr_dt = parse_utc(str(raw["scheduledArrival"]))
    if arr_dt <= dep_dt:
        raise JourneyValidationError(
            f"Leg {leg_index} scheduledArrival must be after scheduledDeparture."
        )

    return JourneyLeg(
        leg_index=leg_index,
        train_no=str(raw["trainNo"]).strip(),
        service_date=str(raw["serviceDate"]).strip(),
        from_station_code=from_stn,
        to_station_code=to_stn,
        scheduled_departure=format_utc(dep_dt),
        scheduled_arrival=format_utc(arr_dt),
        train_name=str(raw["trainName"]).strip() if raw.get("trainName") else None,
        platform=str(raw["platform"]).strip() if raw.get("platform") else None,
        coach=str(raw["coach"]).strip() if raw.get("coach") else None,
        seat=str(raw["seat"]).strip() if raw.get("seat") else None,
        pnr=str(raw["pnr"]).strip() if raw.get("pnr") else None,
    )


def build_and_validate_journey(
    *,
    journey_id: str,
    user_id: str,
    raw_legs: Sequence[Mapping[str, Any]],
    title: str | None = None,
    passenger_count: int = 1,
    raw_preferences: Mapping[str, Any] | None = None,
    initial_status: JourneyStatus = "ACTIVE",
    created_at: str | None = None,
) -> JourneyAggregate:
    """Validate and construct a 1-leg or 2-leg JourneyAggregate."""
    if not journey_id.strip():
        raise JourneyValidationError("journeyId is required.")
    if not user_id.strip():
        raise JourneyValidationError("userId / X-Session-Id is required.")
    if passenger_count < 1 or passenger_count > 12:
        raise JourneyValidationError(
            f"passengerCount must be between 1 and 12, got {passenger_count}."
        )
    if len(raw_legs) not in (1, 2):
        raise JourneyValidationError(
            f"Journey must contain 1 or 2 legs, got {len(raw_legs)}."
        )

    legs = tuple(
        _validate_leg(raw_leg, idx) for idx, raw_leg in enumerate(raw_legs, start=1)
    )

    if len(legs) == 2:
        leg1, leg2 = legs
        leg1_arr = parse_utc(leg1.scheduled_arrival)
        leg2_dep = parse_utc(leg2.scheduled_departure)
        if leg2_dep <= leg1_arr:
            raise JourneyValidationError(
                f"Connecting train {leg2.train_no} departs {leg2.from_station_code} before train {leg1.train_no} arrives."
            )

    prefs = validate_preferences(raw_preferences)
    now_iso = created_at or format_utc()
    origin = legs[0].from_station_code
    dest = legs[-1].to_station_code
    resolved_title = title.strip() if title else f"{origin} -> {dest}"

    return JourneyAggregate(
        journey_id=journey_id.strip(),
        user_id=user_id.strip(),
        status=initial_status,
        origin_station_code=origin,
        destination_station_code=dest,
        departure_time=legs[0].scheduled_departure,
        arrival_time=legs[-1].scheduled_arrival,
        passenger_count=passenger_count,
        legs=legs,
        preferences=prefs,
        created_at=now_iso,
        updated_at=now_iso,
        title=resolved_title,
    )


def can_transition_journey(current: JourneyStatus, target: JourneyStatus) -> bool:
    """Check whether `current -> target` is permitted in the journey lifecycle."""
    return target in ALLOWED_STATUS_TRANSITIONS[current]


def transition_journey_status(
    journey: JourneyAggregate,
    target_status: JourneyStatus,
    *,
    at_utc: str | None = None,
    active_plan_b_rank: int | None = None,
    booking_ref: str | None = None,
) -> JourneyAggregate:
    """Transition a JourneyAggregate to a new status with lifecycle validation."""
    if journey.status == target_status:
        return replace(
            journey,
            updated_at=at_utc or format_utc(),
            active_plan_b_rank=(
                active_plan_b_rank
                if active_plan_b_rank is not None
                else journey.active_plan_b_rank
            ),
            booking_ref=booking_ref or journey.booking_ref,
        )

    if not can_transition_journey(journey.status, target_status):
        raise InvalidJourneyTransitionError(
            f"Illegal journey transition {journey.status} -> {target_status} for {journey.journey_id}"
        )

    ts = format_utc(parse_utc(at_utc)) if at_utc else format_utc()
    return replace(
        journey,
        status=target_status,
        updated_at=ts,
        active_plan_b_rank=(
            active_plan_b_rank
            if active_plan_b_rank is not None
            else journey.active_plan_b_rank
        ),
        booking_ref=booking_ref or journey.booking_ref,
        completed_at=ts if target_status in ("COMPLETED", "CANCELLED") else journey.completed_at,
    )


def complete_journey(
    journey: JourneyAggregate,
    *,
    completed_at: str | None = None,
    total_delay_minutes: float = 0.0,
) -> JourneyCompletionOutcome:
    """Complete a journey and emit GPS tracking termination & escalation cancellation flags."""
    ts = format_utc(parse_utc(completed_at)) if completed_at else format_utc()
    completed = transition_journey_status(journey, "COMPLETED", at_utc=ts)
    return JourneyCompletionOutcome(
        journey=completed,
        stop_gps_tracking=True,
        cancel_escalations=True,
        total_delay_minutes=max(0.0, float(total_delay_minutes)),
        legs_completed=len(completed.legs),
    )


if __name__ == "__main__":
    # 1. Single-leg journey validation
    single = build_and_validate_journey(
        journey_id="jrn-single-1",
        user_id="sess-001",
        raw_legs=[
            {
                "trainNo": "12723",
                "serviceDate": "2026-12-18",
                "fromStationCode": "bza",
                "toStationCode": "sc",
                "scheduledDeparture": "2026-12-18T05:00:00Z",
                "scheduledArrival": "2026-12-18T09:00:00Z",
            }
        ],
        raw_preferences={"language": "hi", "gpsConsent": True, "batterySaver": True},
    )
    assert len(single.legs) == 1 and single.legs[0].leg_index == 1
    assert single.origin_station_code == "BZA" and single.destination_station_code == "SC"
    assert single.preferences.language == "hi" and single.preferences.gps_consent is True

    # 2. Connecting 2-leg journey validation + status transitions
    connecting = build_and_validate_journey(
        journey_id="jrn-conn-2",
        user_id="sess-001",
        raw_legs=[
            {
                "trainNo": "12723",
                "serviceDate": "2026-12-18",
                "fromStationCode": "BZA",
                "toStationCode": "SC",
                "scheduledDeparture": "2026-12-18T05:00:00Z",
                "scheduledArrival": "2026-12-18T09:00:00Z",
            },
            {
                "trainNo": "12760",
                "serviceDate": "2026-12-18",
                "fromStationCode": "SC",
                "toStationCode": "HYB",
                "scheduledDeparture": "2026-12-18T09:30:00Z",
                "scheduledArrival": "2026-12-18T10:15:00Z",
            },
        ],
    )
    assert len(connecting.legs) == 2 and connecting.legs[1].leg_index == 2
    at_risk = transition_journey_status(connecting, "AT_RISK")
    recovering = transition_journey_status(
        at_risk, "RECOVERING", active_plan_b_rank=1, booking_ref="IRCTC-123"
    )
    outcome = complete_journey(recovering, total_delay_minutes=14.0)
    assert outcome.journey.status == "COMPLETED"
    assert outcome.stop_gps_tracking is True and outcome.cancel_escalations is True

    # 3. Reject invalid leg count (3 legs) & illegal terminal transition
    try:
        build_and_validate_journey(
            journey_id="jrn-bad",
            user_id="sess-001",
            raw_legs=[
                {
                    "trainNo": "1",
                    "serviceDate": "2026-12-18",
                    "fromStationCode": "A",
                    "toStationCode": "B",
                    "scheduledDeparture": "2026-12-18T01:00:00Z",
                    "scheduledArrival": "2026-12-18T02:00:00Z",
                }
            ]
            * 3,
        )
        raise AssertionError("Expected JourneyValidationError for 3 legs")
    except JourneyValidationError:
        pass

    try:
        transition_journey_status(outcome.journey, "ACTIVE")
        raise AssertionError("Expected InvalidJourneyTransitionError")
    except InvalidJourneyTransitionError:
        pass

    # 4. Preference validation check
    try:
        validate_preferences({"language": "fr"})
        raise AssertionError("Expected JourneyValidationError")
    except JourneyValidationError:
        pass

    print(
        f"JOURNEY_DOMAIN_SMOKE_TEST_OK | single={single.title} | "
        f"connecting={outcome.journey.title} ({outcome.journey.status})"
    )
