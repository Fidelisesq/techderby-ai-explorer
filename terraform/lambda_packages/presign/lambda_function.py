import base64
import hmac
import json
import os
import re
import time
import uuid
from datetime import UTC, datetime

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


AWS_CONFIG = Config(
    retries={"total_max_attempts": 4, "mode": "adaptive"},
    connect_timeout=3,
    read_timeout=8,
    user_agent_appid="techderby-ai/presign",
)

s3 = boto3.client("s3", config=AWS_CONFIG)
secretsmanager = boto3.client("secretsmanager", config=AWS_CONFIG)
dynamodb = boto3.resource("dynamodb", config=AWS_CONFIG)

BUCKET_NAME = os.environ["BUCKET_NAME"]
TABLE_NAME = os.environ["DYNAMODB_TABLE"]
PASSCODE_SECRET_ARN = os.environ["PASSCODE_SECRET_ARN"]
ORIGIN_VERIFY_TOKEN = os.environ["ORIGIN_VERIFY_TOKEN"]
MAX_UPLOAD_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
RETENTION_SECONDS = int(os.environ.get("RETENTION_SECONDS", "86400"))

table = dynamodb.Table(TABLE_NAME)
_cached_passcode = None
_cached_passcode_at = 0.0
PASSCODE_CACHE_SECONDS = 300

ALLOWED_CONTENT_TYPES = {
    "image": {"image/jpeg": "jpg", "image/png": "png"},
    "celebrity": {"image/jpeg": "jpg", "image/png": "png"},
    "document": {"application/pdf": "pdf"},
    "receipt": {
        "image/jpeg": "jpg",
        "image/png": "png",
        "application/pdf": "pdf",
    },
}


def log_event(event_name, **fields):
    print(json.dumps({"event": event_name, **fields}, separators=(",", ":")))


def api_response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(body, separators=(",", ":")),
    }


def get_header(event, name):
    headers = event.get("headers") or {}
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value or ""
    return ""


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


def is_authorized(event):
    origin_token = get_header(event, "x-techderby-origin")
    if not hmac.compare_digest(origin_token, ORIGIN_VERIFY_TOKEN):
        return False

    supplied_passcode = get_header(event, "x-techderby-passcode")
    return hmac.compare_digest(supplied_passcode, load_passcode())


def parse_body(event):
    body = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")
    parsed = json.loads(body)
    if not isinstance(parsed, dict):
        raise ValueError("The request body must be a JSON object")
    return parsed


def safe_filename(filename):
    cleaned = os.path.basename(str(filename or "upload"))
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", cleaned).strip()
    return cleaned[:180] or "upload"


def validate_request(body):
    mode = str(body.get("mode", "")).lower()
    content_type = str(body.get("contentType", "")).lower()

    if mode not in ALLOWED_CONTENT_TYPES:
        raise ValueError("Choose image, celebrity, document, or receipt mode")

    if content_type not in ALLOWED_CONTENT_TYPES[mode]:
        accepted = ", ".join(sorted(ALLOWED_CONTENT_TYPES[mode]))
        raise ValueError(f"{mode} mode accepts: {accepted}")

    return mode, content_type


def lambda_handler(event, context):
    request_id = getattr(context, "aws_request_id", "local")

    try:
        if not is_authorized(event):
            log_event("upload_authorization_failed", requestId=request_id)
            return api_response(401, {"error": "The event passcode is incorrect"})

        if event.get("rawPath") == "/api/session":
            return api_response(200, {"authenticated": True})

        body = parse_body(event)
        mode, content_type = validate_request(body)
        original_filename = safe_filename(body.get("filename"))

        job_id = uuid.uuid4().hex
        extension = ALLOWED_CONTENT_TYPES[mode][content_type]
        object_key = f"uploads/{mode}/{job_id}.{extension}"
        now = int(time.time())
        expires_at = now + RETENTION_SECONDS

        upload = s3.generate_presigned_post(
            Bucket=BUCKET_NAME,
            Key=object_key,
            Fields={"Content-Type": content_type},
            Conditions=[
                {"Content-Type": content_type},
                ["content-length-range", 1, MAX_UPLOAD_BYTES],
            ],
            ExpiresIn=300,
        )

        table.put_item(
            Item={
                "jobId": job_id,
                "mode": mode,
                "status": "waiting_upload",
                "stage": "Waiting for the file to reach Amazon S3",
                "objectKey": object_key,
                "originalFilename": original_filename,
                "contentType": content_type,
                "createdAt": datetime.now(UTC).isoformat(),
                "updatedAt": datetime.now(UTC).isoformat(),
                "expiresAt": expires_at,
            }
        )

        log_event(
            "upload_authorized",
            requestId=request_id,
            jobId=job_id,
            mode=mode,
            maxBytes=MAX_UPLOAD_BYTES,
        )
        return api_response(
            200,
            {
                "jobId": job_id,
                "mode": mode,
                "upload": upload,
                "maxBytes": MAX_UPLOAD_BYTES,
                "expiresAt": expires_at,
            },
        )

    except (ValueError, json.JSONDecodeError) as error:
        log_event("upload_validation_failed", requestId=request_id)
        return api_response(400, {"error": str(error)})
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "ClientError")
        log_event("upload_service_failed", requestId=request_id, errorCode=code)
        return api_response(503, {"error": "Upload service is temporarily unavailable"})
