import hmac
import json
import os
import re
import time
from decimal import Decimal

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


AWS_CONFIG = Config(
    retries={"total_max_attempts": 4, "mode": "adaptive"},
    connect_timeout=3,
    read_timeout=10,
    user_agent_appid="techderby-ai/results",
)

s3 = boto3.client("s3", config=AWS_CONFIG)
secretsmanager = boto3.client("secretsmanager", config=AWS_CONFIG)
dynamodb = boto3.resource("dynamodb", config=AWS_CONFIG)

TABLE_NAME = os.environ["DYNAMODB_TABLE"]
BUCKET_NAME = os.environ["BUCKET_NAME"]
PASSCODE_SECRET_ARN = os.environ["PASSCODE_SECRET_ARN"]
ORIGIN_VERIFY_TOKEN = os.environ["ORIGIN_VERIFY_TOKEN"]

table = dynamodb.Table(TABLE_NAME)
_cached_passcode = None
_cached_passcode_at = 0.0
PASSCODE_CACHE_SECONDS = 300
JOB_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")


class DecimalEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        return super().default(obj)


def log_event(event_name, **fields):
    print(json.dumps({"event": event_name, **fields}, separators=(",", ":")))


def api_response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(body, cls=DecimalEncoder, separators=(",", ":")),
    }


def get_header(event, name):
    headers = event.get("headers") or {}
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value or ""
    return ""


def has_valid_origin(event):
    return hmac.compare_digest(
        get_header(event, "x-techderby-origin"),
        ORIGIN_VERIFY_TOKEN,
    )


def load_passcode():
    global _cached_passcode, _cached_passcode_at
    now = time.monotonic()
    if (
        _cached_passcode is not None
        and now - _cached_passcode_at < PASSCODE_CACHE_SECONDS
    ):
        return _cached_passcode

    response = secretsmanager.get_secret_value(SecretId=PASSCODE_SECRET_ARN)
    secret = response.get("SecretString", "")
    try:
        parsed = json.loads(secret)
        if isinstance(parsed, dict):
            secret = parsed.get("passcode", "")
        elif isinstance(parsed, str):
            secret = parsed
        else:
            secret = ""
    except json.JSONDecodeError:
        pass

    if not secret:
        raise ValueError("The configured passcode secret is empty")

    _cached_passcode = secret
    _cached_passcode_at = now
    return _cached_passcode


def has_valid_passcode(event):
    return hmac.compare_digest(
        get_header(event, "x-techderby-passcode"),
        load_passcode(),
    )


def public_item(item):
    response = {
        key: item[key]
        for key in (
            "jobId",
            "mode",
            "status",
            "stage",
            "originalFilename",
            "contentType",
            "createdAt",
            "updatedAt",
            "expiresAt",
            "result",
        )
        if key in item
    }

    object_key = item.get("objectKey")
    if object_key:
        response["fileUrl"] = s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": BUCKET_NAME, "Key": object_key},
            ExpiresIn=900,
        )

    return response


def get_result(job_id):
    item = table.get_item(Key={"jobId": job_id}).get("Item")
    if not item:
        return api_response(404, {"error": "Job not found"})
    return api_response(200, public_item(item))


def delete_all_object_versions(object_key):
    paginator = s3.get_paginator("list_object_versions")
    objects = []
    for page in paginator.paginate(Bucket=BUCKET_NAME, Prefix=object_key):
        objects.extend(
            {"Key": version["Key"], "VersionId": version["VersionId"]}
            for version in page.get("Versions", [])
            if version["Key"] == object_key
        )
        objects.extend(
            {"Key": marker["Key"], "VersionId": marker["VersionId"]}
            for marker in page.get("DeleteMarkers", [])
            if marker["Key"] == object_key
        )

    for start in range(0, len(objects), 1000):
        s3.delete_objects(
            Bucket=BUCKET_NAME,
            Delete={"Objects": objects[start : start + 1000], "Quiet": True},
        )

    if not objects:
        s3.delete_object(Bucket=BUCKET_NAME, Key=object_key)


def delete_result(job_id):
    item = table.get_item(Key={"jobId": job_id}).get("Item")
    if not item:
        return api_response(404, {"error": "Job not found"})

    object_key = item.get("objectKey")
    if object_key:
        delete_all_object_versions(object_key)

    table.delete_item(Key={"jobId": job_id})
    return api_response(200, {"deleted": True, "jobId": job_id})


def lambda_handler(event, context):
    request_id = getattr(context, "aws_request_id", "local")
    raw_path = event.get("rawPath", "")

    try:
        if not has_valid_origin(event):
            log_event("origin_verification_failed", requestId=request_id)
            return api_response(403, {"error": "Direct API access is not allowed"})

        if raw_path == "/api/health":
            return api_response(200, {"status": "healthy"})

        if not has_valid_passcode(event):
            log_event("results_authorization_failed", requestId=request_id)
            return api_response(401, {"error": "The event passcode is incorrect"})

        job_id = (event.get("pathParameters") or {}).get("jobId")
        if not job_id:
            return api_response(400, {"error": "A job reference is required"})
        if not JOB_ID_PATTERN.fullmatch(job_id):
            return api_response(400, {"error": "The job reference is invalid"})

        method = (
            event.get("requestContext", {})
            .get("http", {})
            .get("method", "GET")
            .upper()
        )

        if method == "GET":
            response = get_result(job_id)
        elif method == "DELETE":
            response = delete_result(job_id)
        else:
            response = api_response(405, {"error": "Method not allowed"})

        log_event(
            "results_request_completed",
            requestId=request_id,
            jobId=job_id,
            method=method,
            statusCode=response["statusCode"],
        )
        return response

    except ValueError:
        log_event("secret_configuration_failed", requestId=request_id)
        return api_response(503, {"error": "Access control is not configured"})
    except ClientError as error:
        log_event(
            "results_service_failed",
            requestId=request_id,
            errorCode=error.response.get("Error", {}).get("Code", "ClientError"),
        )
        return api_response(503, {"error": "Results service is temporarily unavailable"})
