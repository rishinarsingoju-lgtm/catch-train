"""Pure-Python deterministic disruption simulator for catch-train.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Generates deterministic 5-second-interval EventBridge-compatible event dicts
(source: "SIM", is_simulated: True) aligned with `shared/schemas/events.py` for:
1. NORMAL
2. DENSE_FOG
3. CONGESTION
4. UNSCHEDULED_HALT
5. API_BLACKOUT_GPS_FALLBACK
6. COMPLETE_BLACKOUT_AND_RECOVERY
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, TypeAlias

SIMULATOR_SOURCE: Literal["SIM"] = "SIM"
EVENT_SCHEMA_VERSION = "1.0"
DEFAULT_TICK_INTERVAL_SECONDS = 5

ScenarioName: TypeAlias = Literal[
    "NORMAL",
    "DENSE_FOG",
    "CONGESTION",
    "UNSCHEDULED_HALT",
    "API_BLACKOUT_GPS_FALLBACK",
    "COMPLETE_BLACKOUT_AND_RECOVERY",
]

SimulatorDetailType: TypeAlias = Literal[
    "TelemetryIngested",
    "WeatherRiskChanged",
    "CongestionChanged",
    "DataStale",
]

ALL_SCENARIOS: tuple[ScenarioName, ...] = (
    "NORMAL",
    "DENSE_FOG",
    "CONGESTION",
    "UNSCHEDULED_HALT",
    "API_BLACKOUT_GPS_FALLBACK",
    "COMPLETE_BLACKOUT_AND_RECOVERY",
)


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    """Configuration for a deterministic disruption simulation run."""

    train_no: str = "12723"
    service_date: str = "2026-12-18"
    journey_id: str | None = "jrn-sim-12723"
    start_time_utc: str = "2026-12-18T06:00:00Z"
    interval_seconds: int = DEFAULT_TICK_INTERVAL_SECONDS
    section_id: str = "SEC-KZJ-SC"
    from_station_code: str = "KZJ"
    to_station_code: str = "SC"
    start_lat: float = 17.9718
    start_lng: float = 79.5067
    end_lat: float = 17.4344
    end_lng: float = 78.5013
    steps: int = 24
    target_delay_minutes: float | None = None


def _parse_utc(value: str | datetime) -> datetime:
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


def _format_utc(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def _lerp(start: float, end: float, t: float) -> float:
    clamped = min(1.0, max(0.0, t))
    return start + (end - start) * clamped


def _fog_from_visibility(visibility_meters: float) -> tuple[bool, str, float]:
    if visibility_meters >= 1000.0:
        return False, "NONE", 0.05
    if visibility_meters >= 500.0:
        return True, "LIGHT", 0.30
    if visibility_meters >= 200.0:
        return True, "MODERATE", 0.65
    return True, "DENSE", 0.92


def _make_envelope(
    *,
    scenario: ScenarioName,
    seq: int,
    occurred_at: datetime,
    correlation_id: str,
    journey_id: str | None,
    detail_type: SimulatorDetailType,
    detail: dict[str, Any],
) -> dict[str, Any]:
    return {
        "version": EVENT_SCHEMA_VERSION,
        "eventId": f"sim-{scenario.lower()}-{seq:04d}-{detail_type.lower()}",
        "occurredAt": _format_utc(occurred_at),
        "correlationId": correlation_id,
        "journeyId": journey_id,
        "detailType": detail_type,
        "detail": detail,
    }


def _telemetry_detail(
    *,
    cfg: SimulationConfig,
    ts: datetime,
    lat: float,
    lng: float,
    speed_kmph: float,
    delay_minutes: float,
    previous_delay_minutes: float,
    visibility_meters: float,
    operational_status: str,
    station_code: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fog_zone, fog_severity, _ = _fog_from_visibility(visibility_meters)
    detail: dict[str, Any] = {
        "trainNo": cfg.train_no,
        "serviceDate": cfg.service_date,
        "isoTs": _format_utc(ts),
        "nextStationCode": cfg.to_station_code,
        "sectionId": cfg.section_id,
        "delayMinutes": round(delay_minutes, 2),
        "previousDelayMinutes": round(previous_delay_minutes, 2),
        "speedKmph": round(max(0.0, speed_kmph), 2),
        "latitude": round(lat, 6),
        "longitude": round(lng, 6),
        "fogZone": fog_zone,
        "fogSeverity": fog_severity,
        "visibilityMeters": round(visibility_meters, 1),
        "operationalStatus": operational_status,
        "source": SIMULATOR_SOURCE,
        "is_simulated": True,
        "affectedJourneyIds": [cfg.journey_id] if cfg.journey_id else [],
    }
    if station_code is not None:
        detail["stationCode"] = station_code
    if extra:
        detail.update(extra)
    return detail


def _simulate_normal(cfg: SimulationConfig) -> list[dict[str, Any]]:
    """Scenario 1: Cruising speed, clear visibility -> ON_TRACK (>=85%)."""
    events: list[dict[str, Any]] = []
    start_dt = _parse_utc(cfg.start_time_utc)
    corr_id = f"sim-normal-{cfg.train_no}-{cfg.service_date}"
    prev_delay = 1.0

    for i in range(cfg.steps):
        ts = start_dt + timedelta(seconds=i * cfg.interval_seconds)
        progress = i / max(1, cfg.steps - 1)
        speed = 86.0 + (2.0 if i % 2 == 0 else -1.0)
        delay = 1.0 if i < 12 else 0.5
        events.append(
            _make_envelope(
                scenario="NORMAL",
                seq=len(events) + 1,
                occurred_at=ts,
                correlation_id=corr_id,
                journey_id=cfg.journey_id,
                detail_type="TelemetryIngested",
                detail=_telemetry_detail(
                    cfg=cfg,
                    ts=ts,
                    lat=_lerp(cfg.start_lat, cfg.end_lat, progress * 0.25),
                    lng=_lerp(cfg.start_lng, cfg.end_lng, progress * 0.25),
                    speed_kmph=speed,
                    delay_minutes=delay,
                    previous_delay_minutes=prev_delay,
                    visibility_meters=4200.0,
                    operational_status="ON_TIME",
                    station_code=cfg.from_station_code if i == 0 else None,
                ),
            )
        )
        prev_delay = delay
    return events


def _simulate_dense_fog(cfg: SimulationConfig) -> list[dict[str, Any]]:
    """Scenario 2: Visibility drops, EMA speed decays -> CAUTION to HIGH_RISK/CRITICAL."""
    events: list[dict[str, Any]] = []
    start_dt = _parse_utc(cfg.start_time_utc)
    corr_id = f"sim-dense-fog-{cfg.train_no}-{cfg.service_date}"
    prev_delay = 4.0
    prev_fog = "NONE"
    peak_delay = (
        max(31.0, float(cfg.target_delay_minutes))
        if cfg.target_delay_minutes is not None
        else 31.0
    )

    for i in range(cfg.steps):
        ts = start_dt + timedelta(seconds=i * cfg.interval_seconds)
        frac = i / max(1, cfg.steps - 1)

        # Visibility drops deterministically from 1400m -> 90m
        visibility = _lerp(1400.0, 90.0, min(1.0, frac * 1.15))
        # Speed decays deterministically from 78 km/h -> 22 km/h
        speed = _lerp(78.0, 22.0, frac)
        # Delay accumulates from 4m -> peak_delay
        delay = 4.0 + ((peak_delay - 4.0) * (frac ** 1.25))
        _, fog_sev, fog_score = _fog_from_visibility(visibility)

        if fog_sev != prev_fog:
            events.append(
                _make_envelope(
                    scenario="DENSE_FOG",
                    seq=len(events) + 1,
                    occurred_at=ts,
                    correlation_id=corr_id,
                    journey_id=cfg.journey_id,
                    detail_type="WeatherRiskChanged",
                    detail={
                        "trainNo": cfg.train_no,
                        "serviceDate": cfg.service_date,
                        "sectionId": cfg.section_id,
                        "stationCode": cfg.from_station_code,
                        "isoTs": _format_utc(ts),
                        "previousFogSeverity": prev_fog,
                        "fogSeverity": fog_sev,
                        "visibilityMeters": round(visibility, 1),
                        "fogRiskScore": fog_score,
                        "delayMinutes": round(delay, 2),
                        "source": SIMULATOR_SOURCE,
                        "is_simulated": True,
                    },
                )
            )
            prev_fog = fog_sev

        events.append(
            _make_envelope(
                scenario="DENSE_FOG",
                seq=len(events) + 1,
                occurred_at=ts,
                correlation_id=corr_id,
                journey_id=cfg.journey_id,
                detail_type="TelemetryIngested",
                detail=_telemetry_detail(
                    cfg=cfg,
                    ts=ts,
                    lat=_lerp(cfg.start_lat, cfg.end_lat, frac * 0.16),
                    lng=_lerp(cfg.start_lng, cfg.end_lng, frac * 0.16),
                    speed_kmph=speed,
                    delay_minutes=delay,
                    previous_delay_minutes=prev_delay,
                    visibility_meters=visibility,
                    operational_status="DELAYED" if delay >= 5.0 else "ON_TIME",
                ),
            )
        )
        prev_delay = delay
    return events


def _simulate_congestion(cfg: SimulationConfig) -> list[dict[str, Any]]:
    """Scenario 3: Shared corridor deceleration with CongestionChanged events."""
    events: list[dict[str, Any]] = []
    start_dt = _parse_utc(cfg.start_time_utc)
    corr_id = f"sim-congestion-{cfg.train_no}-{cfg.service_date}"
    prev_delay = 6.0
    prev_congestion = "CLEAR"
    peak_delay = (
        max(26.0, float(cfg.target_delay_minutes))
        if cfg.target_delay_minutes is not None
        else 26.0
    )

    for i in range(cfg.steps):
        ts = start_dt + timedelta(seconds=i * cfg.interval_seconds)
        frac = i / max(1, cfg.steps - 1)

        if frac < 0.25:
            cong_level = "CLEAR"
            speed = 74.0
        elif frac < 0.55:
            cong_level = "MODERATE"
            speed = _lerp(72.0, 44.0, (frac - 0.25) / 0.30)
        elif frac < 0.85:
            cong_level = "HEAVY"
            speed = _lerp(44.0, 18.0, (frac - 0.55) / 0.30)
        else:
            cong_level = "BLOCKED"
            speed = _lerp(18.0, 6.0, (frac - 0.85) / 0.15)

        delay = 6.0 + (peak_delay - 6.0) * frac

        if cong_level != prev_congestion:
            events.append(
                _make_envelope(
                    scenario="CONGESTION",
                    seq=len(events) + 1,
                    occurred_at=ts,
                    correlation_id=corr_id,
                    journey_id=cfg.journey_id,
                    detail_type="CongestionChanged",
                    detail={
                        "sectionId": cfg.section_id,
                        "fromStationCode": cfg.from_station_code,
                        "toStationCode": cfg.to_station_code,
                        "isoTs": _format_utc(ts),
                        "previousCongestionLevel": prev_congestion,
                        "congestionLevel": cong_level,
                        "averageDelayMinutes": round(delay, 2),
                        "delayMinutes": round(delay, 2),
                        "affectedTrainNos": [cfg.train_no, "12760", "17015"],
                        "source": SIMULATOR_SOURCE,
                        "is_simulated": True,
                    },
                )
            )
            prev_congestion = cong_level

        events.append(
            _make_envelope(
                scenario="CONGESTION",
                seq=len(events) + 1,
                occurred_at=ts,
                correlation_id=corr_id,
                journey_id=cfg.journey_id,
                detail_type="TelemetryIngested",
                detail=_telemetry_detail(
                    cfg=cfg,
                    ts=ts,
                    lat=_lerp(cfg.start_lat, cfg.end_lat, frac * 0.14),
                    lng=_lerp(cfg.start_lng, cfg.end_lng, frac * 0.14),
                    speed_kmph=speed,
                    delay_minutes=delay,
                    previous_delay_minutes=prev_delay,
                    visibility_meters=650.0,
                    operational_status="HELD" if cong_level == "BLOCKED" else "DELAYED",
                ),
            )
        )
        prev_delay = delay
    return events


def _simulate_unscheduled_halt(cfg: SimulationConfig) -> list[dict[str, Any]]:
    """Scenario 4: Train decelerates and halts stationary outside station geofence (speed -> 0)."""
    events: list[dict[str, Any]] = []
    start_dt = _parse_utc(cfg.start_time_utc)
    corr_id = f"sim-unscheduled-halt-{cfg.train_no}-{cfg.service_date}"
    prev_delay = 5.0

    # Fixed mid-corridor coordinate outside both KZJ and SC station geofences
    halt_lat = _lerp(cfg.start_lat, cfg.end_lat, 0.42)
    halt_lng = _lerp(cfg.start_lng, cfg.end_lng, 0.42)

    for i in range(cfg.steps):
        ts = start_dt + timedelta(seconds=i * cfg.interval_seconds)
        frac = i / max(1, cfg.steps - 1)
        if i < 5:
            # Approaching halt point
            sub = i / 5.0
            speed = _lerp(64.0, 12.0, sub)
            lat = _lerp(cfg.start_lat, halt_lat, 0.85 + 0.15 * sub)
            lng = _lerp(cfg.start_lng, halt_lng, 0.85 + 0.15 * sub)
            op_status = "DELAYED"
            delay = (
                5.0 + (max(18.0, float(cfg.target_delay_minutes)) - 5.0) * frac
                if cfg.target_delay_minutes is not None
                else 5.0 + sub * 2.0
            )
        else:
            # Stationary outside station geofence
            speed = 0.0
            lat = halt_lat
            lng = halt_lng
            op_status = "HELD"
            delay = (
                5.0 + (max(18.0, float(cfg.target_delay_minutes)) - 5.0) * frac
                if cfg.target_delay_minutes is not None
                else 7.0 + (i - 5) * 0.8
            )

        events.append(
            _make_envelope(
                scenario="UNSCHEDULED_HALT",
                seq=len(events) + 1,
                occurred_at=ts,
                correlation_id=corr_id,
                journey_id=cfg.journey_id,
                detail_type="TelemetryIngested",
                detail=_telemetry_detail(
                    cfg=cfg,
                    ts=ts,
                    lat=lat,
                    lng=lng,
                    speed_kmph=speed,
                    delay_minutes=delay,
                    previous_delay_minutes=prev_delay,
                    visibility_meters=350.0,
                    operational_status=op_status,
                    extra={
                        "outsideStationGeofence": i >= 5,
                        "haltDetected": speed == 0.0,
                    },
                ),
            )
        )
        prev_delay = delay
    return events


def _simulate_api_blackout_gps_fallback(cfg: SimulationConfig) -> list[dict[str, Any]]:
    """Scenario 5: Rail feed halts while consented passenger GPS continues at 5s intervals."""
    events: list[dict[str, Any]] = []
    start_dt = _parse_utc(cfg.start_time_utc)
    corr_id = f"sim-api-blackout-gps-{cfg.train_no}-{cfg.service_date}"
    prev_delay = 8.0
    last_rail_ts = start_dt
    emitted_stale_thresholds: set[int] = set()

    for i in range(cfg.steps):
        ts = start_dt + timedelta(seconds=i * cfg.interval_seconds)
        frac = i / max(1, cfg.steps - 1)
        speed = _lerp(66.0, 52.0, frac)
        peak_delay = (
            max(14.0, float(cfg.target_delay_minutes))
            if cfg.target_delay_minutes is not None
            else 14.0
        )
        delay = 8.0 + frac * (peak_delay - 8.0)

        rail_feed_online = i < 6
        if rail_feed_online:
            last_rail_ts = ts
            feed_channel = "RAIL_FEED"
        else:
            feed_channel = "PASSENGER_GPS_FALLBACK"
            stale_seconds = int((ts - last_rail_ts).total_seconds())
            # Emit DataStale when rail feed silence crosses threshold while GPS fallback stays active
            for threshold, tier in ((15, "SLIGHTLY_STALE"), (60, "ESTIMATED")):
                if stale_seconds >= threshold and threshold not in emitted_stale_thresholds:
                    emitted_stale_thresholds.add(threshold)
                    events.append(
                        _make_envelope(
                            scenario="API_BLACKOUT_GPS_FALLBACK",
                            seq=len(events) + 1,
                            occurred_at=ts,
                            correlation_id=corr_id,
                            journey_id=cfg.journey_id,
                            detail_type="DataStale",
                            detail={
                                "trainNo": cfg.train_no,
                                "serviceDate": cfg.service_date,
                                "isoTs": _format_utc(ts),
                                "lastObservedAt": _format_utc(last_rail_ts),
                                "staleSeconds": stale_seconds,
                                "freshnessTier": tier,
                                "staleFeed": "RAIL_FEED",
                                "fallbackActive": True,
                                "fallbackSource": "CONSENTED_PASSENGER_GPS",
                                "source": SIMULATOR_SOURCE,
                                "is_simulated": True,
                            },
                        )
                    )

        events.append(
            _make_envelope(
                scenario="API_BLACKOUT_GPS_FALLBACK",
                seq=len(events) + 1,
                occurred_at=ts,
                correlation_id=corr_id,
                journey_id=cfg.journey_id,
                detail_type="TelemetryIngested",
                detail=_telemetry_detail(
                    cfg=cfg,
                    ts=ts,
                    lat=_lerp(cfg.start_lat, cfg.end_lat, frac * 0.20),
                    lng=_lerp(cfg.start_lng, cfg.end_lng, frac * 0.20),
                    speed_kmph=speed,
                    delay_minutes=delay,
                    previous_delay_minutes=prev_delay,
                    visibility_meters=450.0,
                    operational_status="DELAYED",
                    extra={
                        "feedChannel": feed_channel,
                        "gpsConsent": True,
                        "railFeedHalted": not rail_feed_online,
                    },
                ),
            )
        )
        prev_delay = delay
    return events


def _simulate_complete_blackout_and_recovery(
    cfg: SimulationConfig,
) -> list[dict[str, Any]]:
    """Scenario 6: All feeds pause >15 min -> BLACKOUT, then resume -> recovery."""
    events: list[dict[str, Any]] = []
    start_dt = _parse_utc(cfg.start_time_utc)
    corr_id = f"sim-blackout-recovery-{cfg.train_no}-{cfg.service_date}"
    prev_delay = 10.0

    # Phase 1: Pre-blackout 5-second interval telemetry (6 ticks)
    pre_ticks = 6
    last_observed_dt = start_dt
    for i in range(pre_ticks):
        ts = start_dt + timedelta(seconds=i * cfg.interval_seconds)
        last_observed_dt = ts
        events.append(
            _make_envelope(
                scenario="COMPLETE_BLACKOUT_AND_RECOVERY",
                seq=len(events) + 1,
                occurred_at=ts,
                correlation_id=corr_id,
                journey_id=cfg.journey_id,
                detail_type="TelemetryIngested",
                detail=_telemetry_detail(
                    cfg=cfg,
                    ts=ts,
                    lat=_lerp(cfg.start_lat, cfg.end_lat, 0.05 + i * 0.005),
                    lng=_lerp(cfg.start_lng, cfg.end_lng, 0.05 + i * 0.005),
                    speed_kmph=56.0 - i * 2.0,
                    delay_minutes=10.0 + i * 0.5,
                    previous_delay_minutes=prev_delay,
                    visibility_meters=300.0,
                    operational_status="DELAYED",
                ),
            )
        )
        prev_delay = 10.0 + i * 0.5

    # Phase 2: Complete feed silence crossing SLIGHTLY_STALE -> ESTIMATED -> BLACKOUT (>15 min = 960s)
    for stale_sec, tier in (
        (150, "SLIGHTLY_STALE"),
        (360, "ESTIMATED"),
        (960, "BLACKOUT"),
    ):
        stale_ts = last_observed_dt + timedelta(seconds=stale_sec)
        events.append(
            _make_envelope(
                scenario="COMPLETE_BLACKOUT_AND_RECOVERY",
                seq=len(events) + 1,
                occurred_at=stale_ts,
                correlation_id=corr_id,
                journey_id=cfg.journey_id,
                detail_type="DataStale",
                detail={
                    "trainNo": cfg.train_no,
                    "serviceDate": cfg.service_date,
                    "isoTs": _format_utc(stale_ts),
                    "lastObservedAt": _format_utc(last_observed_dt),
                    "staleSeconds": stale_sec,
                    "freshnessTier": tier,
                    "staleFeed": "ALL_FEEDS",
                    "fallbackActive": False,
                    "fallbackSource": None,
                    "source": SIMULATOR_SOURCE,
                    "is_simulated": True,
                },
            )
        )

    # Phase 3: Recovery — feeds resume at 5-second intervals after 16 minutes of blackout
    recovery_start = last_observed_dt + timedelta(seconds=960 + cfg.interval_seconds)
    recovery_ticks = max(6, cfg.steps - pre_ticks)
    events.append(
        _make_envelope(
            scenario="COMPLETE_BLACKOUT_AND_RECOVERY",
            seq=len(events) + 1,
            occurred_at=recovery_start,
            correlation_id=corr_id,
            journey_id=cfg.journey_id,
            detail_type="WeatherRiskChanged",
            detail={
                "trainNo": cfg.train_no,
                "serviceDate": cfg.service_date,
                "sectionId": cfg.section_id,
                "stationCode": cfg.to_station_code,
                "isoTs": _format_utc(recovery_start),
                "previousFogSeverity": "MODERATE",
                "fogSeverity": "LIGHT",
                "visibilityMeters": 850.0,
                "fogRiskScore": 0.30,
                "source": SIMULATOR_SOURCE,
                "is_simulated": True,
            },
        )
    )

    for j in range(recovery_ticks):
        ts = recovery_start + timedelta(seconds=j * cfg.interval_seconds)
        frac = j / max(1, recovery_ticks - 1)
        speed = _lerp(42.0, 78.0, frac)
        visibility = _lerp(850.0, 2400.0, frac)
        delay = _lerp(18.0, 14.0, frac)
        events.append(
            _make_envelope(
                scenario="COMPLETE_BLACKOUT_AND_RECOVERY",
                seq=len(events) + 1,
                occurred_at=ts,
                correlation_id=corr_id,
                journey_id=cfg.journey_id,
                detail_type="TelemetryIngested",
                detail=_telemetry_detail(
                    cfg=cfg,
                    ts=ts,
                    lat=_lerp(cfg.start_lat, cfg.end_lat, 0.28 + frac * 0.14),
                    lng=_lerp(cfg.start_lng, cfg.end_lng, 0.28 + frac * 0.14),
                    speed_kmph=speed,
                    delay_minutes=delay,
                    previous_delay_minutes=prev_delay,
                    visibility_meters=visibility,
                    operational_status="DELAYED",
                    extra={"recoveredFromBlackout": True},
                ),
            )
        )
        prev_delay = delay

    return events


def generate_scenario(
    scenario: ScenarioName,
    config: SimulationConfig | None = None,
) -> list[dict[str, Any]]:
    """Generate a deterministic sequence of EventBridge-aligned simulation events."""
    cfg = config or SimulationConfig()
    if cfg.interval_seconds <= 0:
        raise ValueError(f"interval_seconds must be positive, got {cfg.interval_seconds}")
    if cfg.steps <= 0:
        raise ValueError(f"steps must be positive, got {cfg.steps}")

    handlers = {
        "NORMAL": _simulate_normal,
        "DENSE_FOG": _simulate_dense_fog,
        "CONGESTION": _simulate_congestion,
        "UNSCHEDULED_HALT": _simulate_unscheduled_halt,
        "API_BLACKOUT_GPS_FALLBACK": _simulate_api_blackout_gps_fallback,
        "COMPLETE_BLACKOUT_AND_RECOVERY": _simulate_complete_blackout_and_recovery,
    }
    if scenario not in handlers:
        raise ValueError(f"Unknown scenario: {scenario!r}")

    return handlers[scenario](cfg)


def summarize_sequence(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Produce a concise diagnostic summary for a generated simulation sequence."""
    counts: dict[str, int] = {}
    speeds: list[float] = []
    visibilities: list[float] = []
    stale_tiers: list[str] = []

    for evt in events:
        dtype = evt["detailType"]
        counts[dtype] = counts.get(dtype, 0) + 1
        detail = evt["detail"]
        if dtype == "TelemetryIngested":
            speeds.append(float(detail["speedKmph"]))
            visibilities.append(float(detail["visibilityMeters"]))
        elif dtype == "DataStale":
            stale_tiers.append(str(detail["freshnessTier"]))

    return {
        "totalEvents": len(events),
        "detailTypeCounts": counts,
        "firstOccurredAt": events[0]["occurredAt"] if events else None,
        "lastOccurredAt": events[-1]["occurredAt"] if events else None,
        "speedRangeKmph": (round(min(speeds), 1), round(max(speeds), 1)) if speeds else None,
        "visibilityRangeM": (
            (round(min(visibilities), 1), round(max(visibilities), 1))
            if visibilities
            else None
        ),
        "staleTiers": stale_tiers,
    }


if __name__ == "__main__":
    cfg = SimulationConfig()
    for name in ALL_SCENARIOS:
        seq = generate_scenario(name, cfg)
        assert seq, f"Scenario {name} returned empty sequence"
        assert all(
            evt["detail"]["source"] == "SIM" and evt["detail"]["is_simulated"] is True
            for evt in seq
        )
        summary = summarize_sequence(seq)
        print(
            f"[{name}] events={summary['totalEvents']} "
            f"types={summary['detailTypeCounts']} "
            f"window={summary['firstOccurredAt']}..{summary['lastOccurredAt']} "
            f"speed_kmph={summary['speedRangeKmph']} "
            f"visibility_m={summary['visibilityRangeM']}"
            + (f" stale={summary['staleTiers']}" if summary["staleTiers"] else "")
        )
