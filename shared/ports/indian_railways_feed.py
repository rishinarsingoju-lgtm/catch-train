"""Live Indian Railways schedule & position adapter (RailCore & RailRadar).

Uses Python stdlib urllib only (zero extra pip packages).
Reads TRAIN_FEED_API_URL and TRAIN_FEED_API_KEY from os.environ:
- RailCore:  GET {base}/trains/{train_no}/live          (header: X-RailCore-Key)
- RailRadar: GET {base}/trains/{train_no} & .../live   (header: Authorization: Bearer ...)

Does NOT fall back to hardcoded times or simulated telemetry when configured
for journey lookup; raises TrainFeedConfigError or TrainFeedLookupError.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

IST_TZ = timezone(timedelta(hours=5, minutes=30))
DEFAULT_RAILCORE_BASE_URL = "https://ir.railcore.tech/v1"
DEFAULT_RAILRADAR_BASE_URL = "https://api.railradar.in/v1"
DEFAULT_TIMEOUT_SECONDS = 6.0


class TrainFeedError(RuntimeError):
    """Base error for live Indian Railways feed lookups."""


class TrainFeedConfigError(TrainFeedError):
    """Raised when TRAIN_FEED_API_KEY (or provider config) is missing."""


class TrainFeedLookupError(TrainFeedError):
    """Raised when live train schedule/status lookup fails or returns incomplete data."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "TRAIN_FEED_LOOKUP_FAILED",
        status_code: int | None = None,
        run_days: list[str] | None = None,
        candidates: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code
        self.run_days = run_days
        self.candidates = candidates


@dataclass(frozen=True, slots=True)
class LiveLegScheduleAndStatus:
    """Resolved schedule + live running status for one train leg."""

    provider: Literal["RAILCORE", "RAILRADAR"]
    train_no: str
    train_name: str | None
    service_date: str
    from_station_code: str
    to_station_code: str
    scheduled_departure: str  # ISO 8601 UTC
    scheduled_arrival: str  # ISO 8601 UTC
    platform: str | None
    delay_minutes: float
    speed_kmph: float | None
    latitude: float | None
    longitude: float | None
    current_station_code: str | None
    observed_at: str  # ISO 8601 UTC
    is_live_tracking: bool = True
    train_status: str | None = None


def detect_provider(base_url: str) -> Literal["RAILCORE", "RAILRADAR"]:
    lower = base_url.strip().lower()
    if "railradar" in lower:
        return "RAILRADAR"
    return "RAILCORE"


def _normalize_base_url(raw_url: str | None) -> tuple[str, Literal["RAILCORE", "RAILRADAR"]]:
    raw = (raw_url if raw_url is not None else os.environ.get("TRAIN_FEED_API_URL", "")).strip()
    if not raw:
        return DEFAULT_RAILCORE_BASE_URL, "RAILCORE"
    provider = detect_provider(raw)
    cleaned = raw.rstrip("/")
    # Strip any sample endpoint suffix like /trains/12919/live so we always have API base
    cleaned = re.sub(r"/trains/.*$", "", cleaned)
    return cleaned, provider


def _format_provider_http_error(
    status: int,
    raw_body: str,
    *,
    train_no: str,
    service_date: str,
) -> TrainFeedLookupError:
    """Parse provider error JSON into a clean, user-friendly TrainFeedLookupError."""
    parsed: dict[str, Any] = {}
    try:
        loaded = json.loads(raw_body)
        if isinstance(loaded, dict):
            parsed = loaded
    except ValueError:
        parsed = {}

    err_obj = parsed.get("error") if isinstance(parsed.get("error"), dict) else parsed
    details = err_obj.get("details") if isinstance(err_obj.get("details"), dict) else err_obj
    raw_code = str(err_obj.get("code") or parsed.get("code") or "").strip().upper()
    raw_msg = str(err_obj.get("message") or parsed.get("message") or "").strip()

    run_days_raw = (
        (details.get("runDays") if isinstance(details, dict) else None)
        or err_obj.get("runDays")
        or parsed.get("runDays")
    )
    run_days = (
        [str(d).strip() for d in run_days_raw if str(d).strip()]
        if isinstance(run_days_raw, list)
        else None
    )

    cand_raw = (
        (details.get("candidates") if isinstance(details, dict) else None)
        or err_obj.get("candidates")
        or parsed.get("candidates")
    )
    candidates = (
        [str(c).strip() for c in cand_raw if str(c).strip()]
        if isinstance(cand_raw, list)
        else None
    )

    if raw_code == "TRAIN_NOT_RUNNING" or "not running" in raw_msg.lower():
        days_text = ", ".join(d.title() for d in run_days) if run_days else "check schedule"
        friendly = f"Train {train_no} does not run on {service_date}. Valid days: {days_text}."
        return TrainFeedLookupError(
            friendly,
            error_code="TRAIN_NOT_RUNNING",
            status_code=422,
            run_days=run_days,
            candidates=candidates,
        )

    if status == 404 or raw_code in {"TRAIN_NOT_FOUND", "NOT_FOUND"}:
        return TrainFeedLookupError(
            f"Train {train_no} was not found. Please check the train number.",
            error_code=raw_code or "TRAIN_NOT_FOUND",
            status_code=404,
            run_days=run_days,
            candidates=candidates,
        )

    if status in {401, 403}:
        return TrainFeedLookupError(
            "Railway feed authentication failed. Please check the configured API key.",
            error_code="TRAIN_FEED_UNAUTHORIZED",
            status_code=502,
        )

    clean_msg = raw_msg or f"Unable to fetch live details for Train {train_no} right now. Please try again."
    return TrainFeedLookupError(
        clean_msg,
        error_code=raw_code or "TRAIN_FEED_LOOKUP_FAILED",
        status_code=422 if 400 <= status < 500 else 502,
        run_days=run_days,
        candidates=candidates,
    )


def _http_get_json(
    url: str,
    *,
    headers: dict[str, str],
    timeout_seconds: float,
    train_no: str = "",
    service_date: str = "",
) -> dict[str, Any]:
    req = Request(url, headers=headers, method="GET")
    try:
        with urlopen(req, timeout=timeout_seconds) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read().decode("utf-8", errors="replace")
            if status >= 400:
                raise _format_provider_http_error(
                    status, body, train_no=train_no, service_date=service_date
                )
            parsed = json.loads(body)
    except HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise _format_provider_http_error(
            exc.code, err_body, train_no=train_no, service_date=service_date
        ) from exc
    except (URLError, TimeoutError, OSError):
        raise TrainFeedLookupError(
            f"Could not reach the railway data service for Train {train_no}. Please try again.",
            error_code="TRAIN_FEED_UNREACHABLE",
            status_code=502,
        )
    except ValueError:
        raise TrainFeedLookupError(
            f"Received an invalid response from the railway data service for Train {train_no}.",
            error_code="TRAIN_FEED_INVALID_RESPONSE",
            status_code=502,
        )

    if not isinstance(parsed, dict):
        raise TrainFeedLookupError(
            f"Received an unexpected response for Train {train_no}.",
            error_code="TRAIN_FEED_INVALID_RESPONSE",
            status_code=502,
        )
    return parsed


def _unwrap_payload(payload: dict[str, Any]) -> dict[str, Any]:
    for key in ("data", "result", "train", "payload"):
        sub = payload.get(key)
        if isinstance(sub, dict):
            return sub
    return payload


def _parse_time_to_utc(
    raw_val: Any,
    *,
    service_date: str,
    day_offset: int = 0,
) -> str | None:
    if raw_val is None:
        return None
    text = str(raw_val).strip()
    if not text or text in {"--", "-", "N/A", "SRC", "DST"}:
        return None

    # Full ISO datetime
    if "T" in text or re.match(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}", text):
        norm = text.replace(" ", "T")
        if norm.endswith("Z"):
            norm = norm[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(norm)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=IST_TZ)
            return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except ValueError:
            pass

    # HH:MM or HH:MM:SS in IST relative to service_date + day_offset
    m = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$", text)
    if m:
        hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        if 0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59:
            base_d = datetime.fromisoformat(f"{service_date}T00:00:00").date()
            target_d = base_d + timedelta(days=max(0, day_offset))
            dt_ist = datetime(
                target_d.year, target_d.month, target_d.day, hh, mm, ss, tzinfo=IST_TZ
            )
            return dt_ist.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return None


def _extract_stops(data: dict[str, Any]) -> list[dict[str, Any]]:
    for key in (
        "route",
        "stations",
        "stops",
        "schedule",
        "routeStations",
        "stationList",
        "timetable",
    ):
        val = data.get(key)
        if isinstance(val, list) and val:
            return [s for s in val if isinstance(s, dict)]
    return []


def _stop_code(stop: dict[str, Any]) -> str:
    for k in ("stationCode", "station_code", "code", "stnCode", "station"):
        v = stop.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip().upper()
        if isinstance(v, dict) and v.get("code"):
            return str(v["code"]).strip().upper()
    return ""


def _stop_day_offset(stop: dict[str, Any], *, kind: Literal["dep", "arr"] = "dep") -> int:
    keys = (
        ("departureDay", "departure_day", "day", "dayCount", "dayNumber", "day_offset", "dayOffset")
        if kind == "dep"
        else ("arrivalDay", "arrival_day", "day", "dayCount", "dayNumber", "day_offset", "dayOffset")
    )
    for k in keys:
        v = stop.get(k)
        if v is not None:
            try:
                num = int(v)
                if k in {"departureDay", "departure_day", "arrivalDay", "arrival_day", "day", "dayCount", "dayNumber"} and num >= 1:
                    return num - 1
                return max(0, num)
            except (TypeError, ValueError):
                pass
    return 0


def _first_present(obj: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        if obj.get(k) is not None and str(obj.get(k)).strip() != "":
            return obj[k]
    return None


def _to_float_or_none(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def fetch_leg_schedule_and_live(
    *,
    train_no: str,
    service_date: str,
    from_station_code: str,
    to_station_code: str,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> LiveLegScheduleAndStatus:
    """Fetch scheduled times, live delay, platform, and coords from RailCore or RailRadar."""
    resolved_key = (
        api_key if api_key is not None else os.environ.get("TRAIN_FEED_API_KEY", "")
    ).strip()
    if not resolved_key:
        raise TrainFeedConfigError(
            "Live railway lookup requires TRAIN_FEED_API_KEY on the backend environment."
        )

    resolved_base, provider = _normalize_base_url(base_url)
    clean_train = train_no.strip()
    from_code = from_station_code.strip().upper()
    to_code = to_station_code.strip().upper()

    if provider == "RAILCORE":
        headers = {
            "Accept": "application/json",
            "User-Agent": "catch-train/1.0",
            "X-RailCore-Key": resolved_key,
        }
        url = f"{resolved_base}/trains/{quote(clean_train)}/live?date={quote(service_date)}"
        raw_live = _http_get_json(
            url,
            headers=headers,
            timeout_seconds=timeout_seconds,
            train_no=clean_train,
            service_date=service_date,
        )
        merged = _unwrap_payload(raw_live)
        sched_stops: list[dict[str, Any]] = []
    else:
        headers = {
            "Accept": "application/json",
            "User-Agent": "catch-train/1.0",
            "Authorization": f"Bearer {resolved_key}",
        }
        sched_url = f"{resolved_base}/trains/{quote(clean_train)}"
        live_url = f"{resolved_base}/trains/{quote(clean_train)}/live?date={quote(service_date)}"
        raw_sched = _http_get_json(
            sched_url,
            headers=headers,
            timeout_seconds=timeout_seconds,
            train_no=clean_train,
            service_date=service_date,
        )
        raw_live = _http_get_json(
            live_url,
            headers=headers,
            timeout_seconds=timeout_seconds,
            train_no=clean_train,
            service_date=service_date,
        )
        sched_data = _unwrap_payload(raw_sched)
        live_data = _unwrap_payload(raw_live)
        sched_stops = _extract_stops(sched_data)
        merged = {**sched_data, **live_data}
        if not _extract_stops(merged) and sched_stops:
            merged["route"] = sched_stops

    stops = _extract_stops(merged)
    from_idx = next((i for i, s in enumerate(stops) if _stop_code(s) == from_code), None)
    to_idx = next((i for i, s in enumerate(stops) if _stop_code(s) == to_code), None)
    from_stop = stops[from_idx] if from_idx is not None else None
    to_stop = stops[to_idx] if to_idx is not None else None

    if stops and (from_idx is None or to_idx is None or from_idx >= to_idx):
        raise TrainFeedLookupError(
            f"Train {clean_train} does not operate from {from_code} to {to_code} on {service_date}. Check train direction or station codes.",
            error_code="INVALID_SEGMENT",
            status_code=422,
        )

    # Check if /live returned data for the requested service_date; if /live ignored date,
    # compute departure/arrival from requested service_date + day offsets instead.
    live_start_date = str(merged.get("startDate") or "").strip()
    use_iso_from_live = not live_start_date or live_start_date == service_date

    dep_iso: str | None = None
    arr_iso: str | None = None
    if from_stop is not None:
        dep_raw = (
            _first_present(
                from_stop,
                (
                    "scheduledDeparture",
                    "scheduled_departure",
                    "departureTime",
                    "departure_time",
                    "std",
                    "schDep",
                    "dep",
                    "departure",
                ),
            )
            if use_iso_from_live
            else _first_present(from_stop, ("departure", "std", "schDep", "dep"))
        )
        if not use_iso_from_live and dep_raw is None:
            raw_iso = _first_present(from_stop, ("scheduledDeparture", "scheduled_departure"))
            if raw_iso and "T" in str(raw_iso):
                dep_raw = str(raw_iso).split("T", 1)[1][:8]
        dep_iso = _parse_time_to_utc(
            dep_raw,
            service_date=service_date,
            day_offset=_stop_day_offset(from_stop, kind="dep"),
        )
    if to_stop is not None:
        arr_raw = (
            _first_present(
                to_stop,
                (
                    "scheduledArrival",
                    "scheduled_arrival",
                    "arrivalTime",
                    "arrival_time",
                    "sta",
                    "schArr",
                    "arr",
                    "arrival",
                ),
            )
            if use_iso_from_live
            else _first_present(to_stop, ("arrival", "sta", "schArr", "arr"))
        )
        if not use_iso_from_live and arr_raw is None:
            raw_iso = _first_present(to_stop, ("scheduledArrival", "scheduled_arrival"))
            if raw_iso and "T" in str(raw_iso):
                arr_raw = str(raw_iso).split("T", 1)[1][:8]
        arr_iso = _parse_time_to_utc(
            arr_raw,
            service_date=service_date,
            day_offset=_stop_day_offset(to_stop, kind="arr"),
        )

    # Top-level fallback only if provider returned a direct leg response without route array
    if dep_iso is None:
        dep_iso = _parse_time_to_utc(
            _first_present(merged, ("scheduledDeparture", "scheduled_departure", "departureTime")),
            service_date=service_date,
        )
    if arr_iso is None:
        arr_iso = _parse_time_to_utc(
            _first_present(merged, ("scheduledArrival", "scheduled_arrival", "arrivalTime")),
            service_date=service_date,
        )

    if not dep_iso or not arr_iso:
        raise TrainFeedLookupError(
            f"Train {clean_train} does not operate from {from_code} to {to_code} on {service_date}. Check train direction or station codes.",
            error_code="INVALID_SEGMENT",
            status_code=422,
        )

    # Overnight arrival guard if provider omitted dayCount
    if arr_iso <= dep_iso:
        dep_dt = datetime.fromisoformat(dep_iso.replace("Z", "+00:00"))
        arr_dt = datetime.fromisoformat(arr_iso.replace("Z", "+00:00"))
        while arr_dt <= dep_dt:
            arr_dt = arr_dt + timedelta(days=1)
        arr_iso = arr_dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    platform_raw = None
    if from_stop is not None:
        platform_raw = _first_present(
            from_stop, ("platform", "expectedPlatform", "platformNumber", "pf")
        )
    if platform_raw is None:
        platform_raw = _first_present(
            merged, ("platform", "expectedPlatform", "platformNumber")
        )

    loc = merged.get("currentLocation") if isinstance(merged.get("currentLocation"), dict) else {}
    curr_stn = _first_present(
        merged, ("currentStationCode", "currentStation", "lastStationCode", "stationCode")
    ) or _first_present(loc, ("stationCode", "code"))
    curr_stn_upper = str(curr_stn).strip().upper() if curr_stn else None

    lat = _to_float_or_none(
        _first_present(merged, ("lat", "latitude"))
        or _first_present(loc, ("lat", "latitude"))
    )
    lng = _to_float_or_none(
        _first_present(merged, ("lng", "lon", "longitude"))
        or _first_present(loc, ("lng", "lon", "longitude"))
    )
    if (lat is None or lng is None) and sched_stops:
        target_code = curr_stn_upper or from_code
        coord_stop = next((s for s in sched_stops if _stop_code(s) == target_code), None)
        if coord_stop and isinstance(coord_stop.get("station"), dict):
            stn_obj = coord_stop["station"]
            lat = lat if lat is not None else _to_float_or_none(stn_obj.get("lat"))
            lng = lng if lng is not None else _to_float_or_none(stn_obj.get("lng"))

    delay_val = _to_float_or_none(
        _first_present(
            merged,
            ("delayMinutes", "delay_minutes", "lateByMinutes", "delayMins", "delay"),
        )
        or _first_present(loc, ("delayMinutes", "delay"))
    )
    speed_val = _to_float_or_none(
        _first_present(merged, ("speedKmph", "speed_kmph", "currentSpeed", "speed"))
        or _first_present(loc, ("speedKmh", "speedKmph", "speed"))
    )

    obs_raw = _first_present(
        merged, ("lastUpdatedAt", "observedAt", "updatedAt", "lastUpdated", "isoTs", "timestamp")
    )
    observed_at = (
        _parse_time_to_utc(obs_raw, service_date=service_date)
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )

    train_name = _first_present(merged, ("trainName", "train_name", "name"))
    train_status_raw = _first_present(merged, ("status",))
    train_status = str(train_status_raw).strip().lower() if train_status_raw else None
    tracking_mode = str(merged.get("trackingMode") or "").strip().lower()
    is_live_flag = bool(merged.get("isLive", True))
    is_live_tracking = (
        is_live_flag
        and tracking_mode != "none"
        and train_status != "not-started"
    )

    return LiveLegScheduleAndStatus(
        provider=provider,
        train_no=clean_train,
        train_name=str(train_name).strip() if train_name else None,
        service_date=service_date,
        from_station_code=from_code,
        to_station_code=to_code,
        scheduled_departure=dep_iso,
        scheduled_arrival=arr_iso,
        platform=str(platform_raw).strip() if platform_raw is not None else None,
        delay_minutes=delay_val if delay_val is not None else 0.0,
        speed_kmph=speed_val,
        latitude=lat,
        longitude=lng,
        current_station_code=curr_stn_upper,
        observed_at=observed_at,
        is_live_tracking=is_live_tracking,
        train_status=train_status,
    )


def fetch_train_live_position(
    *,
    train_no: str,
    service_date: str,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any] | None:
    """Fetch live coordinates & speed for a train; returns None when unconfigured/unavailable."""
    resolved_key = (
        api_key if api_key is not None else os.environ.get("TRAIN_FEED_API_KEY", "")
    ).strip()
    if not resolved_key:
        return None

    resolved_base, provider = _normalize_base_url(base_url)
    clean_train = train_no.strip()
    headers: dict[str, str] = {"Accept": "application/json", "User-Agent": "catch-train/1.0"}
    if provider == "RAILCORE":
        headers["X-RailCore-Key"] = resolved_key
    else:
        headers["Authorization"] = f"Bearer {resolved_key}"

    url = f"{resolved_base}/trains/{quote(clean_train)}/live?date={quote(service_date)}"
    try:
        raw = _http_get_json(url, headers=headers, timeout_seconds=timeout_seconds)
    except TrainFeedError:
        return None

    data = _unwrap_payload(raw)
    loc = data.get("currentLocation") if isinstance(data.get("currentLocation"), dict) else {}
    curr_stn = _first_present(
        data, ("currentStationCode", "currentStation", "lastStationCode", "stationCode")
    ) or _first_present(loc, ("stationCode", "code"))
    curr_stn_upper = str(curr_stn).strip().upper() if curr_stn else None
    lat = _to_float_or_none(
        _first_present(data, ("lat", "latitude"))
        or _first_present(loc, ("lat", "latitude"))
    )
    lng = _to_float_or_none(
        _first_present(data, ("lng", "lon", "longitude"))
        or _first_present(loc, ("lng", "lon", "longitude"))
    )
    if (lat is None or lng is None) and curr_stn_upper:
        for s in _extract_stops(data):
            if _stop_code(s) == curr_stn_upper and isinstance(s.get("station"), dict):
                lat = lat if lat is not None else _to_float_or_none(s["station"].get("lat"))
                lng = lng if lng is not None else _to_float_or_none(s["station"].get("lng"))
                break
    if lat is None or lng is None:
        return None

    obs_raw = _first_present(
        data, ("lastUpdatedAt", "observedAt", "updatedAt", "lastUpdated", "isoTs", "timestamp")
    )
    observed_at = (
        _parse_time_to_utc(obs_raw, service_date=service_date)
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )
    speed = _to_float_or_none(
        _first_present(data, ("speedKmph", "speed_kmph", "currentSpeed", "speed"))
        or _first_present(loc, ("speedKmh", "speedKmph", "speed"))
    )
    return {
        "provider": provider,
        "trainNo": clean_train,
        "serviceDate": service_date,
        "lat": lat,
        "lng": lng,
        "speedKmph": speed if speed is not None else 0.0,
        "observedAt": observed_at,
        "source": provider,
        "isSimulated": False,
    }
