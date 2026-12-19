"""AWS Lambda handler for the escalation-orchestrator slice.

Supports two invocation modes:
1. AWS Step Functions task invocation:
   - action = "check_and_escalate"
   - action = "publish_tier2"
2. Direct EventBridge events on catch-train-bus:
   - AlertTriggered (records escalation timer in DynamoDB; escalates if past wait window)
   - AlertAcknowledged / AlertExpired (cancels pending escalation in DynamoDB)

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
        EscalationDecision,
        EscalationInput,
        compute_escalation_policy,
        evaluate_escalation,
        format_sns_notification,
        format_utc,
        parse_utc,
    )
else:
    import domain as _domain

    EscalationDecision = _domain.EscalationDecision
    EscalationInput = _domain.EscalationInput
    compute_escalation_policy = _domain.compute_escalation_policy
    evaluate_escalation = _domain.evaluate_escalation
    format_sns_notification = _domain.format_sns_notification
    format_utc = _domain.format_utc
    parse_utc = _domain.parse_utc

from shared.schemas.dynamodb import GSI1PK, GSI1SK, PK, SK  # noqa: E402
from shared.schemas.events import EVENT_SCHEMA_VERSION, EVENT_SOURCE  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
AWS_ACCOUNT_ID = os.environ.get("AWS_ACCOUNT_ID", "314832971893")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")
SNS_TOPIC_NAME = os.environ.get("SNS_TOPIC_NAME", "catch-train-tier2-alerts")
SNS_TOPIC_ARN = os.environ.get(
    "SNS_TOPIC_ARN",
    f"arn:aws:sns:{AWS_REGION}:{AWS_ACCOUNT_ID}:{SNS_TOPIC_NAME}",
)
DEMO_MODE_DEFAULT = os.environ.get("DEMO_MODE", "false").lower() in {"1", "true", "yes"}

SUPPORTED_EVENT_TYPES = frozenset(
    {
        "AlertTriggered",
        "AlertAcknowledged",
        "AlertExpired",
    }
)

ESCALATION_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days

_dynamodb_resource: Any = None
_events_client: Any = None
_sns_client: Any = None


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


def _get_sns_client(sns_client: Any = None) -> Any:
    global _sns_client
    if sns_client is not None:
        return sns_client
    if _sns_client is None:
        _sns_client = boto3.client("sns", region_name=AWS_REGION)
    return _sns_client


def _escalation_sk(alert_id: str) -> str:
    return f"ESCALATION#{alert_id}"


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


def _execute_tier2_escalation(
    *,
    ddb_table: Any,
    events_client: Any,
    sns_client: Any,
    journey_id: str,
    alert_id: str,
    risk_level: str,
    alert_title: str,
    alert_message: str,
    correlation_id: str,
    now_iso: str,
    ttl_epoch: int,
    connection_station_code: str | None = None,
    survival_percentage: float | None = None,
    target_channels: list[str] | None = None,
    reason: str = "unacknowledged_wait_window_elapsed",
    trigger_plan_b: bool = True,
) -> dict[str, Any]:
    """Persist ESCALATED state, publish SNS Tier-2 push, and emit AlertEscalated."""
    alert_key = {"pk": PK.journey(journey_id), "sk": SK.alert(alert_id)}
    existing_alert = ddb_table.get_item(Key=alert_key).get("Item") or {}
    clean_alert = _from_dynamodb_decimal(existing_alert)

    prev_level = int(clean_alert.get("escalationLevel", 0))
    new_level = max(2, prev_level + 1)

    if existing_alert:
        updated_alert = dict(clean_alert)
        updated_alert.update(
            {
                "gsi1pk": GSI1PK.alert_status("ESCALATED"),
                "status": "ESCALATED",
                "state": "ESCALATED",
                "escalationLevel": new_level,
                "escalatedAt": now_iso,
                "updatedAt": now_iso,
            }
        )
        ddb_table.put_item(Item=_to_dynamodb_decimal(updated_alert))

    esc_key = {"pk": PK.journey(journey_id), "sk": _escalation_sk(alert_id)}
    existing_esc = _from_dynamodb_decimal(
        ddb_table.get_item(Key=esc_key).get("Item") or {}
    )
    esc_item: dict[str, Any] = {
        "pk": PK.journey(journey_id),
        "sk": _escalation_sk(alert_id),
        "entityType": "ALERT",
        "createdAt": existing_esc.get("createdAt") or now_iso,
        "updatedAt": now_iso,
        "ttl": ttl_epoch,
        "journeyId": journey_id,
        "alertId": alert_id,
        "riskLevel": risk_level,
        "status": "ESCALATED",
        "escalationLevel": new_level,
        "escalatedAt": now_iso,
        "reason": reason,
    }
    ddb_table.put_item(Item=_to_dynamodb_decimal(esc_item))

    sns_payload = format_sns_notification(
        journey_id=journey_id,
        alert_id=alert_id,
        risk_level=risk_level,  # type: ignore[arg-type]
        title=alert_title,
        message=alert_message,
        escalated_at=now_iso,
        escalation_level=new_level,
        connection_station_code=connection_station_code,
        survival_percentage=survival_percentage,
    )

    sns_resp = sns_client.publish(
        TopicArn=SNS_TOPIC_ARN,
        Subject=sns_payload.subject,
        Message=sns_payload.default_message,
        MessageAttributes={
            "journeyId": {"DataType": "String", "StringValue": journey_id},
            "alertId": {"DataType": "String", "StringValue": alert_id},
            "riskLevel": {"DataType": "String", "StringValue": risk_level},
            "tier": {"DataType": "Number", "StringValue": "2"},
        },
    )

    channels = target_channels or (
        ["PUSH", "WS", "CIRCLE"] if risk_level == "MISSED" else ["PUSH", "WS"]
    )
    _publish_event(
        events_client,
        detail_type="AlertEscalated",
        journey_id=journey_id,
        correlation_id=correlation_id,
        occurred_at=now_iso,
        detail={
            "journeyId": journey_id,
            "alertId": alert_id,
            "previousEscalationLevel": prev_level,
            "newEscalationLevel": new_level,
            "escalatedAt": now_iso,
            "reason": reason,
            "targetChannels": channels,
            "triggerPlanB": trigger_plan_b,
            "snsMessageId": sns_resp.get("MessageId"),
        },
    )

    return {
        "status": "ESCALATED",
        "journeyId": journey_id,
        "alertId": alert_id,
        "escalationLevel": new_level,
        "snsTopicArn": SNS_TOPIC_ARN,
        "snsMessageId": sns_resp.get("MessageId"),
        "triggerPlanB": trigger_plan_b,
        "escalatedAt": now_iso,
    }


def _handle_step_functions_task(
    event: dict[str, Any],
    *,
    table: Any = None,
    events_client: Any = None,
    sns_client: Any = None,
) -> dict[str, Any]:
    action = str(event.get("action") or "")
    journey_id = str(event.get("journeyId") or "")
    alert_id = str(event.get("alertId") or "")
    if not journey_id or not alert_id:
        raise ValueError("Step Functions task input requires journeyId and alertId")

    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)
    sns = _get_sns_client(sns_client)

    now_dt = datetime.now(timezone.utc)
    now_iso = str(event.get("evaluatedAt") or format_utc(now_dt))
    ttl_epoch = int(parse_utc(now_iso).timestamp()) + ESCALATION_TTL_SECONDS
    correlation_id = str(event.get("correlationId") or uuid.uuid4())
    demo_mode = bool(event.get("demoMode", DEMO_MODE_DEFAULT))

    alert_item = _from_dynamodb_decimal(
        ddb_table.get_item(
            Key={"pk": PK.journey(journey_id), "sk": SK.alert(alert_id)}
        ).get("Item")
        or {}
    )
    esc_item = _from_dynamodb_decimal(
        ddb_table.get_item(
            Key={"pk": PK.journey(journey_id), "sk": _escalation_sk(alert_id)}
        ).get("Item")
        or {}
    )

    risk_level = str(
        event.get("riskLevel")
        or alert_item.get("riskLevel")
        or esc_item.get("riskLevel")
        or "HIGH_RISK"
    )
    alert_state = str(
        alert_item.get("state")
        or alert_item.get("status")
        or event.get("alertState")
        or "OPEN"
    )
    alert_title = str(
        event.get("title") or alert_item.get("title") or "Connection Risk Alert"
    )
    alert_message = str(
        event.get("message")
        or alert_item.get("message")
        or "Your connecting train is at risk due to delays."
    )
    triggered_at = str(
        event.get("triggeredAt")
        or alert_item.get("triggeredAt")
        or esc_item.get("triggeredAt")
        or now_iso
    )
    station_code = event.get("connectionStationCode") or alert_item.get(
        "connectionStationCode"
    )
    survival_pct = (
        float(event["survivalPercentage"])
        if event.get("survivalPercentage") is not None
        else (
            float(alert_item["survivalPercentage"])
            if alert_item.get("survivalPercentage") is not None
            else None
        )
    )

    if action == "check_and_escalate":
        decision = evaluate_escalation(
            EscalationInput(
                journey_id=journey_id,
                alert_id=alert_id,
                alert_state=alert_state,  # type: ignore[arg-type]
                risk_level=risk_level,  # type: ignore[arg-type]
                triggered_at=triggered_at,
                evaluated_at=now_iso,
                demo_mode=demo_mode,
                escalation_level=int(alert_item.get("escalationLevel", 0)),
                alert_title=alert_title,
                alert_message=alert_message,
                connection_station_code=station_code,
                survival_percentage=survival_pct,
                already_escalated_tier2=esc_item.get("status") == "ESCALATED",
            )
        )

        tracking_status = (
            "CANCELLED"
            if decision.should_cancel
            else ("READY_TO_ESCALATE" if decision.should_escalate_tier2 else "WAITING")
        )
        tracking_item: dict[str, Any] = {
            "pk": PK.journey(journey_id),
            "sk": _escalation_sk(alert_id),
            "entityType": "ALERT",
            "createdAt": esc_item.get("createdAt") or now_iso,
            "updatedAt": now_iso,
            "ttl": ttl_epoch,
            "journeyId": journey_id,
            "alertId": alert_id,
            "riskLevel": risk_level,
            "triggeredAt": triggered_at,
            "waitSeconds": decision.wait_seconds,
            "escalateAfterUtc": decision.escalate_after_utc,
            "status": tracking_status,
            "reason": decision.reason,
        }
        ddb_table.put_item(Item=_to_dynamodb_decimal(tracking_item))

        response: dict[str, Any] = {
            "action": decision.action,
            "reason": decision.reason,
            "journeyId": journey_id,
            "alertId": alert_id,
            "alertState": alert_state,
            "riskLevel": risk_level,
            "waitSeconds": decision.wait_seconds,
            "remainingWaitSeconds": decision.remaining_wait_seconds,
            "shouldCancel": decision.should_cancel,
            "shouldEscalate": decision.should_escalate_tier2,
            "shouldTriggerPlanB": decision.should_trigger_plan_b,
            "escalateAfterUtc": decision.escalate_after_utc,
            "targetChannels": decision.target_channels,
        }
        if decision.should_escalate_tier2 and bool(event.get("autoPublish", False)):
            pub_res = _execute_tier2_escalation(
                ddb_table=ddb_table,
                events_client=eb_client,
                sns_client=sns,
                journey_id=journey_id,
                alert_id=alert_id,
                risk_level=risk_level,
                alert_title=alert_title,
                alert_message=alert_message,
                correlation_id=correlation_id,
                now_iso=now_iso,
                ttl_epoch=ttl_epoch,
                connection_station_code=station_code,
                survival_percentage=survival_pct,
                target_channels=decision.target_channels,
                reason=decision.reason,
                trigger_plan_b=decision.should_trigger_plan_b,
            )
            response["escalationResult"] = pub_res
        return response

    if action == "publish_tier2":
        if alert_state in {"ACKED", "ACTED", "EXPIRED"}:
            return {
                "status": "CANCELLED",
                "reason": f"alert_already_{alert_state.lower()}",
                "journeyId": journey_id,
                "alertId": alert_id,
            }
        policy = compute_escalation_policy(risk_level, demo_mode=demo_mode)  # type: ignore[arg-type]
        return _execute_tier2_escalation(
            ddb_table=ddb_table,
            events_client=eb_client,
            sns_client=sns,
            journey_id=journey_id,
            alert_id=alert_id,
            risk_level=risk_level,
            alert_title=alert_title,
            alert_message=alert_message,
            correlation_id=correlation_id,
            now_iso=now_iso,
            ttl_epoch=ttl_epoch,
            connection_station_code=station_code,
            survival_percentage=survival_pct,
            reason=str(event.get("reason") or "step_functions_tier2_escalation"),
            trigger_plan_b=bool(event.get("shouldTriggerPlanB", policy.trigger_plan_b)),
        )

    raise ValueError(f"Unsupported Step Functions action: {action!r}")


def _unwrap_eventbridge(event: dict[str, Any]) -> tuple[str, dict[str, Any], str, str]:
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
        correlation_id = str(
            raw_detail.get("correlationId") or event.get("id") or uuid.uuid4()
        )
        occurred_at = str(
            raw_detail.get("occurredAt")
            or event.get("time")
            or format_utc(datetime.now(timezone.utc))
        )
        return detail_type, raw_detail["detail"], correlation_id, occurred_at

    correlation_id = str(
        event.get("correlationId")
        or raw_detail.get("correlationId")
        or event.get("id")
        or uuid.uuid4()
    )
    occurred_at = str(
        event.get("occurredAt")
        or event.get("time")
        or raw_detail.get("triggeredAt")
        or raw_detail.get("acknowledgedAt")
        or raw_detail.get("expiredAt")
        or format_utc(datetime.now(timezone.utc))
    )
    return detail_type, raw_detail, correlation_id, occurred_at


def _handle_eventbridge(
    event: dict[str, Any],
    *,
    table: Any = None,
    events_client: Any = None,
    sns_client: Any = None,
) -> dict[str, Any]:
    detail_type, detail, correlation_id, occurred_at = _unwrap_eventbridge(event)
    if detail_type not in SUPPORTED_EVENT_TYPES:
        return {
            "status": "ignored",
            "reason": f"Unsupported detailType: {detail_type}",
        }

    journey_id = str(detail.get("journeyId") or event.get("journeyId") or "")
    alert_id = str(detail.get("alertId") or "")
    if not journey_id or not alert_id:
        return {
            "status": "ignored",
            "reason": "Missing journeyId or alertId in event detail",
        }

    ddb_table = _get_table(table)
    eb_client = _get_events_client(events_client)
    sns = _get_sns_client(sns_client)

    now_iso = str(event.get("evaluatedAt") or occurred_at)
    ttl_epoch = int(parse_utc(now_iso).timestamp()) + ESCALATION_TTL_SECONDS
    esc_key = {"pk": PK.journey(journey_id), "sk": _escalation_sk(alert_id)}
    existing_esc = _from_dynamodb_decimal(
        ddb_table.get_item(Key=esc_key).get("Item") or {}
    )

    if detail_type in {"AlertAcknowledged", "AlertExpired"}:
        cancel_reason = (
            "alert_acknowledged" if detail_type == "AlertAcknowledged" else "alert_expired"
        )
        esc_item = {
            "pk": PK.journey(journey_id),
            "sk": _escalation_sk(alert_id),
            "entityType": "ALERT",
            "createdAt": existing_esc.get("createdAt") or now_iso,
            "updatedAt": now_iso,
            "ttl": ttl_epoch,
            "journeyId": journey_id,
            "alertId": alert_id,
            "status": "CANCELLED",
            "cancelledAt": now_iso,
            "reason": cancel_reason,
        }
        ddb_table.put_item(Item=_to_dynamodb_decimal(esc_item))
        return {
            "status": "CANCELLED",
            "detailType": detail_type,
            "journeyId": journey_id,
            "alertId": alert_id,
            "reason": cancel_reason,
        }

    # AlertTriggered
    metadata = detail.get("metadata") or {}
    risk_level = str(
        metadata.get("riskLevel")
        or detail.get("riskLevel")
        or ("MISSED" if detail.get("type") == "MISSED_CONNECTION" else "HIGH_RISK")
    )
    demo_mode = bool(metadata.get("demoMode", DEMO_MODE_DEFAULT))
    triggered_at = str(detail.get("triggeredAt") or occurred_at)
    alert_state = str(detail.get("state") or "OPEN")
    survival_pct = (
        float(metadata["survivalPercentage"])
        if metadata.get("survivalPercentage") is not None
        else None
    )
    station_code = metadata.get("connectionStationCode") or detail.get("stationCode")

    # Also check latest stored alert state in DynamoDB if present
    stored_alert = _from_dynamodb_decimal(
        ddb_table.get_item(
            Key={"pk": PK.journey(journey_id), "sk": SK.alert(alert_id)}
        ).get("Item")
        or {}
    )
    if stored_alert:
        alert_state = str(stored_alert.get("state") or stored_alert.get("status") or alert_state)

    decision = evaluate_escalation(
        EscalationInput(
            journey_id=journey_id,
            alert_id=alert_id,
            alert_state=alert_state,  # type: ignore[arg-type]
            risk_level=risk_level,  # type: ignore[arg-type]
            triggered_at=triggered_at,
            evaluated_at=now_iso,
            demo_mode=demo_mode,
            escalation_level=int(detail.get("escalationLevel", 0)),
            alert_title=str(detail.get("title") or "Connection Risk Alert"),
            alert_message=str(detail.get("message") or "Your train connection is at risk."),
            connection_station_code=station_code,
            survival_percentage=survival_pct,
            already_escalated_tier2=existing_esc.get("status") == "ESCALATED",
        )
    )

    if decision.should_escalate_tier2:
        return _execute_tier2_escalation(
            ddb_table=ddb_table,
            events_client=eb_client,
            sns_client=sns,
            journey_id=journey_id,
            alert_id=alert_id,
            risk_level=risk_level,
            alert_title=str(detail.get("title") or "Connection Risk Alert"),
            alert_message=str(detail.get("message") or "Your train connection is at risk."),
            correlation_id=correlation_id,
            now_iso=now_iso,
            ttl_epoch=ttl_epoch,
            connection_station_code=station_code,
            survival_percentage=survival_pct,
            target_channels=decision.target_channels,
            reason=decision.reason,
            trigger_plan_b=decision.should_trigger_plan_b,
        )

    esc_status = "CANCELLED" if decision.should_cancel else "PENDING"
    esc_item = {
        "pk": PK.journey(journey_id),
        "sk": _escalation_sk(alert_id),
        "entityType": "ALERT",
        "createdAt": existing_esc.get("createdAt") or now_iso,
        "updatedAt": now_iso,
        "ttl": ttl_epoch,
        "journeyId": journey_id,
        "alertId": alert_id,
        "riskLevel": risk_level,
        "triggeredAt": triggered_at,
        "waitSeconds": decision.wait_seconds,
        "escalateAfterUtc": decision.escalate_after_utc,
        "status": esc_status,
        "reason": decision.reason,
    }
    ddb_table.put_item(Item=_to_dynamodb_decimal(esc_item))
    return {
        "status": esc_status,
        "action": decision.action,
        "journeyId": journey_id,
        "alertId": alert_id,
        "waitSeconds": decision.wait_seconds,
        "escalateAfterUtc": decision.escalate_after_utc,
    }


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    events_client: Any = None,
    sns_client: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for Step Functions tasks and EventBridge events."""
    if event.get("action") in {"check_and_escalate", "publish_tier2"}:
        return _handle_step_functions_task(
            event,
            table=table,
            events_client=events_client,
            sns_client=sns_client,
        )

    return _handle_eventbridge(
        event,
        table=table,
        events_client=events_client,
        sns_client=sns_client,
    )


if __name__ == "__main__":
    from unittest.mock import MagicMock

    store: dict[tuple[str, str], dict[str, Any]] = {
        ("JOURNEY#jrn-demo-1", "ALERT#alt-1"): {
            "pk": "JOURNEY#jrn-demo-1",
            "sk": "ALERT#alt-1",
            "gsi1pk": "ALERT_STATUS#OPEN",
            "gsi1sk": "TRIGGERED#2026-12-18T07:00:00Z#ALERT#alt-1",
            "entityType": "ALERT",
            "journeyId": "jrn-demo-1",
            "alertId": "alt-1",
            "riskLevel": "CRITICAL",
            "survivalPercentage": Decimal("24.0"),
            "state": "OPEN",
            "status": "OPEN",
            "escalationLevel": 0,
            "title": "Connection Risk: CRITICAL",
            "message": "Train 12723 delayed 28 min. Survival at SC is 24%.",
            "triggeredAt": "2026-12-18T07:00:00Z",
        },
        ("JOURNEY#jrn-demo-1", "ALERT#alt-acked"): {
            "pk": "JOURNEY#jrn-demo-1",
            "sk": "ALERT#alt-acked",
            "entityType": "ALERT",
            "journeyId": "jrn-demo-1",
            "alertId": "alt-acked",
            "riskLevel": "HIGH_RISK",
            "state": "ACKED",
            "status": "ACKED",
            "escalationLevel": 0,
            "title": "Connection Risk: HIGH_RISK",
            "message": "Delay at SC.",
            "triggeredAt": "2026-12-18T07:00:00Z",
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

    mock_sns = MagicMock()
    mock_sns.publish.return_value = {"MessageId": "sns-msg-001"}

    # 1. Step Functions check_and_escalate before 30s -> WAIT
    sfn_wait = lambda_handler(
        {
            "action": "check_and_escalate",
            "journeyId": "jrn-demo-1",
            "alertId": "alt-1",
            "evaluatedAt": "2026-12-18T07:00:15Z",
        },
        None,
        table=mock_table,
        events_client=mock_events,
        sns_client=mock_sns,
    )
    assert sfn_wait["action"] == "WAIT" and sfn_wait["waitSeconds"] == 30, sfn_wait

    # 2. Step Functions check_and_escalate after 30s -> ESCALATE_TIER2
    sfn_esc = lambda_handler(
        {
            "action": "check_and_escalate",
            "journeyId": "jrn-demo-1",
            "alertId": "alt-1",
            "evaluatedAt": "2026-12-18T07:00:35Z",
        },
        None,
        table=mock_table,
        events_client=mock_events,
        sns_client=mock_sns,
    )
    assert sfn_esc["action"] == "ESCALATE_TIER2" and sfn_esc["shouldEscalate"] is True

    # 3. Step Functions publish_tier2 -> SNS publish + AlertEscalated + DynamoDB ESCALATED
    sfn_pub = lambda_handler(
        {
            "action": "publish_tier2",
            "journeyId": "jrn-demo-1",
            "alertId": "alt-1",
            "evaluatedAt": "2026-12-18T07:00:36Z",
        },
        None,
        table=mock_table,
        events_client=mock_events,
        sns_client=mock_sns,
    )
    assert sfn_pub["status"] == "ESCALATED"
    assert store[("JOURNEY#jrn-demo-1", "ALERT#alt-1")]["state"] == "ESCALATED"
    assert mock_sns.publish.call_count == 1
    assert mock_events.put_events.call_count == 1

    # 4. Step Functions check_and_escalate on ACKED alert -> CANCEL
    sfn_cancel = lambda_handler(
        {
            "action": "check_and_escalate",
            "journeyId": "jrn-demo-1",
            "alertId": "alt-acked",
            "evaluatedAt": "2026-12-18T07:05:00Z",
        },
        None,
        table=mock_table,
        events_client=mock_events,
        sns_client=mock_sns,
    )
    assert sfn_cancel["action"] == "CANCEL" and sfn_cancel["shouldCancel"] is True

    # 5. EventBridge AlertTriggered past wait window + AlertAcknowledged cancel
    eb_res = lambda_handler(
        {
            "detail-type": "AlertTriggered",
            "evaluatedAt": "2026-12-18T07:05:00Z",
            "detail": {
                "journeyId": "jrn-demo-1",
                "alertId": "alt-eb-2",
                "type": "CONNECTION_RISK",
                "title": "Connection Risk: HIGH_RISK",
                "message": "Buffer down to 4 min.",
                "triggeredAt": "2026-12-18T07:02:00Z",
                "metadata": {"riskLevel": "HIGH_RISK", "survivalPercentage": 41.0},
            },
        },
        None,
        table=mock_table,
        events_client=mock_events,
        sns_client=mock_sns,
    )
    assert eb_res["status"] == "ESCALATED"
    assert mock_sns.publish.call_count == 2

    eb_ack = lambda_handler(
        {
            "detail-type": "AlertAcknowledged",
            "detail": {
                "journeyId": "jrn-demo-1",
                "alertId": "alt-eb-3",
                "acknowledgedAt": "2026-12-18T07:06:00Z",
            },
        },
        None,
        table=mock_table,
        events_client=mock_events,
        sns_client=mock_sns,
    )
    assert eb_ack["status"] == "CANCELLED"

    print(
        f"ESCALATION_HANDLER_SMOKE_TEST_OK | sfn_wait={sfn_wait['action']} | "
        f"sfn_pub={sfn_pub['status']} | sfn_cancel={sfn_cancel['action']} | "
        f"eb_escalated={eb_res['status']} | sns_calls={mock_sns.publish.call_count}"
    )
