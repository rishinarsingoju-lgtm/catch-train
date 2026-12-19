"""Pure-Python domain logic for the journey-circle slice.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Implements:
- ShareTokenRecord creation & validation
- Expiration / revocation check (is_share_active)
- Public family-view sanitizer (build_public_shared_view) that strips private
  owner identifiers (userId, sessionId, pnr, raw GPS consent/prefs) and returns
  only safe live journey status, route, legs summary, and latest risk/ETA.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

DEFAULT_SHARE_EXPIRY_HOURS = 48
MIN_SHARE_EXPIRY_HOURS = 1
MAX_SHARE_EXPIRY_HOURS = 168  # 7 days

DEFAULT_SHARE_PERMISSIONS: tuple[str, ...] = (
    "VIEW_STATUS",
    "VIEW_LOCATION",
    "RECEIVE_ALERTS",
)

SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "userId",
        "sessionId",
        "ownerSessionId",
        "pnr",
        "coach",
        "seat",
        "bookingRef",
        "preferences",
        "gpsConsent",
        "batterySaver",
        "notificationsEnabled",
        "pk",
        "sk",
        "gsi1pk",
        "gsi1sk",
        "ttl",
        "entityType",
    }
)


class ShareValidationError(ValueError):
    """Raised when share creation or token parameters are invalid."""


@dataclass(frozen=True, slots=True)
class ShareTokenRecord:
    """Domain record for a Journey Circle share link."""

    token: str
    journeyId: str
    ownerSessionId: str
    createdAt: str
    expiresAt: str
    revoked: bool = False
    label: str | None = None
    permissions: tuple[str, ...] = DEFAULT_SHARE_PERMISSIONS
    revokedAt: str | None = None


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


def create_share_token(
    *,
    journey_id: str,
    owner_session_id: str,
    label: str | None = None,
    expiry_hours: int = DEFAULT_SHARE_EXPIRY_HOURS,
    permissions: Sequence[str] | None = None,
    now_utc: str | datetime | None = None,
    token: str | None = None,
) -> ShareTokenRecord:
    """Generate a validated ShareTokenRecord for a journey."""
    if not journey_id.strip():
        raise ShareValidationError("journey_id is required.")
    if not owner_session_id.strip():
        raise ShareValidationError("owner_session_id is required.")
    if not (MIN_SHARE_EXPIRY_HOURS <= expiry_hours <= MAX_SHARE_EXPIRY_HOURS):
        raise ShareValidationError(
            f"expiry_hours must be between {MIN_SHARE_EXPIRY_HOURS} and {MAX_SHARE_EXPIRY_HOURS}."
        )

    now_dt = (
        parse_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    )
    expires_dt = now_dt + timedelta(hours=expiry_hours)
    resolved_token = token.strip() if token else secrets.token_urlsafe(24)
    resolved_perms = tuple(permissions) if permissions else DEFAULT_SHARE_PERMISSIONS

    return ShareTokenRecord(
        token=resolved_token,
        journeyId=journey_id.strip(),
        ownerSessionId=owner_session_id.strip(),
        createdAt=format_utc(now_dt),
        expiresAt=format_utc(expires_dt),
        revoked=False,
        label=label.strip() if label else None,
        permissions=resolved_perms,
    )


def revoke_share_token(
    record: ShareTokenRecord,
    *,
    revoked_at: str | datetime | None = None,
) -> ShareTokenRecord:
    """Mark a ShareTokenRecord as revoked."""
    ts = format_utc(parse_utc(revoked_at)) if revoked_at is not None else format_utc()
    return replace(record, revoked=True, revokedAt=ts)


def is_share_active(
    record: ShareTokenRecord,
    *,
    now_utc: str | datetime | None = None,
) -> bool:
    """Return True iff the share token is not revoked and has not expired."""
    if record.revoked:
        return False
    ref_dt = parse_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    exp_dt = parse_utc(record.expiresAt)
    return ref_dt < exp_dt


def _sanitize_leg(leg: Mapping[str, Any]) -> dict[str, Any]:
    safe_leg: dict[str, Any] = {
        "legIndex": leg.get("legIndex"),
        "trainNo": leg.get("trainNo"),
        "serviceDate": leg.get("serviceDate"),
        "fromStationCode": leg.get("fromStationCode"),
        "toStationCode": leg.get("toStationCode"),
        "scheduledDeparture": leg.get("scheduledDeparture"),
        "scheduledArrival": leg.get("scheduledArrival"),
        "status": leg.get("status", "SCHEDULED"),
    }
    for opt in (
        "trainName",
        "estimatedDeparture",
        "estimatedArrival",
        "departurePlatform",
        "arrivalPlatform",
        "delayMinutes",
    ):
        if leg.get(opt) is not None:
            safe_leg[opt] = leg[opt]
    return safe_leg


def _sanitize_risk(risk: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not risk:
        return None
    safe_risk: dict[str, Any] = {
        "evaluatedAt": risk.get("evaluatedAt"),
        "overallRiskLevel": risk.get("overallRiskLevel"),
        "recommendation": risk.get("recommendation"),
    }
    for opt in (
        "survivalProbability",
        "survivalPercentage",
        "missProbability",
        "connectionStationCode",
        "projectedBufferMinutes",
        "requiredTransferMinutes",
        "inboundDelayMinutes",
        "fogSeverity",
        "freshnessTier",
        "showAsLive",
        "projectedArrivalA1",
        "projectedDepartureD2",
    ):
        if risk.get(opt) is not None:
            safe_risk[opt] = risk[opt]
    return safe_risk


def build_public_shared_view(
    *,
    share: ShareTokenRecord,
    journey: Mapping[str, Any],
    latest_risk: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return sanitized public family-view payload with all owner PII stripped."""
    legs = [_sanitize_leg(leg) for leg in (journey.get("legs") or [])]

    view: dict[str, Any] = {
        "journeyId": share.journeyId,
        "title": journey.get("title")
        or f"{journey.get('originStationCode', '')} -> {journey.get('destinationStationCode', '')}",
        "status": journey.get("status", "ACTIVE"),
        "originStationCode": journey.get("originStationCode"),
        "destinationStationCode": journey.get("destinationStationCode"),
        "departureTime": journey.get("departureTime"),
        "arrivalTime": journey.get("arrivalTime"),
        "legs": legs,
        "latestRisk": _sanitize_risk(latest_risk),
        "share": {
            "label": share.label,
            "permissions": list(share.permissions),
            "expiresAt": share.expiresAt,
        },
    }
    if journey.get("completedAt") is not None:
        view["completedAt"] = journey["completedAt"]
    return view


if __name__ == "__main__":
    t0 = "2026-12-18T06:00:00Z"
    rec = create_share_token(
        journey_id="jrn-demo-1",
        owner_session_id="sess-secret-999",
        label="Family Circle",
        expiry_hours=24,
        now_utc=t0,
    )
    assert len(rec.token) >= 20
    assert is_share_active(rec, now_utc="2026-12-18T12:00:00Z") is True
    assert is_share_active(rec, now_utc="2026-12-19T06:00:01Z") is False

    revoked_rec = revoke_share_token(rec, revoked_at="2026-12-18T08:00:00Z")
    assert is_share_active(revoked_rec, now_utc="2026-12-18T12:00:00Z") is False

    public_view = build_public_shared_view(
        share=rec,
        journey={
            "journeyId": "jrn-demo-1",
            "userId": "sess-secret-999",
            "sessionId": "sess-secret-999",
            "status": "AT_RISK",
            "originStationCode": "BZA",
            "destinationStationCode": "HYB",
            "departureTime": "2026-12-18T05:00:00Z",
            "arrivalTime": "2026-12-18T10:15:00Z",
            "bookingRef": "SECRET-REF",
            "preferences": {"gpsConsent": True, "language": "en"},
            "legs": [
                {
                    "legIndex": 1,
                    "trainNo": "12723",
                    "serviceDate": "2026-12-18",
                    "fromStationCode": "BZA",
                    "toStationCode": "SC",
                    "scheduledDeparture": "2026-12-18T05:00:00Z",
                    "scheduledArrival": "2026-12-18T09:00:00Z",
                    "pnr": "4512987654",
                    "coach": "B2",
                    "seat": "41",
                }
            ],
        },
        latest_risk={
            "evaluatedAt": "2026-12-18T07:30:00Z",
            "overallRiskLevel": "HIGH_RISK",
            "survivalPercentage": 48.5,
            "projectedArrivalA1": "2026-12-18T09:22:00Z",
            "recommendation": "PREPARE_PLAN_B",
        },
    )

    serialized = str(public_view)
    for forbidden in ("sess-secret-999", "4512987654", "SECRET-REF", "gpsConsent", "preferences", "B2"):
        assert forbidden not in serialized, f"PII leaked: {forbidden}"
    assert public_view["latestRisk"]["overallRiskLevel"] == "HIGH_RISK"

    print(
        f"CIRCLE_DOMAIN_SMOKE_TEST_OK | token_len={len(rec.token)} | "
        f"risk={public_view['latestRisk']['overallRiskLevel']}"
    )
