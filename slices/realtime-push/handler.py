"""AWS Lambda handler for the realtime-push slice.

Supports two invocation paths in lambda_handler(event, context):
1. API Gateway v2 WebSocket routes ($connect, $disconnect, $default):
   - $connect: store pk=JOURNEY#<jrn>, sk=CONN#<connId>,
     gsi1pk=CONN#<connId>, gsi1sk=JOURNEY#<jrn> (6h TTL)
   - $disconnect: look up via GSI1 (CONN#<connId>) and delete the connection record
   - $default: handle ping (PONG), subscribe (update journey subscription),
     and unsubscribe
2. EventBridge triggers on catch-train-bus:
   ConnectionRiskEvaluated, AlertTriggered, AlertEscalated, PlanBGenerated
   - Query all CONN# items under pk=JOURNEY#<jrn>
   - Broadcast formatted JSON via apigatewaymanagementapi.post_to_connection
   - Automatically delete stale connections on HTTP 410 / GoneException

All DynamoDB keys are lowercase (pk, sk, gsi1pk, gsi1sk, ttl).
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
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
        CONNECTION_TTL_SECONDS,
        SUPPORTED_EVENTBRIDGE_TYPES,
        ClientActionParseError,
        DeliveryOutcome,
        build_error_message,
        build_pong_message,
        build_subscribed_message,
        filter_stale_connections,
        format_utc,
        is_stale_connection_error,
        map_eventbridge_to_ws_message,
        parse_client_action,
    )
else:
    import domain as _domain

    CONNECTION_TTL_SECONDS = _domain.CONNECTION_TTL_SECONDS
    SUPPORTED_EVENTBRIDGE_TYPES = _domain.SUPPORTED_EVENTBRIDGE_TYPES
    ClientActionParseError = _domain.ClientActionParseError
    DeliveryOutcome = _domain.DeliveryOutcome
    build_error_message = _domain.build_error_message
    build_pong_message = _domain.build_pong_message
    build_subscribed_message = _domain.build_subscribed_message
    filter_stale_connections = _domain.filter_stale_connections
    format_utc = _domain.format_utc
    is_stale_connection_error = _domain.is_stale_connection_error
    map_eventbridge_to_ws_message = _domain.map_eventbridge_to_ws_message
    parse_client_action = _domain.parse_client_action

from shared.schemas.dynamodb import GSI1PK, GSI1SK, PK, SK  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
WEBSOCKET_ENDPOINT = os.environ.get("WEBSOCKET_ENDPOINT", "")

_dynamodb_resource: Any = None
_apigw_clients: dict[str, Any] = {}


def _get_table(table: Any = None) -> Any:
    global _dynamodb_resource
    if table is not None:
        return table
    if _dynamodb_resource is None:
        _dynamodb_resource = boto3.resource("dynamodb", region_name=AWS_REGION)
    return _dynamodb_resource.Table(TABLE_NAME)


def _resolve_ws_endpoint(event: dict[str, Any] | None = None) -> str:
    if WEBSOCKET_ENDPOINT:
        return WEBSOCKET_ENDPOINT
    if event:
        req_ctx = event.get("requestContext") or {}
        domain_name = req_ctx.get("domainName")
        stage = req_ctx.get("stage")
        if domain_name and stage:
            return f"https://{domain_name}/{stage}"
    return ""


def _get_apigw_client(
    apigw_client: Any = None,
    event: dict[str, Any] | None = None,
) -> Any:
    if apigw_client is not None:
        return apigw_client
    endpoint = _resolve_ws_endpoint(event)
    if not endpoint:
        return None
    if endpoint not in _apigw_clients:
        _apigw_clients[endpoint] = boto3.client(
            "apigatewaymanagementapi",
            endpoint_url=endpoint,
            region_name=AWS_REGION,
        )
    return _apigw_clients[endpoint]


def _from_dynamodb_decimal(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _from_dynamodb_decimal(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamodb_decimal(v) for v in value]
    return value


def _ws_response(status_code: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(_from_dynamodb_decimal(body or {})),
    }


def _is_websocket_event(event: dict[str, Any]) -> bool:
    req_ctx = event.get("requestContext")
    if isinstance(req_ctx, dict) and (
        "routeKey" in req_ctx or "connectionId" in req_ctx
    ):
        return True
    return False


def _save_connection(
    ddb_table: Any,
    *,
    journey_id: str,
    conn_id: str,
    now_dt: datetime,
    user_id: str | None = None,
    share_token: str | None = None,
    heartbeat_only: bool = False,
) -> dict[str, Any]:
    now_iso = format_utc(now_dt)
    ttl_epoch = int(now_dt.timestamp()) + CONNECTION_TTL_SECONDS
    item: dict[str, Any] = {
        "pk": PK.journey(journey_id),
        "sk": SK.conn(conn_id),
        "gsi1pk": GSI1PK.conn(conn_id),
        "gsi1sk": GSI1SK.journey(journey_id),
        "entityType": "WEBSOCKET_CONN",
        "createdAt": now_iso,
        "updatedAt": now_iso,
        "ttl": ttl_epoch,
        "journeyId": journey_id,
        "connId": conn_id,
        "connectedAt": now_iso,
        "lastHeartbeatAt": now_iso,
    }
    if heartbeat_only:
        item["lastHeartbeatAt"] = now_iso
    if user_id:
        item["userId"] = user_id
    if share_token:
        item["shareToken"] = share_token

    ddb_table.put_item(Item=item)
    return item


def _lookup_connections_by_conn_id(ddb_table: Any, conn_id: str) -> list[dict[str, Any]]:
    resp = ddb_table.query(
        IndexName="GSI1",
        KeyConditionExpression=Key("gsi1pk").eq(GSI1PK.conn(conn_id)),
    )
    return list(resp.get("Items") or [])


def _delete_connection_records(
    ddb_table: Any,
    records: list[dict[str, Any]],
) -> int:
    deleted = 0
    for rec in records:
        pk = rec.get("pk")
        sk = rec.get("sk")
        if pk and sk:
            ddb_table.delete_item(Key={"pk": pk, "sk": sk})
            deleted += 1
    return deleted


def _post_to_connection(
    apigw_client: Any,
    ddb_table: Any,
    *,
    conn_id: str,
    pk: str,
    sk: str,
    payload: dict[str, Any],
) -> DeliveryOutcome:
    if apigw_client is None:
        return DeliveryOutcome(
            conn_id=conn_id,
            pk=pk,
            sk=sk,
            delivered=False,
            stale=False,
            error="WEBSOCKET_ENDPOINT not configured",
        )

    encoded = json.dumps(_from_dynamodb_decimal(payload)).encode("utf-8")
    try:
        apigw_client.post_to_connection(ConnectionId=conn_id, Data=encoded)
        return DeliveryOutcome(
            conn_id=conn_id,
            pk=pk,
            sk=sk,
            delivered=True,
            stale=False,
        )
    except Exception as exc:
        stale = is_stale_connection_error(exc)
        if stale and pk and sk:
            ddb_table.delete_item(Key={"pk": pk, "sk": sk})
        return DeliveryOutcome(
            conn_id=conn_id,
            pk=pk,
            sk=sk,
            delivered=False,
            stale=stale,
            error=str(exc),
        )


def _handle_ws_connect(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    req_ctx = event.get("requestContext") or {}
    conn_id = str(req_ctx.get("connectionId") or "")
    if not conn_id:
        return _ws_response(400, {"error": "Missing connectionId"})

    qs = event.get("queryStringParameters") or {}
    headers = {
        str(k).lower(): str(v)
        for k, v in (event.get("headers") or {}).items()
        if v is not None
    }
    journey_id = str(qs.get("journeyId") or "unassigned")
    share_token = str(qs["shareToken"]) if qs.get("shareToken") else None
    user_id = headers.get("x-session-id")

    now_dt = datetime.now(timezone.utc)
    item = _save_connection(
        ddb_table,
        journey_id=journey_id,
        conn_id=conn_id,
        now_dt=now_dt,
        user_id=user_id,
        share_token=share_token,
    )
    return _ws_response(
        200,
        {
            "connected": True,
            "connId": conn_id,
            "journeyId": journey_id,
            "ttl": item["ttl"],
        },
    )


def _handle_ws_disconnect(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    req_ctx = event.get("requestContext") or {}
    conn_id = str(req_ctx.get("connectionId") or "")
    if not conn_id:
        return _ws_response(400, {"error": "Missing connectionId"})

    records = _lookup_connections_by_conn_id(ddb_table, conn_id)
    deleted = _delete_connection_records(ddb_table, records)
    return _ws_response(
        200,
        {
            "disconnected": True,
            "connId": conn_id,
            "deletedCount": deleted,
        },
    )


def _handle_ws_default(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    apigw_client: Any,
) -> dict[str, Any]:
    req_ctx = event.get("requestContext") or {}
    conn_id = str(req_ctx.get("connectionId") or "")
    if not conn_id:
        return _ws_response(400, {"error": "Missing connectionId"})

    now_dt = datetime.now(timezone.utc)
    now_iso = format_utc(now_dt)

    try:
        parsed = parse_client_action(event.get("body"))
    except ClientActionParseError as err:
        err_msg = build_error_message(err.code, err.message, timestamp=now_iso)
        if apigw_client is not None:
            _post_to_connection(
                apigw_client,
                ddb_table,
                conn_id=conn_id,
                pk="",
                sk="",
                payload=err_msg,
            )
        return _ws_response(400, err_msg)

    existing_records = _lookup_connections_by_conn_id(ddb_table, conn_id)
    current_journey_id = (
        str(existing_records[0].get("journeyId"))
        if existing_records and existing_records[0].get("journeyId")
        else ""
    )

    if parsed.action == "ping":
        target_journey = parsed.journey_id or current_journey_id
        # Refresh 6h TTL if subscribed
        if existing_records:
            for rec in existing_records:
                jid = str(rec.get("journeyId") or target_journey or "unassigned")
                _save_connection(
                    ddb_table,
                    journey_id=jid,
                    conn_id=conn_id,
                    now_dt=now_dt,
                    user_id=rec.get("userId"),
                    share_token=rec.get("shareToken"),
                    heartbeat_only=True,
                )
        pong_msg = build_pong_message(target_journey, server_time=now_iso)
        if apigw_client is not None:
            pk = existing_records[0]["pk"] if existing_records else ""
            sk = existing_records[0]["sk"] if existing_records else ""
            _post_to_connection(
                apigw_client,
                ddb_table,
                conn_id=conn_id,
                pk=pk,
                sk=sk,
                payload=pong_msg,
            )
        return _ws_response(200, pong_msg)

    if parsed.action == "subscribe":
        new_journey_id = parsed.journey_id or ""
        stale_subscriptions = [
            rec for rec in existing_records if rec.get("journeyId") != new_journey_id
        ]
        _delete_connection_records(ddb_table, stale_subscriptions)

        _save_connection(
            ddb_table,
            journey_id=new_journey_id,
            conn_id=conn_id,
            now_dt=now_dt,
            share_token=parsed.share_token,
        )
        sub_msg = build_subscribed_message(
            new_journey_id,
            conn_id,
            timestamp=now_iso,
        )
        if apigw_client is not None:
            _post_to_connection(
                apigw_client,
                ddb_table,
                conn_id=conn_id,
                pk=PK.journey(new_journey_id),
                sk=SK.conn(conn_id),
                payload=sub_msg,
            )
        return _ws_response(200, sub_msg)

    # unsubscribe
    if parsed.journey_id:
        to_delete = [
            rec for rec in existing_records if rec.get("journeyId") == parsed.journey_id
        ]
    else:
        to_delete = existing_records
    deleted = _delete_connection_records(ddb_table, to_delete)
    return _ws_response(
        200,
        {
            "unsubscribed": True,
            "connId": conn_id,
            "journeyId": parsed.journey_id or current_journey_id,
            "deletedCount": deleted,
        },
    )


def _unwrap_eventbridge(event: dict[str, Any]) -> tuple[str, dict[str, Any], str, str, str]:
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
        inner = raw_detail["detail"]
        journey_id = str(
            raw_detail.get("journeyId")
            or inner.get("journeyId")
            or event.get("journeyId")
            or ""
        )
        correlation_id = str(
            raw_detail.get("correlationId") or event.get("id") or ""
        )
        occurred_at = str(
            raw_detail.get("occurredAt") or event.get("time") or format_utc()
        )
        return detail_type, inner, journey_id, correlation_id, occurred_at

    journey_id = str(
        raw_detail.get("journeyId") or event.get("journeyId") or ""
    )
    correlation_id = str(
        event.get("correlationId")
        or raw_detail.get("correlationId")
        or event.get("id")
        or ""
    )
    occurred_at = str(
        event.get("occurredAt")
        or event.get("time")
        or raw_detail.get("evaluatedAt")
        or raw_detail.get("triggeredAt")
        or raw_detail.get("escalatedAt")
        or raw_detail.get("generatedAt")
        or format_utc()
    )
    return detail_type, raw_detail, journey_id, correlation_id, occurred_at


def _handle_eventbridge(
    event: dict[str, Any],
    *,
    ddb_table: Any,
    apigw_client: Any,
) -> dict[str, Any]:
    detail_type, detail, journey_id, correlation_id, occurred_at = _unwrap_eventbridge(
        event
    )
    if detail_type not in SUPPORTED_EVENTBRIDGE_TYPES:
        return {
            "status": "ignored",
            "reason": f"Unsupported detailType: {detail_type}",
        }
    if not journey_id:
        return {
            "status": "ignored",
            "reason": "Missing journeyId in EventBridge event",
        }

    ws_message = map_eventbridge_to_ws_message(
        detail_type=detail_type,
        journey_id=journey_id,
        detail=detail,
        occurred_at=occurred_at,
        correlation_id=correlation_id or None,
    )
    if ws_message is None:
        return {
            "status": "ignored",
            "reason": f"No WebSocket mapping for {detail_type}",
        }

    resp = ddb_table.query(
        KeyConditionExpression=Key("pk").eq(PK.journey(journey_id))
        & Key("sk").begins_with("CONN#"),
    )
    connections = list(resp.get("Items") or [])

    outcomes: list[DeliveryOutcome] = []
    for item in connections:
        conn_id = str(item.get("connId") or "")
        pk = str(item.get("pk") or PK.journey(journey_id))
        sk = str(item.get("sk") or SK.conn(conn_id))
        if not conn_id:
            continue
        outcomes.append(
            _post_to_connection(
                apigw_client,
                ddb_table,
                conn_id=conn_id,
                pk=pk,
                sk=sk,
                payload=ws_message,
            )
        )

    stale = filter_stale_connections(outcomes)
    delivered_count = sum(1 for o in outcomes if o.delivered)

    return {
        "status": "ok",
        "detailType": detail_type,
        "wsType": ws_message["type"],
        "journeyId": journey_id,
        "connectionCount": len(connections),
        "deliveredCount": delivered_count,
        "staleDeletedCount": len(stale),
    }


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
    apigw_client: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for API Gateway v2 WebSocket and EventBridge triggers."""
    ddb_table = _get_table(table)

    if _is_websocket_event(event):
        req_ctx = event.get("requestContext") or {}
        route_key = str(req_ctx.get("routeKey") or "")
        gw_client = _get_apigw_client(apigw_client, event)

        if route_key == "$connect":
            return _handle_ws_connect(event, ddb_table=ddb_table)
        if route_key == "$disconnect":
            return _handle_ws_disconnect(event, ddb_table=ddb_table)
        if route_key == "$default":
            return _handle_ws_default(
                event, ddb_table=ddb_table, apigw_client=gw_client
            )
        return _ws_response(404, {"error": f"Unknown WebSocket routeKey: {route_key}"})

    gw_client = _get_apigw_client(apigw_client, event)
    return _handle_eventbridge(event, ddb_table=ddb_table, apigw_client=gw_client)


if __name__ == "__main__":
    from unittest.mock import MagicMock

    store: dict[tuple[str, str], dict[str, Any]] = {}

    mock_table = MagicMock()

    def _mock_put_item(Item: dict[str, Any]) -> dict[str, Any]:
        store[(Item["pk"], Item["sk"])] = Item
        return {}

    def _mock_delete_item(Key: dict[str, str]) -> dict[str, Any]:
        store.pop((Key["pk"], Key["sk"]), None)
        return {}

    def _mock_query(**kwargs: Any) -> dict[str, Any]:
        if kwargs.get("IndexName") == "GSI1":
            # Return items matching the last connId queried in tests via gsi1pk
            # Inspect store items by matching gsi1pk present across known connections
            expr = kwargs.get("KeyConditionExpression")
            # Extract expected value from boto3 KeyConditionExpression tree when available
            target_val = getattr(expr, "_values", [None, None])[1]
            items = [
                v for v in store.values() if v.get("gsi1pk") == target_val
            ]
            return {"Items": items}
        expr = kwargs.get("KeyConditionExpression")
        # Composite AND expression: (pk == ...) & (sk.begins_with(...))
        vals = getattr(expr, "_values", [])
        pk_val = getattr(vals[0], "_values", [None, None])[1] if len(vals) >= 1 else None
        sk_prefix = getattr(vals[1], "_values", [None, None])[1] if len(vals) >= 2 else ""
        items = [
            v
            for (pk, sk), v in store.items()
            if pk == pk_val and sk.startswith(sk_prefix)
        ]
        return {"Items": items}

    mock_table.put_item.side_effect = _mock_put_item
    mock_table.delete_item.side_effect = _mock_delete_item
    mock_table.query.side_effect = _mock_query

    class GoneException(Exception):
        pass

    mock_apigw = MagicMock()

    def _mock_post(ConnectionId: str, Data: bytes) -> dict[str, Any]:
        if ConnectionId == "conn-stale":
            raise GoneException("Connection is gone (410)")
        return {}

    mock_apigw.post_to_connection.side_effect = _mock_post

    # 1. $connect two connections (one active, one will become stale)
    for cid in ("conn-active", "conn-stale"):
        res = lambda_handler(
            {
                "requestContext": {
                    "routeKey": "$connect",
                    "connectionId": cid,
                    "domainName": "ws.catch-train.local",
                    "stage": "v1",
                },
                "queryStringParameters": {"journeyId": "jrn-demo-1"},
            },
            None,
            table=mock_table,
            apigw_client=mock_apigw,
        )
        assert res["statusCode"] == 200
    assert ("JOURNEY#jrn-demo-1", "CONN#conn-active") in store
    assert store[("JOURNEY#jrn-demo-1", "CONN#conn-active")]["gsi1pk"] == "CONN#conn-active"

    # 2. $default ping -> PONG
    pong_res = lambda_handler(
        {
            "requestContext": {"routeKey": "$default", "connectionId": "conn-active"},
            "body": json.dumps({"action": "ping"}),
        },
        None,
        table=mock_table,
        apigw_client=mock_apigw,
    )
    assert pong_res["statusCode"] == 200
    assert json.loads(pong_res["body"])["type"] == "PONG"

    # 3. $default subscribe -> moves conn-active to jrn-demo-2, then back to jrn-demo-1
    sub_res = lambda_handler(
        {
            "requestContext": {"routeKey": "$default", "connectionId": "conn-active"},
            "body": json.dumps({"action": "subscribe", "journeyId": "jrn-demo-2"}),
        },
        None,
        table=mock_table,
        apigw_client=mock_apigw,
    )
    assert sub_res["statusCode"] == 200
    assert ("JOURNEY#jrn-demo-1", "CONN#conn-active") not in store
    assert ("JOURNEY#jrn-demo-2", "CONN#conn-active") in store

    lambda_handler(
        {
            "requestContext": {"routeKey": "$default", "connectionId": "conn-active"},
            "body": json.dumps({"action": "subscribe", "journeyId": "jrn-demo-1"}),
        },
        None,
        table=mock_table,
        apigw_client=mock_apigw,
    )

    # 4. EventBridge ConnectionRiskEvaluated -> delivers to conn-active & deletes conn-stale (410)
    eb_res = lambda_handler(
        {
            "id": "evt-risk-ws-1",
            "detail-type": "ConnectionRiskEvaluated",
            "time": "2026-12-18T08:05:00Z",
            "detail": {
                "journeyId": "jrn-demo-1",
                "overallRiskLevel": "HIGH_RISK",
                "survivalProbability": 0.45,
            },
        },
        None,
        table=mock_table,
        apigw_client=mock_apigw,
    )
    assert eb_res["status"] == "ok"
    assert eb_res["wsType"] == "RISK_UPDATED"
    assert eb_res["deliveredCount"] == 1
    assert eb_res["staleDeletedCount"] == 1
    assert ("JOURNEY#jrn-demo-1", "CONN#conn-stale") not in store

    # 5. $disconnect conn-active -> deletes via GSI1 lookup
    disc_res = lambda_handler(
        {
            "requestContext": {"routeKey": "$disconnect", "connectionId": "conn-active"},
        },
        None,
        table=mock_table,
        apigw_client=mock_apigw,
    )
    assert disc_res["statusCode"] == 200
    assert json.loads(disc_res["body"])["deletedCount"] == 1
    assert len(store) == 0

    print(
        f"REALTIME_HANDLER_SMOKE_TEST_OK | wsType={eb_res['wsType']} | "
        f"delivered={eb_res['deliveredCount']} | staleDeleted={eb_res['staleDeletedCount']}"
    )
