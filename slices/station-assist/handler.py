"""AWS Lambda handler for the station-assist slice.

Supports HTTP API Gateway v2 route:
- GET /api/v1/stations/{code}/layout
  - Reads cached pk=STATION#<CODE>, sk=LAYOUT from DynamoDB catch-train if present
  - Otherwise serves deterministic layout dataset for BZA or SC
  - Optionally computes transfer route when ?from=<nodeId>&to=<nodeId>&stepFree=true
    (or fromPlatform/toPlatform/mobilityAssistance) is provided

All DynamoDB keys are lowercase (pk, sk, gsi1pk, gsi1sk, ttl).
"""

from __future__ import annotations

import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

if __package__:
    from .domain import (
        DEFAULT_WALK_PACE_MPS,
        RouteNotFoundError,
        StationLayout,
        StationNotFoundError,
        find_shortest_transfer_route,
        get_station_layout,
        layout_from_dict,
    )
else:
    import domain as _domain

    DEFAULT_WALK_PACE_MPS = _domain.DEFAULT_WALK_PACE_MPS
    RouteNotFoundError = _domain.RouteNotFoundError
    StationLayout = _domain.StationLayout
    StationNotFoundError = _domain.StationNotFoundError
    find_shortest_transfer_route = _domain.find_shortest_transfer_route
    get_station_layout = _domain.get_station_layout
    layout_from_dict = _domain.layout_from_dict

from shared.schemas.dynamodb import PK, SK  # noqa: E402

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")

_dynamodb_resource: Any = None


def _get_table(table: Any = None) -> Any:
    global _dynamodb_resource
    if table is not None:
        return table
    if _dynamodb_resource is None:
        _dynamodb_resource = boto3.resource("dynamodb", region_name=AWS_REGION)
    return _dynamodb_resource.Table(TABLE_NAME)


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


def _extract_station_code(event: dict[str, Any]) -> str | None:
    path_params = event.get("pathParameters") or {}
    code = path_params.get("code") or path_params.get("stationCode")
    if code:
        return str(code).strip().upper()

    raw_path = str(event.get("rawPath") or event.get("path") or "")
    parts = [p for p in raw_path.split("/") if p]
    for idx, part in enumerate(parts):
        if part == "stations" and idx + 1 < len(parts):
            return parts[idx + 1].strip().upper()
    return None


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes"}


def _handle_get_station_layout(
    event: dict[str, Any],
    *,
    ddb_table: Any,
) -> dict[str, Any]:
    station_code = _extract_station_code(event)
    if not station_code:
        return _json_response(
            400, {"error": {"code": "BAD_REQUEST", "message": "Missing station code."}}
        )

    cached_item = ddb_table.get_item(
        Key={"pk": PK.station(station_code), "sk": SK.layout()}
    ).get("Item")

    layout: StationLayout
    source = "DYNAMODB_CACHE"
    if cached_item:
        clean_cached = _from_dynamodb_decimal(cached_item)
        if clean_cached.get("nodes") and clean_cached.get("edges"):
            layout = layout_from_dict(clean_cached)
        else:
            # Merge deterministic graph if cached item only had summary metadata
            try:
                layout = get_station_layout(station_code)
            except StationNotFoundError:
                layout = layout_from_dict(clean_cached)
    else:
        source = "DOMAIN_DATASET"
        try:
            layout = get_station_layout(station_code)
        except StationNotFoundError as exc:
            return _json_response(
                404, {"error": {"code": "STATION_NOT_FOUND", "message": str(exc)}}
            )

    qs = event.get("queryStringParameters") or {}
    from_node = qs.get("from") or qs.get("fromPlatform")
    to_node = qs.get("to") or qs.get("toPlatform")
    step_free = _parse_bool(qs.get("stepFree") or qs.get("mobilityAssistance"))
    pace_raw = qs.get("paceMps")
    pace_mps = float(pace_raw) if pace_raw else DEFAULT_WALK_PACE_MPS

    response_body: dict[str, Any] = {
        "layout": layout.to_dict(),
        "source": source,
    }

    if from_node and to_node:
        try:
            route = find_shortest_transfer_route(
                layout,
                str(from_node),
                str(to_node),
                step_free=step_free,
                pace_mps=pace_mps,
            )
            response_body["recommendedTransfer"] = route.to_dict()
        except (RouteNotFoundError, ValueError) as exc:
            return _json_response(
                400, {"error": {"code": "ROUTE_ERROR", "message": str(exc)}}
            )

    return _json_response(200, response_body)


def lambda_handler(
    event: dict[str, Any],
    context: Any = None,
    *,
    table: Any = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for GET /api/v1/stations/{code}/layout."""
    req_ctx = event.get("requestContext") or {}
    http_ctx = req_ctx.get("http") or {}
    method = str(
        http_ctx.get("method") or event.get("httpMethod") or "GET"
    ).upper()
    raw_path = str(event.get("rawPath") or event.get("path") or "")

    if method == "GET" and raw_path.endswith("/layout") and "/stations/" in raw_path:
        ddb_table = _get_table(table)
        return _handle_get_station_layout(event, ddb_table=ddb_table)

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

    sc_layout = get_station_layout("SC").to_dict()
    sc_layout.update(
        {
            "pk": "STATION#SC",
            "sk": "LAYOUT",
            "entityType": "STATION_LAYOUT",
        }
    )

    store: dict[tuple[str, str], dict[str, Any]] = {
        ("STATION#SC", "LAYOUT"): sc_layout,
    }
    mock_table = MagicMock()
    mock_table.get_item.side_effect = lambda Key: (
        {"Item": store[(Key["pk"], Key["sk"])]}
        if (Key["pk"], Key["sk"]) in store
        else {}
    )

    # 1. Domain fallback for BZA with step-free routing
    bza_resp = lambda_handler(
        {
            "rawPath": "/api/v1/stations/bza/layout",
            "pathParameters": {"code": "bza"},
            "queryStringParameters": {
                "from": "PF-1",
                "to": "PF-6",
                "stepFree": "true",
            },
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
    )
    assert bza_resp["statusCode"] == 200
    bza_body = json.loads(bza_resp["body"])
    assert bza_body["source"] == "DOMAIN_DATASET"
    assert bza_body["recommendedTransfer"]["stepFree"] is True
    assert "SUBWAY-SOUTH" in bza_body["recommendedTransfer"]["pathNodes"]

    # 2. Cached DynamoDB hit for SC
    sc_resp = lambda_handler(
        {
            "rawPath": "/api/v1/stations/SC/layout",
            "pathParameters": {"code": "SC"},
            "queryStringParameters": {"from": "1", "to": "8", "stepFree": "true"},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
    )
    assert sc_resp["statusCode"] == 200
    sc_body = json.loads(sc_resp["body"])
    assert sc_body["source"] == "DYNAMODB_CACHE"
    assert "CONCOURSE-SKY" in sc_body["recommendedTransfer"]["pathNodes"]

    # 3. Unknown station -> 404
    missing_resp = lambda_handler(
        {
            "rawPath": "/api/v1/stations/XYZ/layout",
            "pathParameters": {"code": "XYZ"},
            "requestContext": {"http": {"method": "GET"}},
        },
        None,
        table=mock_table,
    )
    assert missing_resp["statusCode"] == 404

    print(
        f"STATION_HANDLER_SMOKE_TEST_OK | BZA_path={bza_body['recommendedTransfer']['pathNodes']} | "
        f"SC_source={sc_body['source']}"
    )
