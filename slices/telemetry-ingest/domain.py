"""Pure-Python domain logic for the telemetry-ingest slice.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Implements:
- 4-tier freshness classification:
  - FRESH (<= 2 min)
  - SLIGHTLY_STALE (2-5 min)
  - ESTIMATED (5-15 min)
  - BLACKOUT (> 15 min, never shown as live)
- Consented foreground passenger GPS ping validation & normalization
  (rejects consent=False or accuracyM > 100m)
- Normalized TrainTelemetryState builder (dataAgeSeconds, freshnessTier, source)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Mapping, TypeAlias

FreshnessTier: TypeAlias = Literal[
    "FRESH",
    "SLIGHTLY_STALE",
    "ESTIMATED",
    "BLACKOUT",
]

TelemetrySource: TypeAlias = Literal["RAILRADAR", "GPS", "SIM", "CACHE"]
TrainOperationalStatus: TypeAlias = Literal[
    "ON_TIME",
    "DELAYED",
    "HELD",
    "TERMINATED",
    "CANCELLED",
]
FogSeverity: TypeAlias = Literal["NONE", "LIGHT", "MODERATE", "DENSE"]

FRESH_MAX_SECONDS = 120.0
SLIGHTLY_STALE_MAX_SECONDS = 300.0
ESTIMATED_MAX_SECONDS = 900.0
MAX_GPS_ACCURACY_METERS = 100.0


class TelemetryValidationError(ValueError):
    """Raised when incoming telemetry or GPS ping fails validation."""


@dataclass(frozen=True, slots=True)
class FreshnessClassification:
    """Computed telemetry freshness tier and age."""

    freshness_tier: FreshnessTier
    data_age_seconds: float
    show_as_live: bool


@dataclass(frozen=True, slots=True)
class NormalizedGpsPing:
    """Validated and normalized foreground passenger GPS ping."""

    train_no: str
    service_date: str
    latitude: float
    longitude: float
    accuracy_m: float
    consent: bool
    observed_at: str
    speed_kmph: float | None = None
    station_code: str | None = None


@dataclass(frozen=True, slots=True)
class TrainTelemetryState:
    """Normalized live/cached train state record."""

    train_no: str
    service_date: str
    observed_at: str
    data_age_seconds: float
    freshness_tier: FreshnessTier
    show_as_live: bool
    source: TelemetrySource
    delay_minutes: float
    operational_status: TrainOperationalStatus
    fog_zone: bool
    fog_severity: FogSeverity
    is_simulated: bool
    speed_kmph: float | None = None
    latitude: float | None = None
    longitude: float | None = None
    visibility_meters: float | None = None
    station_code: str | None = None
    next_station_code: str | None = None
    section_id: str | None = None
    platform: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "trainNo": self.train_no,
            "serviceDate": self.service_date,
            "observedAt": self.observed_at,
            "dataAgeSeconds": self.data_age_seconds,
            "freshnessTier": self.freshness_tier,
            "showAsLive": self.show_as_live,
            "source": self.source,
            "delayMinutes": self.delay_minutes,
            "operationalStatus": self.operational_status,
            "fogZone": self.fog_zone,
            "fogSeverity": self.fog_severity,
            "isSimulated": self.is_simulated,
        }
        if self.speed_kmph is not None:
            data["speedKmph"] = self.speed_kmph
        if self.latitude is not None:
            data["latitude"] = self.latitude
        if self.longitude is not None:
            data["longitude"] = self.longitude
        if self.visibility_meters is not None:
            data["visibilityMeters"] = self.visibility_meters
        if self.station_code is not None:
            data["stationCode"] = self.station_code
        if self.next_station_code is not None:
            data["nextStationCode"] = self.next_station_code
        if self.section_id is not None:
            data["sectionId"] = self.section_id
        if self.platform is not None:
            data["platform"] = self.platform
        return data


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


def classify_freshness(
    observed_at: str | datetime | None,
    *,
    now_utc: str | datetime | None = None,
) -> FreshnessClassification:
    """Classify telemetry into FRESH, SLIGHTLY_STALE, ESTIMATED, or BLACKOUT."""
    if observed_at is None:
        return FreshnessClassification(
            freshness_tier="BLACKOUT",
            data_age_seconds=999999.0,
            show_as_live=False,
        )

    obs_dt = parse_utc(observed_at)
    ref_dt = parse_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    age_seconds = max(0.0, round((ref_dt - obs_dt).total_seconds(), 2))

    if age_seconds <= FRESH_MAX_SECONDS:
        return FreshnessClassification("FRESH", age_seconds, True)
    if age_seconds <= SLIGHTLY_STALE_MAX_SECONDS:
        return FreshnessClassification("SLIGHTLY_STALE", age_seconds, True)
    if age_seconds <= ESTIMATED_MAX_SECONDS:
        return FreshnessClassification("ESTIMATED", age_seconds, True)
    return FreshnessClassification("BLACKOUT", age_seconds, False)


def normalize_source(raw_source: str | None) -> TelemetrySource:
    """Normalize source aliases into RAILRADAR | GPS | SIM | CACHE."""
    val = str(raw_source or "CACHE").strip().upper()
    if val in {"RAILRADAR", "NTES", "RAIL_FEED"}:
        return "RAILRADAR"
    if val in {"GPS", "PASSENGER_GPS"}:
        return "GPS"
    if val in {"SIM", "SIMULATOR"}:
        return "SIM"
    return "CACHE"


def infer_fog_severity(
    visibility_meters: float | None,
    explicit_severity: str | None = None,
) -> tuple[bool, FogSeverity]:
    if explicit_severity in {"NONE", "LIGHT", "MODERATE", "DENSE"}:
        return explicit_severity != "NONE", explicit_severity  # type: ignore[return-value]
    if visibility_meters is None:
        return False, "NONE"
    if visibility_meters >= 1000.0:
        return False, "NONE"
    if visibility_meters >= 500.0:
        return True, "LIGHT"
    if visibility_meters >= 200.0:
        return True, "MODERATE"
    return True, "DENSE"


def validate_gps_ping(
    raw: Mapping[str, Any],
    *,
    now_utc: str | datetime | None = None,
) -> NormalizedGpsPing:
    """Validate consented foreground GPS ping; reject consent=False or accuracyM > 100m."""
    consent = raw.get("consent")
    if consent is not True:
        raise TelemetryValidationError(
            "GPS telemetry requires explicit consent=True."
        )

    for req_field in ("trainNo", "serviceDate", "lat", "lon", "accuracyM"):
        if raw.get(req_field) is None or raw.get(req_field) == "":
            raise TelemetryValidationError(f"Missing required GPS field: {req_field}")

    try:
        lat = float(raw["lat"])
        lon = float(raw["lon"])
        accuracy_m = float(raw["accuracyM"])
    except (TypeError, ValueError) as exc:
        raise TelemetryValidationError("lat, lon, and accuracyM must be numeric.") from exc

    if not -90.0 <= lat <= 90.0:
        raise TelemetryValidationError(f"lat out of bounds [-90, 90]: {lat}")
    if not -180.0 <= lon <= 180.0:
        raise TelemetryValidationError(f"lon out of bounds [-180, 180]: {lon}")
    if accuracy_m < 0.0 or accuracy_m > MAX_GPS_ACCURACY_METERS:
        raise TelemetryValidationError(
            f"GPS accuracyM {accuracy_m}m exceeds maximum allowed {MAX_GPS_ACCURACY_METERS:.0f}m."
        )

    speed = raw.get("speedKmph")
    speed_val = max(0.0, float(speed)) if speed is not None else None
    observed_raw = raw.get("observedAt") or raw.get("isoTs")
    observed_iso = (
        format_utc(parse_utc(observed_raw))
        if observed_raw
        else format_utc(parse_utc(now_utc) if now_utc is not None else None)
    )

    return NormalizedGpsPing(
        train_no=str(raw["trainNo"]).strip(),
        service_date=str(raw["serviceDate"]).strip(),
        latitude=round(lat, 6),
        longitude=round(lon, 6),
        accuracy_m=round(accuracy_m, 2),
        consent=True,
        observed_at=observed_iso,
        speed_kmph=round(speed_val, 2) if speed_val is not None else None,
        station_code=(
            str(raw["stationCode"]).strip().upper() if raw.get("stationCode") else None
        ),
    )


def build_train_telemetry_state(
    raw: Mapping[str, Any],
    *,
    now_utc: str | datetime | None = None,
) -> TrainTelemetryState:
    """Normalize raw/cached/GPS/simulated telemetry into TrainTelemetryState."""
    train_no = str(raw.get("trainNo") or "").strip()
    service_date = str(raw.get("serviceDate") or "").strip()
    if not train_no or not service_date:
        raise TelemetryValidationError("trainNo and serviceDate are required.")

    obs_raw = raw.get("observedAt") or raw.get("lastPingAt") or raw.get("isoTs")
    obs_dt = parse_utc(obs_raw) if obs_raw else (
        parse_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    )
    obs_iso = format_utc(obs_dt)

    freshness = classify_freshness(obs_dt, now_utc=now_utc)
    source = normalize_source(raw.get("source"))
    is_sim = bool(raw.get("is_simulated", raw.get("isSimulated", source == "SIM")))

    vis_raw = raw.get("visibilityMeters")
    vis_val = float(vis_raw) if vis_raw is not None else None
    fog_zone, fog_sev = infer_fog_severity(vis_val, raw.get("fogSeverity"))
    if raw.get("fogZone") is True and not fog_zone:
        fog_zone = True
        fog_sev = "MODERATE"

    lat_raw = raw.get("latitude", raw.get("lat"))
    lon_raw = raw.get("longitude", raw.get("lon"))
    delay_min = float(raw.get("delayMinutes", 0.0))

    raw_status = str(raw.get("operationalStatus") or raw.get("status") or "").upper()
    if raw_status in {"ON_TIME", "DELAYED", "HELD", "TERMINATED", "CANCELLED"}:
        op_status: TrainOperationalStatus = raw_status  # type: ignore[assignment]
    else:
        op_status = "DELAYED" if delay_min >= 5.0 else "ON_TIME"

    return TrainTelemetryState(
        train_no=train_no,
        service_date=service_date,
        observed_at=obs_iso,
        data_age_seconds=freshness.data_age_seconds,
        freshness_tier=freshness.freshness_tier,
        show_as_live=freshness.show_as_live,
        source=source,
        delay_minutes=round(delay_min, 2),
        operational_status=op_status,
        fog_zone=fog_zone,
        fog_severity=fog_sev,
        is_simulated=is_sim,
        speed_kmph=(
            round(float(raw["speedKmph"]), 2)
            if raw.get("speedKmph") is not None
            else None
        ),
        latitude=round(float(lat_raw), 6) if lat_raw is not None else None,
        longitude=round(float(lon_raw), 6) if lon_raw is not None else None,
        visibility_meters=round(vis_val, 1) if vis_val is not None else None,
        station_code=(
            str(raw["stationCode"]).strip().upper()
            if raw.get("stationCode")
            else (
                str(raw["currentStationCode"]).strip().upper()
                if raw.get("currentStationCode")
                else None
            )
        ),
        next_station_code=(
            str(raw["nextStationCode"]).strip().upper()
            if raw.get("nextStationCode")
            else None
        ),
        section_id=str(raw["sectionId"]) if raw.get("sectionId") else None,
        platform=str(raw["platform"]) if raw.get("platform") else None,
    )


if __name__ == "__main__":
    ref = "2026-12-18T08:00:00Z"
    assert classify_freshness("2026-12-18T07:59:00Z", now_utc=ref).freshness_tier == "FRESH"
    assert classify_freshness("2026-12-18T07:56:00Z", now_utc=ref).freshness_tier == "SLIGHTLY_STALE"
    assert classify_freshness("2026-12-18T07:50:00Z", now_utc=ref).freshness_tier == "ESTIMATED"
    blk = classify_freshness("2026-12-18T07:40:00Z", now_utc=ref)
    assert blk.freshness_tier == "BLACKOUT" and blk.show_as_live is False

    ping = validate_gps_ping(
        {
            "trainNo": "12723",
            "serviceDate": "2026-12-18",
            "lat": 17.4344,
            "lon": 78.5013,
            "accuracyM": 28.5,
            "consent": True,
            "speedKmph": 54.0,
        },
        now_utc=ref,
    )
    assert ping.consent is True and ping.accuracy_m == 28.5

    for bad_payload in (
        {
            "trainNo": "12723",
            "serviceDate": "2026-12-18",
            "lat": 17.43,
            "lon": 78.50,
            "accuracyM": 20.0,
            "consent": False,
        },
        {
            "trainNo": "12723",
            "serviceDate": "2026-12-18",
            "lat": 17.43,
            "lon": 78.50,
            "accuracyM": 150.0,
            "consent": True,
        },
    ):
        try:
            validate_gps_ping(bad_payload)
            raise AssertionError("Expected TelemetryValidationError")
        except TelemetryValidationError:
            pass

    state = build_train_telemetry_state(
        {
            "trainNo": "12723",
            "serviceDate": "2026-12-18",
            "isoTs": "2026-12-18T07:58:30Z",
            "source": "NTES",
            "delayMinutes": 18.0,
            "speedKmph": 48.0,
            "visibilityMeters": 180.0,
        },
        now_utc=ref,
    )
    assert state.source == "RAILRADAR" and state.freshness_tier == "FRESH"
    assert state.fog_severity == "DENSE"

    print(
        f"TELEMETRY_DOMAIN_SMOKE_TEST_OK | source={state.source} | "
        f"tier={state.freshness_tier} | age={state.data_age_seconds}s"
    )
