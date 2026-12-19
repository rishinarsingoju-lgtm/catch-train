"""AWS Lambda handler for the journey-circle slice.

Supports HTTP API Gateway v2 routes:
- POST /api/v1/journeys/{id}/share
  Enforces X-Session-Id ownership of pk=JOURNEY#<id>, sk=META,
  persists pk=SHARE#<token>, sk=META with DynamoDB ttl, emits JourneyShared
  to catch-train-bus, and returns shareUrl & token.
- GET /api/v1/shared/{token}
  Public login-free endpoint; checks token exists, not revoked, not expired,
  loads journey META + RISK#LATEST, and returns sanitized public family view.

All DynamoDB keys are lowercase (pk, sk, gsi1pk, gsi1sk, ttl).
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

if __package__:
    from .domain import (
        DEFAULT_SHARE_EXPIRY_HOURS,
        ShareTokenRecord,
        ShareValidationError,
        build_public_shared_view,
        create_share_token,
        format_utc,
        is_share_active,
        parse_utc,
    )
else:
    import domain as _domain

    DEFAULT_SHARE_EXPIRY_HOURS = _domain.DEFAULT_SHARE_EXPIRY_HOURS
    ShareTokenRecord = _domain.ShareTokenRecord
    ShareValidationError = _domain.ShareValidationError
    build_public_shared_view = _domain.build_public_shared_view
    create_share_token = _domain.create_share_token
    format_utc = _domain.format_utc
    is_share_active = _domain.is_share_active
    parse_utc = _domain.parse_utc

from shared.schemas.dynamodb import GSI1PK, GSI1SK, PK, SK  # noqa: E402
from shared.schemas.events import EVENT_SCHEMA_VERSION, EVENT_SOURCE  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")
PUBLIC_APP_ORIGIN = os.environ.get("PUBLIC_APP_ORIGIN", "").rstrip("/")

_dynamodb_resource: Any = None
_events_client: Any = None


def _get_table(table: Any = None) -> Any:
    global _dynamodb_resource
    if table is not None:
        return table
    if _dynamodb_resource is None:
        _dynamodb_resource = boto3.resource("dynamodb", region_name=AWS_REGION)
    return _dynamodb_resource.Table(TABLE_NAME)


def _get_events_client(events_client: Any = None) -> Any:
    global _events_client
    if events_client is not None:
        return events_client
    if _events_client is None:
        _events_client = boto3.client("events", region_name=AWS_REGION)
    return _events_client


def _to_dynamodb_decimal(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamodb_decimal(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_to_dynamodb_decimal(v) for v in value]
    return value


def _from_dynamodb_decimal(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _from_dynamodb_decimal(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamodb_decimal(v) for v in value]
    return value


def _json_response(status_code: int, body: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(_from_dynamodb_decimal(body)),
    }


def _http_method_and_path(event: dict[str, Any]) -> tuple[str, str]:
    req_ctx = event.get("requestContext") or {}
    http_ctx = req_ctx.get("http") or {}
    method = str(
        http_ctx.get("method") or event.get("httpMethod") or "GET"
    ).upper()
    raw_path = str(event.get("rawPath") or event.get("path") or "")
    return method, raw_path


def _parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    body = event.get("body")
    if not body:
        return {}
    if isinstance(body, dict):
        return body
    if isinstance(body, str):
        parsed = json.loads(body)
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _require_session_id(event: dict[str, Any]) -> str | None:
    headers = {
        str(k).lower(): str(v).strip()
        for k, v in (event.get("headers") or {}).items()
        if v is not None
    }
    session_id = headers.get("x-session-id")
    return session_id if session_id else None


def _extract_journey_id(event: dict[str, Any]) -> str | None:
    path_params = event.get("pathParameters") or {}
    jid = path_params.get("id") or path_params.get("journeyId")
    if jid:
        return str(jid)
    raw_path = str(event.get("rawPath") or event.get("path") or "")
    parts = [p for p in raw_path.split("/") if p]
    for idx, part in enumerate(parts):
        if part == "journeys" and idx + 1 < len(parts):
            return parts[idx + 1]
    return None


def _extract_share_token(event: dict[str, Any]) -> str | None:
    path_params = event.get("pathParameters") or {}
    tok = path_params.get("token")
    if tok:
        return str(tok)
    raw_path = str(event.get("rawPath") or event.get("path") or "")
    parts = [p for p in raw_path.split("/") if p]
    for idx, part in enumerate(parts):
        if part == "shared" and idx + 1 < len(parts):
            return parts[idx + 1]
    return None


def _publish_event(
    events_client: Any,
    *,
    detail_type: str,
    journey_id: str,
    correlation_id: str,
    occurred_at: str,
    detail: dict[str, Any],
) -> None:
    envelope = {
        "version": EVENT_SCHEMA_VERSION,
        "eventId": str(uuid.uuid4()),
        "occurredAt": occurred_at,
        "correlationId": correlation_id,
        "journeyId": journey_id,
        "detailType": detail_type,
        "detail": detail,
    }
    events_client.put_events(
        Entries=[
            {
                "EventBusName": EVENT_BUS_NAME,
                "Source": EVENT_SOURCE,
                "DetailType": detail_type,
                "Detail": json.dumps(_from_dynamodb_decimal(envelope)),
            }
        ]
    )


def _handle_create_share(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    events_client: Any,
) -> dict[str, Any]:
    session_id = _require_session_id(event)
    if not session_id:
        return _json_response(
            401,
            {"error": {"code": "UNAUTHORIZED", "message": "X-Session-Id header required."}},
        )

    journey_id = _extract_journey_id(event)
    if not journey_id:
        return _json_response(
            400, {"error": {"code": "BAD_REQUEST", "message": "Missing journey id."}}
        )

    journey_item = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.meta()}
    ).get("Item")
    if not journey_item:
        return _json_response(
            404,
            {
                "error": {
                    "code": "JOURNEY_NOT_FOUND",
                    "message": f"Journey {journey_id} not found.",
                }
            },
        )

    if str(journey_item.get("userId")) != session_id:
        return _json_response(
            403,
            {
                "error": {
                    "code": "FORBIDDEN",
                    "message": "Only the journey owner can create a share link.",
                }
            },
        )

    body = _parse_json_body(event)
    now_dt = datetime.now(timezone.utc)
    try:
        share_rec = create_share_token(
            journey_id=journey_id,
            owner_session_id=session_id,
            label=body.get("label") or body.get("recipientLabel"),
            expiry_hours=int(body.get("expiryHours", DEFAULT_SHARE_EXPIRY_HOURS)),
            permissions=body.get("permissions"),
            now_utc=now_dt,
        )
    except (ShareValidationError, ValueError, TypeError) as exc:
        return _json_response(
            400, {"error": {"code": "VALIDATION_ERROR", "message": str(exc)}}
        )

    ttl_epoch = int(parse_utc(share_rec.expiresAt).timestamp())
    share_item: dict[str, Any] = {
        "pk": PK.share(share_rec.token),
        "sk": SK.meta(),
        "gsi1pk": GSI1PK.journey(journey_id),
        "gsi1sk": GSI1SK.share(share_rec.token),
        "entityType": "SHARE_LINK",
        "createdAt": share_rec.createdAt,
        "updatedAt": share_rec.createdAt,
        "ttl": ttl_epoch,
        "token": share_rec.token,
        "journeyId": share_rec.journeyId,
        "createdBy": share_rec.ownerSessionId,
        "ownerSessionId": share_rec.ownerSessionId,
        "permissions": list(share_rec.permissions),
        "active": True,
        "revoked": False,
        "expiresAt": share_rec.expiresAt,
    }
    if share_rec.label is not None:
        share_item["label"] = share_rec.label
        share_item["recipientLabel"] = share_rec.label

    ddb_table.put_item(Item=_to_dynamodb_decimal(share_item))

    share_path = f"/shared/{share_rec.token}"
    share_url = f"{PUBLIC_APP_ORIGIN}{share_path}" if PUBLIC_APP_ORIGIN else share_path

    correlation_id = str(
        (event.get("requestContext") or {}).get("requestId") or uuid.uuid4()
    )
    _publish_event(
        events_client,
        detail_type="JourneyShared",
        journey_id=journey_id,
        correlation_id=correlation_id,
        occurred_at=share_rec.createdAt,
        detail={
            "journeyId": journey_id,
            "token": share_rec.token,
            "createdBy": session_id,
            "recipientLabel": share_rec.label,
            "permissions": list(share_rec.permissions),
            "shareUrl": share_url,
            "expiresAt": share_rec.expiresAt,
            "sharedAt": share_rec.createdAt,
        },
    )

    return _json_response(
        201,
        {
            "token": share_rec.token,
            "shareUrl": share_url,
            "journeyId": journey_id,
            "label": share_rec.label,
            "permissions": list(share_rec.permissions),
            "createdAt": share_rec.createdAt,
            "expiresAt": share_rec.expiresAt,
        },
    )


def _item_to_share_record(item: dict[str, Any]) -> ShareTokenRecord:
    clean = _from_dynamodb_decimal(item)
    revoked_flag = bool(clean.get("revoked", False)) or (clean.get("active") is False)
    return ShareTokenRecord(
        token=str(clean["token"]),
        journeyId=str(clean["journeyId"]),
        ownerSessionId=str(clean.get("ownerSessionId") or clean.get("createdBy") or ""),
        createdAt=str(clean["createdAt"]),
        expiresAt=str(clean["expiresAt"]),
        revoked=revoked_flag,
        label=clean.get("label") or clean.get("recipientLabel"),
        permissions=tuple(clean.get("permissions") or ("VIEW_STATUS",)),
        revokedAt=clean.get("revokedAt"),
    )


def _handle_get_shared(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    token = _extract_share_token(event)
    if not token:
        return _json_response(
            400, {"error": {"code": "BAD_REQUEST", "message": "Missing share token."}}
        )

    share_item = ddb_table.get_item(
        Key={"pk": PK.share(token), "sk": SK.meta()}
    ).get("Item")
    if not share_item:
        return _json_response(
            404,
            {
                "error": {
                    "code": "SHARE_NOT_FOUND",
                    "message": "Share link not found.",
                }
            },
        )

    share_rec = _item_to_share_record(share_item)
    now_dt = datetime.now(timezone.utc)
    if not is_share_active(share_rec, now_utc=now_dt):
        return _json_response(
            410,
            {
                "error": {
                    "code": "SHARE_EXPIRED_OR_REVOKED",
                    "message": "This Journey Circle share link has expired or been revoked.",
                }
            },
        )

    journey_item = ddb_table.get_item(
        Key={"pk": PK.journey(share_rec.journeyId), "sk": SK.meta()}
    ).get("Item")
    if not journey_item:
        return _json_response(
            404,
            {
                "error": {
                    "code": "JOURNEY_NOT_FOUND",
                    "message": "Shared journey no longer exists.",
                }
            },
        )

    risk_item = ddb_table.get_item(
        Key={"pk": PK.journey(share_rec.journeyId), "sk": SK.risk_latest()}
    ).get("Item")

    public_view = build_public_shared_view(
        share=share_rec,
        journey=_from_dynamodb_decimal(journey_item),
        latest_risk=_from_dynamodb_decimal(risk_item) if risk_item else None,
    )
    return _json_response(200, public_view)


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    events_client: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for Journey Circle share & public lookup routes."""
    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)
    method, raw_path = _http_method_and_path(event)

    if method == "POST" and raw_path.endswith("/share") and "/journeys/" in raw_path:
        return _handle_create_share(
            event, ddb_table=ddb_table, events_client=eb_client
        )

    if method == "GET" and "/shared/" in raw_path:
        return _handle_get_shared(event, ddb_table=ddb_table)

    return _json_response(
        404,
        {
            "error": {
                "code": "ROUTE_NOT_FOUND",
                "message": f"Unsupported route: {method} {raw_path}",
            }
        },
    )


if __name__ == "__main__":
    from unittest.mock import MagicMock

    store: dict[tuple[str, str], dict[str, Any]] = {
        ("JOURNEY#jrn-demo-1", "META"): {
            "pk": "JOURNEY#jrn-demo-1",
            "sk": "META",
            "entityType": "JOURNEY",
            "journeyId": "jrn-demo-1",
            "userId": "sess-owner",
            "title": "Vijayawada -> Hyderabad",
            "status": "AT_RISK",
            "originStationCode": "BZA",
            "destinationStationCode": "HYB",
            "departureTime": "2026-12-18T05:00:00Z",
            "arrivalTime": "2026-12-18T10:15:00Z",
            "bookingRef": "SECRET-BK-1",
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
        ("JOURNEY#jrn-demo-1", "RISK#LATEST"): {
            "pk": "JOURNEY#jrn-demo-1",
            "sk": "RISK#LATEST",
            "evaluatedAt": "2026-12-18T07:30:00Z",
            "overallRiskLevel": "HIGH_RISK",
            "survivalPercentage": Decimal("48.5"),
            "recommendation": "PREPARE_PLAN_B",
            "projectedArrivalA1": "2026-12-18T09:22:00Z",
        },
    }

    mock_table = MagicMock()
    mock_table.get_item.side_effect = lambda Key: (
        {"Item": store[(Key["pk"], Key["sk"])]}
        if (Key["pk"], Key["sk"]) in store
        else {}
    )
    mock_table.put_item.side_effect = lambda Item: store.__setitem__(
        (Item["pk"], Item["sk"]), Item
    ) or {}

    mock_events = MagicMock()
    mock_events.put_events.return_value = {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-1"}]}

    # 1. Ownership check: wrong X-Session-Id -> 403
    forbidden = lambda_handler(
        {
            "rawPath": "/api/v1/journeys/jrn-demo-1/share",
            "pathParameters": {"id": "jrn-demo-1"},
            "headers": {"X-Session-Id": "sess-intruder"},
            "requestContext": {"http": {"method": "POST"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert forbidden["statusCode"] == 403

    # 2. POST /api/v1/journeys/{id}/share -> 201 + SHARE#<token> + JourneyShared
    created = lambda_handler(
        {
            "rawPath": "/api/v1/journeys/jrn-demo-1/share",
            "pathParameters": {"id": "jrn-demo-1"},
            "headers": {"X-Session-Id": "sess-owner"},
            "body": json.dumps({"label": "Parents", "expiryHours": 24}),
            "requestContext": {"http": {"method": "POST"}, "requestId": "req-share-1"},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert created["statusCode"] == 201
    created_body = json.loads(created["body"])
    token = created_body["token"]
    assert (f"SHARE#{token}", "META") in store
    assert mock_events.put_events.call_args.kwargs["Entries"][0]["DetailType"] == "JourneyShared"

    # 3. GET /api/v1/shared/{token} (no auth header) -> sanitized public view
    shared_res = lambda_handler(
        {
            "rawPath": f"/api/v1/shared/{token}",
            "pathParameters": {"token": token},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert shared_res["statusCode"] == 200
    shared_body = json.loads(shared_res["body"])
    assert shared_body["latestRisk"]["overallRiskLevel"] == "HIGH_RISK"
    for secret in ("sess-owner", "4512987654", "SECRET-BK-1", "gpsConsent"):
        assert secret not in shared_res["body"], f"Leaked secret {secret}"

    # 4. Revoked share token -> 410
    store[(f"SHARE#{token}", "META")]["revoked"] = True
    revoked_res = lambda_handler(
        {
            "rawPath": f"/api/v1/shared/{token}",
            "pathParameters": {"token": token},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert revoked_res["statusCode"] == 410

    print(
        f"CIRCLE_HANDLER_SMOKE_TEST_OK | shareUrl={created_body['shareUrl']} | "
        f"public_risk={shared_body['latestRisk']['overallRiskLevel']} | revoked=410"
    )
