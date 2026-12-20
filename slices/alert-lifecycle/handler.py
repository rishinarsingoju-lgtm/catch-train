"""AWS Lambda handler for the alert-lifecycle slice.

Supports:
1. EventBridge triggers on catch-train-bus:
   ConnectionRiskEvaluated, PlatformChanged, DisruptionDetected, TrainRescheduled
   - Idempotency check via pk=EVENT#<eventId>, sk=META dedupe item
   - Persists ALERT#<alertId> items (and superseded EXPIRED alerts) to catch-train
   - Publishes AlertTriggered / AlertExpired to catch-train-bus
2. HTTP API Gateway v2 routes:
   - GET /api/v1/journeys/{id}/alerts
   - POST /api/v1/journeys/{id}/alerts/{aid}/ack (transitions to ACKED, emits AlertAcknowledged)

All DynamoDB keys are lowercase (pk, sk, gsi1pk, gsi1sk, ttl).
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from dataclasses import replace as dataclass_replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

if __package__:
    from .domain import (
        AlertCategory,
        AlertEvaluationInput,
        AlertRecord,
        InvalidStateTransitionError,
        RiskHysteresisState,
        evaluate_alert_trigger,
        format_utc,
        transition_alert_state,
    )
else:
    import domain as _domain

    AlertCategory = _domain.AlertCategory
    AlertEvaluationInput = _domain.AlertEvaluationInput
    AlertRecord = _domain.AlertRecord
    InvalidStateTransitionError = _domain.InvalidStateTransitionError
    RiskHysteresisState = _domain.RiskHysteresisState
    evaluate_alert_trigger = _domain.evaluate_alert_trigger
    format_utc = _domain.format_utc
    transition_alert_state = _domain.transition_alert_state

from shared.schemas.dynamodb import GSI1PK, GSI1SK, PK, SK  # noqa: E402
from shared.schemas.events import EVENT_SCHEMA_VERSION, EVENT_SOURCE  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")

SUPPORTED_EVENT_TYPES = frozenset(
    {
        "ConnectionRiskEvaluated",
        "PlatformChanged",
        "DisruptionDetected",
        "TrainRescheduled",
    }
)

ALERT_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days
DEDUPE_TTL_SECONDS = 24 * 60 * 60  # 24 hours
HYSTERESIS_SK = "RISK#HYSTERESIS"
CONSUMER_NAME = "alert-lifecycle"

_dynamodb_resource: Any = None
_events_client: Any = None
_bedrock_client: Any = None


def _get_bedrock_client(bedrock_client: Any = None) -> Any:
    global _bedrock_client
    if bedrock_client is not None:
        return bedrock_client
    if _bedrock_client is None:
        _bedrock_client = boto3.client("bedrock-runtime", region_name=AWS_REGION)
    return _bedrock_client


def _reword_alert_with_bedrock(
    alert: AlertRecord,
    *,
    language: str,
    bedrock_client: Any = None,
) -> str:
    """Optionally polish alert wording via Amazon Bedrock; always fail open to template."""
    model_id = os.environ.get("BEDROCK_MODEL_ID", "").strip()
    if not model_id:
        return alert.message

    try:
        client = _get_bedrock_client(bedrock_client)
        lang_label = "Hindi" if language == "hi" else "English"
        prompt = (
            f"Rewrite this Indian Railways passenger disruption alert clearly and concisely "
            f"in {lang_label} (max 2 sentences). Do NOT alter numbers, train numbers, or times.\n\n"
            f"{alert.message}"
        )
        resp = client.converse(
            modelId=model_id,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 140, "temperature": 0.2},
        )
        contents = (
            ((resp.get("output") or {}).get("message") or {}).get("content") or []
        )
        for block in contents:
            text = block.get("text") if isinstance(block, dict) else None
            if text and text.strip():
                return text.strip()
    except Exception:
        return alert.message

    return alert.message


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
    """Recursively convert floats to Decimal and strip None values."""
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
    """Recursively convert DynamoDB Decimals back into int/float for JSON."""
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


def _is_http_event(event: dict[str, Any]) -> bool:
    if "requestContext" in event and isinstance(event["requestContext"], dict):
        if "http" in event["requestContext"] or "httpMethod" in event:
            return True
    if "rawPath" in event or "routeKey" in event:
        return True
    return False


def _http_method_and_path(event: dict[str, Any]) -> tuple[str, str]:
    req_ctx = event.get("requestContext") or {}
    http_ctx = req_ctx.get("http") or {}
    method = str(
        http_ctx.get("method")
        or event.get("httpMethod")
        or "GET"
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


def _extract_session_actor(event: dict[str, Any], body: dict[str, Any]) -> str:
    headers = {
        str(k).lower(): str(v)
        for k, v in (event.get("headers") or {}).items()
        if v is not None
    }
    return str(
        body.get("actorId")
        or headers.get("x-session-id")
        or "anonymous"
    )


def _alert_to_dynamo_item(
    alert: AlertRecord,
    *,
    now_iso: str,
    ttl_epoch: int,
    created_at: str | None = None,
) -> dict[str, Any]:
    channels = ["WS", "PUSH"] if alert.severity == "CRITICAL" else ["WS"]
    item: dict[str, Any] = {
        "pk": PK.journey(alert.journey_id),
        "sk": SK.alert(alert.alert_id),
        "gsi1pk": GSI1PK.alert_status(alert.state),  # type: ignore[arg-type]
        "gsi1sk": GSI1SK.alert(alert.triggered_at, alert.alert_id),
        "entityType": "ALERT",
        "createdAt": created_at or now_iso,
        "updatedAt": now_iso,
        "ttl": ttl_epoch,
        "journeyId": alert.journey_id,
        "alertId": alert.alert_id,
        "type": alert.alert_type,
        "severity": alert.severity,
        "status": alert.state,
        "state": alert.state,
        "escalationLevel": alert.escalation_level,
        "title": alert.title,
        "message": alert.message,
        "channels": channels,
        "triggeredAt": alert.triggered_at,
    }
    if alert.train_no is not None:
        item["trainNo"] = alert.train_no
    if alert.leg_index is not None:
        item["legIndex"] = alert.leg_index
    if alert.risk_level is not None:
        item["riskLevel"] = alert.risk_level
    if alert.survival_percentage is not None:
        item["survivalPercentage"] = alert.survival_percentage
    if alert.seen_at is not None:
        item["seenAt"] = alert.seen_at
    if alert.acked_at is not None:
        item["acknowledgedAt"] = alert.acked_at
    if alert.acted_at is not None:
        item["actedAt"] = alert.acted_at
    if alert.escalated_at is not None:
        item["escalatedAt"] = alert.escalated_at
    if alert.expired_at is not None:
        item["expiredAt"] = alert.expired_at
    if alert.actor_id is not None:
        item["acknowledgedBy"] = alert.actor_id
    if alert.superseded_by is not None:
        item["supersededBy"] = alert.superseded_by
    return item


def _dynamo_item_to_alert(item: dict[str, Any]) -> AlertRecord:
    clean = _from_dynamodb_decimal(item)
    state = str(clean.get("state") or clean.get("status") or "OPEN")
    return AlertRecord(
        alert_id=str(clean["alertId"]),
        journey_id=str(clean["journeyId"]),
        alert_type=clean["type"],
        severity=clean["severity"],
        state=state,  # type: ignore[arg-type]
        title=str(clean["title"]),
        message=str(clean["message"]),
        triggered_at=str(clean["triggeredAt"]),
        train_no=clean.get("trainNo"),
        leg_index=int(clean["legIndex"]) if clean.get("legIndex") is not None else None,
        risk_level=clean.get("riskLevel"),
        survival_percentage=(
            float(clean["survivalPercentage"])
            if clean.get("survivalPercentage") is not None
            else None
        ),
        escalation_level=int(clean.get("escalationLevel", 0)),
        seen_at=clean.get("seenAt"),
        acked_at=clean.get("acknowledgedAt"),
        acted_at=clean.get("actedAt"),
        escalated_at=clean.get("escalatedAt"),
        expired_at=clean.get("expiredAt"),
        actor_id=clean.get("acknowledgedBy"),
        superseded_by=clean.get("supersededBy"),
    )


def _alert_item_to_dto(item: dict[str, Any]) -> dict[str, Any]:
    clean = _from_dynamodb_decimal(item)
    return {
        k: v
        for k, v in clean.items()
        if k
        not in {
            "pk",
            "sk",
            "gsi1pk",
            "gsi1sk",
            "entityType",
            "createdAt",
            "updatedAt",
            "ttl",
        }
    }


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


def _acquire_event_dedupe(
    ddb_table: Any,
    *,
    event_id: str,
    detail_type: str,
    correlation_id: str,
    now_iso: str,
    ttl_epoch: int,
) -> bool:
    """Return True if this eventId has not yet been processed; record EVENT#<id>/META."""
    pk = PK.event(event_id)
    sk = SK.meta()
    existing = ddb_table.get_item(Key={"pk": pk, "sk": sk}).get("Item")
    if existing is not None:
        return False

    dedupe_item = {
        "pk": pk,
        "sk": sk,
        "entityType": "EVENT_DEDUPE",
        "createdAt": now_iso,
        "updatedAt": now_iso,
        "ttl": ttl_epoch,
        "eventId": event_id,
        "detailType": detail_type,
        "consumer": CONSUMER_NAME,
        "processedAt": now_iso,
        "correlationId": correlation_id,
    }
    try:
        ddb_table.put_item(
            Item=dedupe_item,
            ConditionExpression="attribute_not_exists(pk) AND attribute_not_exists(sk)",
        )
    except Exception as exc:
        if exc.__class__.__name__ == "ConditionalCheckFailedException":
            return False
        raise
    return True


def _unwrap_eventbridge(event: dict[str, Any]) -> tuple[str, dict[str, Any], str, str, str]:
    """Return (event_id, detail_type, detail, correlation_id, occurred_at)."""
    detail_type = str(event.get("detail-type") or event.get("detailType") or "")
    raw_detail = event.get("detail") or {}
    if isinstance(raw_detail, str):
        raw_detail = json.loads(raw_detail)

    if (
        isinstance(raw_detail, dict)
        and "detailType" in raw_detail
        and "detail" in raw_detail
        and isinstance(raw_detail["detail"], dict)
    ):
        detail_type = str(raw_detail["detailType"])
        event_id = str(raw_detail.get("eventId") or event.get("id") or uuid.uuid4())
        correlation_id = str(
            raw_detail.get("correlationId") or event.get("id") or event_id
        )
        occurred_at = str(
            raw_detail.get("occurredAt")
            or event.get("time")
            or format_utc(datetime.now(timezone.utc))
        )
        return event_id, detail_type, raw_detail["detail"], correlation_id, occurred_at

    event_id = str(event.get("eventId") or event.get("id") or uuid.uuid4())
    correlation_id = str(
        event.get("correlationId")
        or raw_detail.get("correlationId")
        or event_id
    )
    occurred_at = str(
        event.get("occurredAt")
        or event.get("time")
        or raw_detail.get("evaluatedAt")
        or raw_detail.get("detectedAt")
        or format_utc(datetime.now(timezone.utc))
    )
    return event_id, detail_type, raw_detail, correlation_id, occurred_at


def _resolve_journey_ids(
    ddb_table: Any,
    event: dict[str, Any],
    detail: dict[str, Any],
) -> list[str]:
    journey_ids: list[str] = []
    seen: set[str] = set()

    def _add(jid: str | None) -> None:
        if jid and jid not in seen:
            seen.add(jid)
            journey_ids.append(jid)

    _add(event.get("journeyId"))
    _add(detail.get("journeyId"))
    for jid in detail.get("affectedJourneyIds") or []:
        _add(str(jid))

    if journey_ids:
        return journey_ids

    train_no = detail.get("trainNo")
    service_date = detail.get("serviceDate")
    if train_no and service_date:
        resp = ddb_table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("gsi1pk").eq(
                GSI1PK.train(str(train_no), str(service_date))
            )
            & Key("gsi1sk").begins_with("JOURNEY#"),
        )
        for item in resp.get("Items") or []:
            _add(item.get("journeyId"))

    return journey_ids


def _map_detail_type_to_alert_category(
    detail_type: str,
    detail: dict[str, Any],
) -> AlertCategory:
    if detail_type == "PlatformChanged":
        return "PLATFORM_CHANGE"
    if detail_type == "TrainRescheduled":
        if str(detail.get("operationalStatus") or "").upper() == "CANCELLED":
            return "CANCELLATION"
        return "TRAIN_RESCHEDULED"
    if detail_type == "DisruptionDetected":
        if detail.get("fogSeverity") in ("LIGHT", "MODERATE", "DENSE"):
            return "FOG_DELAY"
        return "DISRUPTION_DETECTED"
    # ConnectionRiskEvaluated
    if detail.get("overallRiskLevel") == "MISSED":
        return "MISSED_CONNECTION"
    return "CONNECTION_RISK"


def _handle_eventbridge(
    event: dict[str, Any],
    *,
    table: Any = None,
    events_client: Any = None,
) -> dict[str, Any]:
    event_id, detail_type, detail, correlation_id, occurred_at = _unwrap_eventbridge(event)
    if detail_type not in SUPPORTED_EVENT_TYPES:
        return {
            "status": "ignored",
            "reason": f"Unsupported detailType: {detail_type}",
        }

    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)
    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc(now_dt)
    dedupe_ttl = int(now_dt.timestamp()) + DEDUPE_TTL_SECONDS
    alert_ttl = int(now_dt.timestamp()) + ALERT_TTL_SECONDS

    if not _acquire_event_dedupe(
        ddb_table,
        event_id=event_id,
        detail_type=detail_type,
        correlation_id=correlation_id,
        now_iso=now_iso,
        ttl_epoch=dedupe_ttl,
    ):
        return {
            "status": "duplicate",
            "eventId": event_id,
            "detailType": detail_type,
        }

    journey_ids = _resolve_journey_ids(ddb_table, event, detail)
    triggered_ids: list[str] = []
    expired_ids: list[str] = []
    suppressed_journeys: list[str] = []

    for journey_id in journey_ids:
        existing_resp = ddb_table.query(
            KeyConditionExpression=Key("pk").eq(PK.journey(journey_id))
            & Key("sk").begins_with("ALERT#"),
        )
        existing_items = existing_resp.get("Items") or []
        existing_by_id = {
            str(item["alertId"]): item for item in existing_items if "alertId" in item
        }
        existing_records = [_dynamo_item_to_alert(item) for item in existing_items]

        hyst_item = ddb_table.get_item(
            Key={"pk": PK.journey(journey_id), "sk": HYSTERESIS_SK}
        ).get("Item")
        prev_hyst = (
            RiskHysteresisState(
                risk_level=hyst_item["riskLevel"],
                survival_percentage=float(_from_dynamodb_decimal(hyst_item["survivalPercentage"])),
                evaluated_at=str(hyst_item["evaluatedAt"]),
                recovery_candidate_since=hyst_item.get("recoveryCandidateSince"),
            )
            if hyst_item
            else None
        )

        # Resolve language preference from journey META if present
        journey_meta = ddb_table.get_item(
            Key={"pk": PK.journey(journey_id), "sk": SK.meta()}
        ).get("Item") or {}
        prefs = journey_meta.get("preferences") or {}
        lang = "hi" if prefs.get("language") == "hi" else "en"

        survival_pct: float | None = None
        if detail.get("survivalPercentage") is not None:
            survival_pct = float(detail["survivalPercentage"])
        elif detail.get("survivalProbability") is not None:
            survival_pct = round(float(detail["survivalProbability"]) * 100.0, 2)
        elif detail.get("missProbability") is not None:
            survival_pct = round((1.0 - float(detail["missProbability"])) * 100.0, 2)

        raw_risk = detail.get("overallRiskLevel")
        alert_cat = _map_detail_type_to_alert_category(detail_type, detail)
        new_alert_id = f"alt-{uuid.uuid4().hex[:12]}"

        decision = evaluate_alert_trigger(
            AlertEvaluationInput(
                journey_id=journey_id,
                new_alert_id=new_alert_id,
                evaluated_at=occurred_at,
                alert_type=alert_cat,
                raw_risk_level=raw_risk,
                survival_percentage=survival_pct,
                train_no=detail.get("trainNo"),
                leg_index=detail.get("criticalLegIndex", detail.get("legIndex")),
                language=lang,  # type: ignore[arg-type]
                station_code=detail.get("connectionStationCode") or detail.get("stationCode"),
                old_platform=detail.get("previousPlatform"),
                new_platform=detail.get("newPlatform"),
                delay_minutes=(
                    float(detail["inboundDelayMinutes"])
                    if detail.get("inboundDelayMinutes") is not None
                    else (
                        float(detail["delayMinutes"])
                        if detail.get("delayMinutes") is not None
                        else None
                    )
                ),
                previous_risk_state=prev_hyst,
                existing_alerts=existing_records,
            )
        )

        if decision.next_hysteresis_state is not None:
            hyst_record: dict[str, Any] = {
                "pk": PK.journey(journey_id),
                "sk": HYSTERESIS_SK,
                "entityType": "LATEST_RISK",
                "createdAt": hyst_item["createdAt"] if hyst_item else now_iso,
                "updatedAt": now_iso,
                "ttl": alert_ttl,
                "journeyId": journey_id,
                "riskLevel": decision.next_hysteresis_state.risk_level,
                "survivalPercentage": decision.next_hysteresis_state.survival_percentage,
                "evaluatedAt": decision.next_hysteresis_state.evaluated_at,
            }
            if decision.next_hysteresis_state.recovery_candidate_since is not None:
                hyst_record["recoveryCandidateSince"] = (
                    decision.next_hysteresis_state.recovery_candidate_since
                )
            ddb_table.put_item(Item=_to_dynamodb_decimal(hyst_record))

        if not decision.should_trigger or decision.new_alert is None:
            if decision.suppressed_by_cooldown:
                suppressed_journeys.append(journey_id)
            continue

        # Mark superseded OPEN/SEEN alerts as EXPIRED and publish AlertExpired
        for expired in decision.superseded_alerts:
            orig_item = existing_by_id.get(expired.alert_id) or {}
            expired_dynamo = _alert_to_dynamo_item(
                expired,
                now_iso=now_iso,
                ttl_epoch=alert_ttl,
                created_at=orig_item.get("createdAt"),
            )
            ddb_table.put_item(Item=_to_dynamodb_decimal(expired_dynamo))
            expired_ids.append(expired.alert_id)
            _publish_event(
                eb_client,
                detail_type="AlertExpired",
                journey_id=journey_id,
                correlation_id=correlation_id,
                occurred_at=expired.expired_at or now_iso,
                detail={
                    "journeyId": journey_id,
                    "alertId": expired.alert_id,
                    "expiredAt": expired.expired_at or now_iso,
                    "supersededBy": expired.superseded_by,
                    "reason": "SUPERSEDED_BY_NEWER_ALERT",
                },
            )

        new_alert = decision.new_alert
        reworded_message = _reword_alert_with_bedrock(new_alert, language=lang)
        if reworded_message != new_alert.message:
            new_alert = dataclass_replace(new_alert, message=reworded_message)
        new_dynamo = _alert_to_dynamo_item(
            new_alert,
            now_iso=now_iso,
            ttl_epoch=alert_ttl,
        )
        ddb_table.put_item(Item=_to_dynamodb_decimal(new_dynamo))
        triggered_ids.append(new_alert.alert_id)

        _publish_event(
            eb_client,
            detail_type="AlertTriggered",
            journey_id=journey_id,
            correlation_id=correlation_id,
            occurred_at=new_alert.triggered_at,
            detail={
                "journeyId": journey_id,
                "alertId": new_alert.alert_id,
                "legIndex": new_alert.leg_index,
                "type": new_alert.alert_type,
                "severity": new_alert.severity,
                "state": new_alert.state,
                "title": new_alert.title,
                "message": new_alert.message,
                "channels": new_dynamo["channels"],
                "triggeredAt": new_alert.triggered_at,
                "escalationLevel": new_alert.escalation_level,
                "metadata": {
                    "triggerReason": decision.reason,
                    "cooldownBypassed": decision.cooldown_bypassed,
                    "riskLevel": new_alert.risk_level,
                    "survivalPercentage": new_alert.survival_percentage,
                },
            },
        )

    return {
        "status": "ok",
        "eventId": event_id,
        "detailType": detail_type,
        "triggeredAlertIds": triggered_ids,
        "expiredAlertIds": expired_ids,
        "suppressedJourneys": suppressed_journeys,
    }


def _extract_alert_route_params(event: dict[str, Any]) -> tuple[str | None, str | None]:
    path_params = event.get("pathParameters") or {}
    journey_id = path_params.get("id") or path_params.get("journeyId")
    alert_id = path_params.get("aid") or path_params.get("alertId")

    raw_path = str(event.get("rawPath") or event.get("path") or "")
    parts = [p for p in raw_path.split("/") if p]
    for idx, part in enumerate(parts):
        if part == "journeys" and idx + 1 < len(parts):
            journey_id = journey_id or parts[idx + 1]
        if part == "alerts" and idx + 1 < len(parts):
            candidate = parts[idx + 1]
            if candidate != "ack":
                alert_id = alert_id or candidate

    return (str(journey_id) if journey_id else None, str(alert_id) if alert_id else None)


def _handle_list_alerts(
    event: dict[str, Any],
    *,
    table: Any = None,
) -> dict[str, Any]:
    journey_id, _ = _extract_alert_route_params(event)
    if not journey_id:
        return _json_response(
            400,
            {"error": {"code": "BAD_REQUEST", "message": "Missing journey id."}},
        )

    ddb_table = _get_table(table)
    resp = ddb_table.query(
        KeyConditionExpression=Key("pk").eq(PK.journey(journey_id))
        & Key("sk").begins_with("ALERT#"),
    )
    items = resp.get("Items") or []

    query_params = event.get("queryStringParameters") or {}
    status_filter = query_params.get("status")
    severity_filter = query_params.get("severity")

    alerts = [_alert_item_to_dto(item) for item in items]
    if status_filter:
        alerts = [
            a
            for a in alerts
            if a.get("state") == status_filter or a.get("status") == status_filter
        ]
    if severity_filter:
        alerts = [a for a in alerts if a.get("severity") == severity_filter]

    alerts.sort(key=lambda a: str(a.get("triggeredAt") or ""), reverse=True)
    return _json_response(
        200,
        {
            "journeyId": journey_id,
            "alerts": alerts,
            "meta": {"count": len(alerts)},
        },
    )


def _handle_ack_alert(
    event: dict[str, Any],
    *,
    table: Any = None,
    events_client: Any = None,
) -> dict[str, Any]:
    journey_id, alert_id = _extract_alert_route_params(event)
    if not journey_id or not alert_id:
        return _json_response(
            400,
            {
                "error": {
                    "code": "BAD_REQUEST",
                    "message": "Missing journey id or alert id.",
                }
            },
        )

    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)
    existing = ddb_table.get_item(
        Key={"pk": PK.journey(journey_id), "sk": SK.alert(alert_id)}
    ).get("Item")
    if not existing:
        return _json_response(
            404,
            {
                "error": {
                    "code": "ALERT_NOT_FOUND",
                    "message": f"Alert {alert_id} not found for journey {journey_id}.",
                }
            },
        )

    body = _parse_json_body(event)
    actor_id = _extract_session_actor(event, body)
    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc(now_dt)
    ttl_epoch = int(now_dt.timestamp()) + ALERT_TTL_SECONDS

    record = _dynamo_item_to_alert(existing)
    try:
        acked_record = transition_alert_state(
            record,
            "ACKED",
            at_utc=now_iso,
            actor_id=actor_id,
        )
    except InvalidStateTransitionError as exc:
        return _json_response(
            409,
            {"error": {"code": "INVALID_STATE_TRANSITION", "message": str(exc)}},
        )

    updated_item = _alert_to_dynamo_item(
        acked_record,
        now_iso=now_iso,
        ttl_epoch=ttl_epoch,
        created_at=existing.get("createdAt"),
    )
    ddb_table.put_item(Item=_to_dynamodb_decimal(updated_item))

    correlation_id = str(
        (event.get("requestContext") or {}).get("requestId") or uuid.uuid4()
    )
    _publish_event(
        eb_client,
        detail_type="AlertAcknowledged",
        journey_id=journey_id,
        correlation_id=correlation_id,
        occurred_at=now_iso,
        detail={
            "journeyId": journey_id,
            "alertId": alert_id,
            "acknowledgedAt": now_iso,
            "acknowledgedBy": actor_id,
            "viaChannel": str(body.get("viaChannel") or "WS"),
            "note": body.get("note"),
        },
    )

    return _json_response(200, {"alert": _alert_item_to_dto(updated_item)})


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    events_client: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for EventBridge and HTTP API Gateway v2."""
    if _is_http_event(event):
        method, raw_path = _http_method_and_path(event)
        if method == "GET" and raw_path.endswith("/alerts"):
            return _handle_list_alerts(event, table=table)
        if method == "POST" and raw_path.endswith("/ack"):
            return _handle_ack_alert(
                event, table=table, events_client=events_client
            )
        return _json_response(
            404,
            {
                "error": {
                    "code": "ROUTE_NOT_FOUND",
                    "message": f"Unsupported route: {method} {raw_path}",
                }
            },
        )

    return _handle_eventbridge(
        event, table=table, events_client=events_client
    )


if __name__ == "__main__":
    from unittest.mock import MagicMock

    store: dict[tuple[str, str], dict[str, Any]] = {
        ("JOURNEY#jrn-demo-1", "META"): {
            "pk": "JOURNEY#jrn-demo-1",
            "sk": "META",
            "entityType": "JOURNEY",
            "journeyId": "jrn-demo-1",
            "userId": "usr-1",
            "preferences": {"language": "en"},
        }
    }

    mock_table = MagicMock()

    def _mock_get_item(Key: dict[str, str]) -> dict[str, Any]:
        item = store.get((Key["pk"], Key["sk"]))
        return {"Item": item} if item else {}

    def _mock_put_item(Item: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        cond = kwargs.get("ConditionExpression", "")
        key = (Item["pk"], Item["sk"])
        if "attribute_not_exists" in str(cond) and key in store:
            class ConditionalCheckFailedException(Exception):
                pass
            raise ConditionalCheckFailedException("Duplicate")
        store[key] = Item
        return {}

    def _mock_query(**kwargs: Any) -> dict[str, Any]:
        items = [
            v
            for (pk, sk), v in store.items()
            if pk == "JOURNEY#jrn-demo-1" and sk.startswith("ALERT#")
        ]
        return {"Items": items}

    mock_table.get_item.side_effect = _mock_get_item
    mock_table.put_item.side_effect = _mock_put_item
    mock_table.query.side_effect = _mock_query

    mock_events = MagicMock()
    mock_events.put_events.return_value = {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-1"}]}

    # 1. EventBridge ConnectionRiskEvaluated -> triggers OPEN alert
    eb_risk_event = {
        "id": "evt-risk-001",
        "detail-type": "ConnectionRiskEvaluated",
        "source": "catch-train",
        "time": "2026-12-18T07:20:00Z",
        "detail": {
            "journeyId": "jrn-demo-1",
            "evaluatedAt": "2026-12-18T07:20:00Z",
            "overallRiskLevel": "HIGH_RISK",
            "survivalProbability": 0.42,
            "missProbability": 0.58,
            "criticalLegIndex": 0,
            "connectionStationCode": "SC",
            "inboundDelayMinutes": 22.0,
        },
    }
    r1 = lambda_handler(eb_risk_event, None, table=mock_table, events_client=mock_events)
    assert r1["status"] == "ok" and len(r1["triggeredAlertIds"]) == 1, r1
    first_alert_id = r1["triggeredAlertIds"][0]

    # 2. Replay same eventId -> idempotency dedupe
    r_dup = lambda_handler(eb_risk_event, None, table=mock_table, events_client=mock_events)
    assert r_dup["status"] == "duplicate", r_dup

    # 3. PlatformChanged -> supersedes first alert (-> EXPIRED) and emits AlertExpired + AlertTriggered
    eb_plat_event = {
        "id": "evt-plat-002",
        "detail-type": "PlatformChanged",
        "source": "catch-train",
        "time": "2026-12-18T07:21:00Z",
        "detail": {
            "journeyId": "jrn-demo-1",
            "trainNo": "12723",
            "stationCode": "SC",
            "previousPlatform": "1",
            "newPlatform": "6",
        },
    }
    r2 = lambda_handler(eb_plat_event, None, table=mock_table, events_client=mock_events)
    assert r2["status"] == "ok"
    assert r2["expiredAlertIds"] == [first_alert_id], r2
    assert len(r2["triggeredAlertIds"]) == 1
    second_alert_id = r2["triggeredAlertIds"][0]

    # 4. GET /api/v1/journeys/{id}/alerts
    get_resp = lambda_handler(
        {
            "rawPath": "/api/v1/journeys/jrn-demo-1/alerts",
            "pathParameters": {"id": "jrn-demo-1"},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert get_resp["statusCode"] == 200
    alerts_body = json.loads(get_resp["body"])
    assert alerts_body["meta"]["count"] == 2

    # 5. POST /api/v1/journeys/{id}/alerts/{aid}/ack -> ACKED + AlertAcknowledged
    ack_resp = lambda_handler(
        {
            "rawPath": f"/api/v1/journeys/jrn-demo-1/alerts/{second_alert_id}/ack",
            "pathParameters": {"id": "jrn-demo-1", "aid": second_alert_id},
            "headers": {"X-Session-Id": "sess-123"},
            "requestContext": {"http": {"method": "POST"}, "requestId": "req-ack-1"},
        },
        None,
        table=mock_table,
        events_client=mock_events,
    )
    assert ack_resp["statusCode"] == 200, ack_resp
    ack_body = json.loads(ack_resp["body"])
    assert ack_body["alert"]["state"] == "ACKED"

    published_types = [
        call.kwargs["Entries"][0]["DetailType"]
        for call in mock_events.put_events.call_args_list
    ]
    assert published_types == [
        "AlertTriggered",
        "AlertExpired",
        "AlertTriggered",
        "AlertAcknowledged",
    ], published_types

    print(
        f"ALERT_HANDLER_SMOKE_TEST_OK | alerts={alerts_body['meta']['count']} | "
        f"published={published_types}"
    )
