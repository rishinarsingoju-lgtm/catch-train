"""Idempotent boto3 AWS deployment script for catch-train (ap-southeast-2).

Zero SAM CLI / S3 bucket creation required (complies with sandbox SCP p-rvck436y).
Targets already-provisioned AWS resources:
- DynamoDB Table: catch-train
- EventBridge Custom Bus: catch-train-bus
- SNS Topic: catch-train-tier2-alerts
- HTTP API Gateway v2: ugi06kiii8 (stage: v1)

Packages each slice in slices/<slice>/ + shared/ into build/<slice>.zip,
creates/updates the 10 Python 3.12 Lambda functions (handler.lambda_handler),
attaches EventBridge rules on catch-train-bus, wires HTTP API Gateway routes
with CORS '*', and runs a live smoke test against /api/v1/health.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import boto3
from botocore.exceptions import ClientError

REPO_ROOT = Path(__file__).resolve().parents[1]
SLICES_DIR = REPO_ROOT / "slices"
SHARED_DIR = REPO_ROOT / "shared"
BUILD_DIR = REPO_ROOT / "build"

AWS_REGION = os.environ.get("AWS_REGION", "ap-southeast-2")
TABLE_NAME = os.environ.get("TABLE_NAME", "catch-train")
EVENT_BUS_NAME = os.environ.get("EVENT_BUS_NAME", "catch-train-bus")
SNS_TOPIC_NAME = os.environ.get("SNS_TOPIC_NAME", "catch-train-tier2-alerts")
HTTP_API_ID = os.environ.get("HTTP_API_ID", "ugi06kiii8")
HTTP_STAGE_NAME = os.environ.get("HTTP_STAGE_NAME", "v1")
LAMBDA_ROLE_NAME = os.environ.get("LAMBDA_ROLE_NAME", "catch-train-lambda-role")
LAMBDA_ROLE_ARN = os.environ.get("LAMBDA_ROLE_ARN", "")
LAMBDA_RUNTIME = "python3.12"
LAMBDA_HANDLER = "handler.lambda_handler"
LAMBDA_TIMEOUT = 30
LAMBDA_MEMORY_MB = 256


@dataclass(frozen=True, slots=True)
class SliceSpec:
    slice_name: str
    function_name: str
    http_routes: tuple[str, ...] = ()
    event_detail_types: tuple[str, ...] = ()


SLICE_SPECS: tuple[SliceSpec, ...] = (
    SliceSpec(
        slice_name="journey-manager",
        function_name="catch-train-journey-manager",
        http_routes=(
            "POST /api/v1/journeys",
            "GET /api/v1/journeys",
            "GET /api/v1/journeys/{id}",
            "POST /api/v1/journeys/{id}/complete",
            "PATCH /api/v1/users/me/preferences",
        ),
        event_detail_types=(
            "ConnectionRiskEvaluated",
            "AlertEscalated",
            "BookingConfirmed",
        ),
    ),
    SliceSpec(
        slice_name="telemetry-ingest",
        function_name="catch-train-telemetry-ingest",
        http_routes=(
            "GET /api/v1/trains/{no}/status",
            "POST /api/v1/telemetry/gps",
        ),
    ),
    SliceSpec(
        slice_name="connection-risk",
        function_name="catch-train-connection-risk",
        http_routes=("GET /api/v1/journeys/{id}/risk",),
        event_detail_types=(
            "JourneyCreated",
            "TelemetryIngested",
            "WeatherRiskChanged",
            "CongestionChanged",
            "DataStale",
        ),
    ),
    SliceSpec(
        slice_name="alert-lifecycle",
        function_name="catch-train-alert-lifecycle",
        http_routes=(
            "GET /api/v1/journeys/{id}/alerts",
            "POST /api/v1/journeys/{id}/alerts/{aid}/ack",
            "POST /api/v1/alerts/{id}/ack",
        ),
        event_detail_types=(
            "ConnectionRiskEvaluated",
            "PlatformChanged",
            "DisruptionDetected",
            "TrainRescheduled",
        ),
    ),
    SliceSpec(
        slice_name="escalation-orchestrator",
        function_name="catch-train-escalation-orchestrator",
        event_detail_types=(
            "AlertTriggered",
            "AlertAcknowledged",
            "AlertExpired",
        ),
    ),
    SliceSpec(
        slice_name="recovery-planner",
        function_name="catch-train-recovery-planner",
        http_routes=(
            "GET /api/v1/journeys/{id}/alternatives",
            "POST /api/v1/journeys/{id}/alternatives/select",
            "POST /api/v1/journeys/{id}/alternatives/{pid}/confirm",
            "POST /api/v1/journeys/{id}/plan-b",
            "POST /api/v1/journeys/{id}/plan-b/confirm",
        ),
        event_detail_types=(
            "PlanBTriggerRequested",
            "AlertEscalated",
            "ConnectionRiskEvaluated",
        ),
    ),
    SliceSpec(
        slice_name="realtime-push",
        function_name="catch-train-realtime-push",
        event_detail_types=(
            "ConnectionRiskEvaluated",
            "AlertTriggered",
            "AlertEscalated",
            "BookingConfirmed",
            "PlanBGenerated",
        ),
    ),
    SliceSpec(
        slice_name="station-assist",
        function_name="catch-train-station-assist",
        http_routes=("GET /api/v1/stations/{code}/layout",),
    ),
    SliceSpec(
        slice_name="journey-circle",
        function_name="catch-train-journey-circle",
        http_routes=(
            "POST /api/v1/journeys/{id}/share",
            "GET /api/v1/shared/{token}",
        ),
    ),
    SliceSpec(
        slice_name="disruption-simulator",
        function_name="catch-train-disruption-simulator",
        http_routes=(
            "GET /api/v1/health",
            "POST /api/v1/simulator/run",
        ),
    ),
)


def _iter_source_files(directory: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
            continue
        if path.name == ".gitkeep":
            continue
        files.append(path)
    return files


def package_slice(slice_name: str) -> Path:
    """Zip slices/<slice_name>/* at archive root alongside shared/* into build/<slice>.zip."""
    slice_dir = SLICES_DIR / slice_name
    if not slice_dir.is_dir():
        raise FileNotFoundError(f"Missing slice directory: {slice_dir}")
    if not (slice_dir / "handler.py").is_file():
        raise FileNotFoundError(f"Missing handler.py in {slice_dir}")

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = BUILD_DIR / f"{slice_name}.zip"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src in _iter_source_files(slice_dir):
            arcname = src.relative_to(slice_dir).as_posix()
            zf.write(src, arcname=arcname)
        for src in _iter_source_files(SHARED_DIR):
            arcname = Path("shared", src.relative_to(SHARED_DIR)).as_posix()
            zf.write(src, arcname=arcname)

    return zip_path


def package_all_slices() -> dict[str, Path]:
    """Package all 10 slices and return {slice_name: zip_path}."""
    archives: dict[str, Path] = {}
    for spec in SLICE_SPECS:
        archives[spec.slice_name] = package_slice(spec.slice_name)
    return archives


def ensure_lambda_role(
    iam_client: Any,
    *,
    account_id: str,
    sns_topic_arn: str,
) -> str:
    """Create or update the scoped catch-train Lambda execution role."""
    if LAMBDA_ROLE_ARN:
        return LAMBDA_ROLE_ARN

    assume_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "lambda.amazonaws.com"},
                "Action": "sts:AssumeRole",
            }
        ],
    }

    try:
        role_arn = iam_client.get_role(RoleName=LAMBDA_ROLE_NAME)["Role"]["Arn"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "NoSuchEntity":
            raise
        role_arn = iam_client.create_role(
            RoleName=LAMBDA_ROLE_NAME,
            AssumeRolePolicyDocument=json.dumps(assume_policy),
            Description="Execution role for catch-train Python 3.12 Lambda slices",
        )["Role"]["Arn"]
        # IAM propagation grace period for new role
        time.sleep(8)

    inline_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                "Resource": f"arn:aws:logs:{AWS_REGION}:{account_id}:*",
            },
            {
                "Effect": "Allow",
                "Action": [
                    "dynamodb:GetItem",
                    "dynamodb:PutItem",
                    "dynamodb:UpdateItem",
                    "dynamodb:DeleteItem",
                    "dynamodb:Query",
                ],
                "Resource": [
                    f"arn:aws:dynamodb:{AWS_REGION}:{account_id}:table/{TABLE_NAME}",
                    f"arn:aws:dynamodb:{AWS_REGION}:{account_id}:table/{TABLE_NAME}/index/*",
                ],
            },
            {
                "Effect": "Allow",
                "Action": ["events:PutEvents"],
                "Resource": f"arn:aws:events:{AWS_REGION}:{account_id}:event-bus/{EVENT_BUS_NAME}",
            },
            {
                "Effect": "Allow",
                "Action": ["sns:Publish"],
                "Resource": sns_topic_arn,
            },
            {
                "Effect": "Allow",
                "Action": ["execute-api:ManageConnections"],
                "Resource": f"arn:aws:execute-api:{AWS_REGION}:{account_id}:*/*/POST/@connections/*",
            },
        ],
    }

    iam_client.put_role_policy(
        RoleName=LAMBDA_ROLE_NAME,
        PolicyName="catch-train-runtime-policy",
        PolicyDocument=json.dumps(inline_policy),
    )
    return role_arn


def _wait_lambda_ready(lambda_client: Any, function_name: str) -> None:
    for _ in range(30):
        cfg = lambda_client.get_function_configuration(FunctionName=function_name)
        if cfg.get("LastUpdateStatus") != "InProgress" and cfg.get("State") != "Pending":
            return
        time.sleep(2)


def upsert_lambda_function(
    lambda_client: Any,
    *,
    spec: SliceSpec,
    zip_path: Path,
    role_arn: str,
    sns_topic_arn: str,
) -> str:
    """Create or idempotently update a Python 3.12 Lambda function from zip bytes."""
    zip_bytes = zip_path.read_bytes()
    env_vars: dict[str, str] = {
        "TABLE_NAME": TABLE_NAME,
        "EVENT_BUS_NAME": EVENT_BUS_NAME,
        "SNS_TOPIC_NAME": SNS_TOPIC_NAME,
        "SNS_TOPIC_ARN": sns_topic_arn,
        "AWS_ACCOUNT_ID": role_arn.split(":")[4],
    }
    for opt_key in ("TRAIN_FEED_API_URL", "TRAIN_FEED_API_KEY", "OPEN_METEO_BASE_URL", "BEDROCK_MODEL_ID"):
        val = os.environ.get(opt_key, "").strip()
        if val:
            env_vars[opt_key] = val

    existing_cfg: dict[str, Any] = {}
    try:
        existing_cfg = lambda_client.get_function(FunctionName=spec.function_name).get("Configuration") or {}
        exists = True
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        exists = False

    if exists:
        prev_env = ((existing_cfg.get("Environment") or {}).get("Variables")) or {}
        for opt_key in ("TRAIN_FEED_API_URL", "TRAIN_FEED_API_KEY", "OPEN_METEO_BASE_URL", "BEDROCK_MODEL_ID"):
            if opt_key not in env_vars and prev_env.get(opt_key):
                env_vars[opt_key] = str(prev_env[opt_key])

    if not exists:
        for attempt in range(4):
            try:
                resp = lambda_client.create_function(
                    FunctionName=spec.function_name,
                    Runtime=LAMBDA_RUNTIME,
                    Role=role_arn,
                    Handler=LAMBDA_HANDLER,
                    Code={"ZipFile": zip_bytes},
                    Timeout=LAMBDA_TIMEOUT,
                    MemorySize=LAMBDA_MEMORY_MB,
                    Publish=True,
                    Environment={"Variables": env_vars},
                    Description=f"catch-train {spec.slice_name} slice",
                )
                _wait_lambda_ready(lambda_client, spec.function_name)
                cfg = lambda_client.get_function_configuration(
                    FunctionName=spec.function_name
                )
                return str(cfg["FunctionArn"])
            except ClientError as exc:
                if (
                    exc.response["Error"]["Code"] == "InvalidParameterValueException"
                    and attempt < 3
                ):
                    time.sleep(5)
                    continue
                raise

    lambda_client.update_function_code(
        FunctionName=spec.function_name,
        ZipFile=zip_bytes,
    )
    _wait_lambda_ready(lambda_client, spec.function_name)
    lambda_client.update_function_configuration(
        FunctionName=spec.function_name,
        Runtime=LAMBDA_RUNTIME,
        Role=role_arn,
        Handler=LAMBDA_HANDLER,
        Timeout=LAMBDA_TIMEOUT,
        MemorySize=LAMBDA_MEMORY_MB,
        Environment={"Variables": env_vars},
    )
    _wait_lambda_ready(lambda_client, spec.function_name)
    # Publish immutable snapshot after code & env config are both updated,
    # while returning the unqualified ($LATEST) ARN so API Gateway & EventBridge
    # match the function resource policy cleanly across all redeploys.
    lambda_client.publish_version(FunctionName=spec.function_name)
    cfg = lambda_client.get_function_configuration(FunctionName=spec.function_name)
    return str(cfg["FunctionArn"])


def _ensure_lambda_permission(
    lambda_client: Any,
    *,
    function_name: str,
    statement_id: str,
    principal: str,
    source_arn: str,
) -> None:
    try:
        lambda_client.add_permission(
            FunctionName=function_name,
            StatementId=statement_id,
            Action="lambda:InvokeFunction",
            Principal=principal,
            SourceArn=source_arn,
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceConflictException":
            raise
        # Refresh statement so stale SourceArn values never persist silently
        try:
            lambda_client.remove_permission(
                FunctionName=function_name,
                StatementId=statement_id,
            )
            lambda_client.add_permission(
                FunctionName=function_name,
                StatementId=statement_id,
                Action="lambda:InvokeFunction",
                Principal=principal,
                SourceArn=source_arn,
            )
        except ClientError as retry_exc:
            if retry_exc.response["Error"]["Code"] != "ResourceConflictException":
                raise


def wire_eventbridge_rules(
    events_client: Any,
    lambda_client: Any,
    *,
    account_id: str,
    fn_arns: dict[str, str],
) -> list[str]:
    """Create/update EventBridge rules on catch-train-bus for every slice consumer."""
    wired_rules: list[str] = []
    for spec in SLICE_SPECS:
        if not spec.event_detail_types:
            continue

        rule_name = f"catch-train-{spec.slice_name}-rule"
        pattern = {
            "source": ["catch-train"],
            "detail-type": list(spec.event_detail_types),
        }
        rule_arn = events_client.put_rule(
            Name=rule_name,
            EventBusName=EVENT_BUS_NAME,
            EventPattern=json.dumps(pattern),
            State="ENABLED",
            Description=f"Routes {', '.join(spec.event_detail_types)} to {spec.function_name}",
        )["RuleArn"]

        events_client.put_targets(
            Rule=rule_name,
            EventBusName=EVENT_BUS_NAME,
            Targets=[
                {
                    "Id": f"{spec.slice_name}-target",
                    "Arn": fn_arns[spec.slice_name],
                }
            ],
        )

        stmt_id = "eb-" + hashlib.sha1(rule_name.encode()).hexdigest()[:16]
        _ensure_lambda_permission(
            lambda_client,
            function_name=spec.function_name,
            statement_id=stmt_id,
            principal="events.amazonaws.com",
            source_arn=rule_arn,
        )
        wired_rules.append(rule_name)
    return wired_rules


def wire_http_api_routes(
    apigw_client: Any,
    lambda_client: Any,
    *,
    account_id: str,
    fn_arns: dict[str, str],
) -> list[str]:
    """Configure CORS '*' and idempotently wire all HTTP routes on ugi06kiii8 (stage v1)."""
    apigw_client.update_api(
        ApiId=HTTP_API_ID,
        CorsConfiguration={
            "AllowOrigins": ["*"],
            "AllowMethods": ["GET", "POST", "PATCH", "OPTIONS"],
            "AllowHeaders": ["Content-Type", "X-Session-Id"],
            "MaxAge": 3600,
        },
    )

    existing_integrations = {
        it.get("IntegrationUri"): it["IntegrationId"]
        for it in apigw_client.get_integrations(ApiId=HTTP_API_ID).get("Items", [])
    }
    existing_routes = {
        rt["RouteKey"]: rt["RouteId"]
        for rt in apigw_client.get_routes(ApiId=HTTP_API_ID).get("Items", [])
    }

    wired_routes: list[str] = []
    for spec in SLICE_SPECS:
        if not spec.http_routes:
            continue

        fn_arn = fn_arns[spec.slice_name]
        integration_uri = (
            f"arn:aws:apigateway:{AWS_REGION}:lambda:path/2015-03-31/functions/{fn_arn}/invocations"
        )
        integration_id = existing_integrations.get(integration_uri)
        if not integration_id:
            integration_id = apigw_client.create_integration(
                ApiId=HTTP_API_ID,
                IntegrationType="AWS_PROXY",
                IntegrationUri=integration_uri,
                PayloadFormatVersion="2.0",
                TimeoutInMillis=29000,
            )["IntegrationId"]
            existing_integrations[integration_uri] = integration_id

        target = f"integrations/{integration_id}"
        for route_key in spec.http_routes:
            if route_key in existing_routes:
                apigw_client.update_route(
                    ApiId=HTTP_API_ID,
                    RouteId=existing_routes[route_key],
                    Target=target,
                    AuthorizationType="NONE",
                )
            else:
                apigw_client.create_route(
                    ApiId=HTTP_API_ID,
                    RouteKey=route_key,
                    Target=target,
                    AuthorizationType="NONE",
                )
            wired_routes.append(route_key)

        stmt_id = "apigw-" + hashlib.sha1(spec.function_name.encode()).hexdigest()[:16]
        _ensure_lambda_permission(
            lambda_client,
            function_name=spec.function_name,
            statement_id=stmt_id,
            principal="apigateway.amazonaws.com",
            source_arn=f"arn:aws:execute-api:{AWS_REGION}:{account_id}:{HTTP_API_ID}/*/*",
        )

    # Ensure stage v1 exists with auto-deploy enabled
    try:
        apigw_client.get_stage(ApiId=HTTP_API_ID, StageName=HTTP_STAGE_NAME)
        apigw_client.update_stage(
            ApiId=HTTP_API_ID,
            StageName=HTTP_STAGE_NAME,
            AutoDeploy=True,
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "NotFoundException":
            apigw_client.create_stage(
                ApiId=HTTP_API_ID,
                StageName=HTTP_STAGE_NAME,
                AutoDeploy=True,
            )
        else:
            raise

    return wired_routes


def smoke_test_health_endpoint() -> dict[str, Any]:
    """Probe live HTTP API Gateway /api/v1/health and /api/v1/journeys."""
    base = f"https://{HTTP_API_ID}.execute-api.{AWS_REGION}.amazonaws.com/{HTTP_STAGE_NAME}"
    url = f"{base}/api/v1/health"
    req = Request(url, method="GET")
    with urlopen(req, timeout=10) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        if resp.status != 200 or body.get("status") != "ok":
            raise RuntimeError(f"Unexpected health response ({resp.status}): {body}")

    # Verify journey-manager is reachable (unauthenticated GET returns 401, not 500)
    journeys_url = f"{base}/api/v1/journeys"
    j_status = None
    try:
        with urlopen(Request(journeys_url, method="GET"), timeout=10) as j_resp:
            j_status = j_resp.status
    except HTTPError as exc:
        j_status = exc.code
        if exc.code >= 500:
            raise RuntimeError(
                f"journeys endpoint failed with HTTP {exc.code}: {exc.read().decode('utf-8', 'ignore')}"
            ) from exc

    return {"url": url, "statusCode": resp.status, "body": body, "journeysProbeStatus": j_status}


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy catch-train slices via boto3")
    parser.add_argument(
        "--package-only",
        action="store_true",
        help="Only package build/<slice>.zip archives without calling AWS.",
    )
    parser.add_argument(
        "--skip-smoke",
        action="store_true",
        help="Skip probing /api/v1/health after deploying.",
    )
    args = parser.parse_args()

    archives = package_all_slices()
    print(f"Packaged {len(archives)} slice zips into {BUILD_DIR}:")
    for name, zip_path in archives.items():
        print(f"  - {name}: {zip_path.name} ({zip_path.stat().st_size} bytes)")

    if args.package_only:
        return

    sts_client = boto3.client("sts", region_name=AWS_REGION)
    account_id = sts_client.get_caller_identity()["Account"]

    iam_client = boto3.client("iam", region_name=AWS_REGION)
    sns_client = boto3.client("sns", region_name=AWS_REGION)
    lambda_client = boto3.client("lambda", region_name=AWS_REGION)
    events_client = boto3.client("events", region_name=AWS_REGION)
    apigw_client = boto3.client("apigatewayv2", region_name=AWS_REGION)

    sns_topic_arn = sns_client.create_topic(Name=SNS_TOPIC_NAME)["TopicArn"]
    role_arn = ensure_lambda_role(
        iam_client,
        account_id=account_id,
        sns_topic_arn=sns_topic_arn,
    )
    print(f"Using IAM role: {role_arn}")

    fn_arns: dict[str, str] = {}
    for spec in SLICE_SPECS:
        arn = upsert_lambda_function(
            lambda_client,
            spec=spec,
            zip_path=archives[spec.slice_name],
            role_arn=role_arn,
            sns_topic_arn=sns_topic_arn,
        )
        fn_arns[spec.slice_name] = arn
        print(f"Deployed Lambda: {spec.function_name} -> {arn}")

    rules = wire_eventbridge_rules(
        events_client,
        lambda_client,
        account_id=account_id,
        fn_arns=fn_arns,
    )
    print(f"Wired {len(rules)} EventBridge rules on {EVENT_BUS_NAME}")

    routes = wire_http_api_routes(
        apigw_client,
        lambda_client,
        account_id=account_id,
        fn_arns=fn_arns,
    )
    print(f"Wired {len(routes)} HTTP routes on {HTTP_API_ID}/{HTTP_STAGE_NAME}")

    if not args.skip_smoke:
        try:
            health = smoke_test_health_endpoint()
            print(f"HEALTH_SMOKE_OK: {health}")
        except (HTTPError, URLError, RuntimeError) as exc:
            print(f"HEALTH_SMOKE_FAILED: {exc}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
