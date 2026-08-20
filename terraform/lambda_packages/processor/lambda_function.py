import json
import os
import re
from datetime import UTC, datetime
from decimal import Decimal
from html import unescape
from urllib.parse import quote, unquote_plus
from urllib.request import Request, urlopen

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.config import Config
from botocore.exceptions import ClientError


AWS_CONFIG = Config(
    retries={"total_max_attempts": 5, "mode": "adaptive"},
    connect_timeout=3,
    read_timeout=20,
    user_agent_appid="techderby-ai/processor",
)

s3 = boto3.client("s3", config=AWS_CONFIG)
rekognition = boto3.client("rekognition", config=AWS_CONFIG)
textract = boto3.client("textract", config=AWS_CONFIG)
dynamodb = boto3.resource("dynamodb", config=AWS_CONFIG)

TABLE_NAME = os.environ["DYNAMODB_TABLE"]
TEXTRACT_TOPIC_ARN = os.environ["TEXTRACT_TOPIC_ARN"]
TEXTRACT_ROLE_ARN = os.environ["TEXTRACT_ROLE_ARN"]
MAX_UPLOAD_BYTES = int(os.environ.get("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
MIN_CONFIDENCE = float(os.environ.get("MIN_CONFIDENCE", "70"))
table = dynamodb.Table(TABLE_NAME)
SUPPORTED_MODES = {"image", "celebrity", "document", "receipt"}
FILE_SIGNATURES = {
    "image/jpeg": b"\xff\xd8\xff",
    "image/png": b"\x89PNG\r\n\x1a\n",
    "application/pdf": b"%PDF-",
}
WIKIPEDIA_SEARCH_URL = "https://en.wikipedia.org/w/rest.php/v1/search/page"
WIKIPEDIA_SUMMARY_URL = "https://en.wikipedia.org/api/rest_v1/page/summary"
WIKIPEDIA_USER_AGENT = "TechDerbyAIBot/1.0 (https://ai.techderby.org/)"
MAX_WIKIPEDIA_SUMMARY_CHARS = 2400


def log_event(event_name, **fields):
    print(json.dumps({"event": event_name, **fields}, separators=(",", ":")))


def decimal_number(value):
    return Decimal(str(round(float(value), 2)))


def update_job(job_id, *, status, stage, result=None, textract_job_id=None):
    names = {"#status": "status"}
    values = {
        ":status": status,
        ":stage": stage,
        ":updatedAt": datetime.now(UTC).isoformat(),
    }
    expression = "SET #status = :status, stage = :stage, updatedAt = :updatedAt"

    if result is not None:
        expression += ", #result = :result"
        names["#result"] = "result"
        values[":result"] = result

    if textract_job_id:
        expression += ", textractJobId = :textractJobId"
        values[":textractJobId"] = textract_job_id

    try:
        table.update_item(
            Key={"jobId": job_id},
            UpdateExpression=expression,
            ConditionExpression=Attr("jobId").exists(),
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=values,
        )
        return True
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        log_event("job_update_skipped", jobId=job_id, reason="job_deleted")
        return False


def claim_job(job_id, mode, object_key):
    try:
        response = table.update_item(
            Key={"jobId": job_id},
            UpdateExpression=(
                "SET #status = :processing, stage = :stage, updatedAt = :updatedAt"
            ),
            ConditionExpression=(
                Attr("jobId").exists()
                & Attr("status").eq("waiting_upload")
                & Attr("mode").eq(mode)
                & Attr("objectKey").eq(object_key)
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":processing": "processing",
                ":stage": "Validating the uploaded file",
                ":updatedAt": datetime.now(UTC).isoformat(),
            },
            ReturnValues="ALL_NEW",
        )
        return response.get("Attributes") or {}
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return None


def parse_object_key(object_key):
    parts = object_key.split("/")
    if len(parts) != 3 or parts[0] != "uploads":
        raise ValueError("The object key does not match the upload layout")

    mode = parts[1]
    if mode not in SUPPORTED_MODES:
        raise ValueError("The object key contains an unsupported mode")

    filename = parts[2]
    job_id = filename.rsplit(".", 1)[0]
    if not job_id:
        raise ValueError("The object key does not contain a job reference")

    return mode, job_id


def has_expected_signature(bucket, object_key, content_type):
    expected = FILE_SIGNATURES.get(content_type)
    if not expected:
        return False

    response = s3.get_object(Bucket=bucket, Key=object_key, Range="bytes=0-7")
    body = response["Body"]
    try:
        signature = body.read(8)
    finally:
        body.close()
    return signature.startswith(expected)


def wikipedia_match_from_response(name, payload):
    pages = payload.get("pages", [])
    if not pages:
        return None

    page = next(
        (
            candidate
            for candidate in pages
            if str(candidate.get("title", "")).casefold() == name.casefold()
        ),
        pages[0],
    )
    title = str(page.get("title", "")).strip()
    description = unescape(str(page.get("description", "")).strip())
    description = re.sub(r"<[^>]+>", "", description)[:320]
    if not title:
        return None

    return {
        "description": description,
        "wikipediaTitle": title,
        "wikipediaUrl": wikipedia_article_url(title),
    }


def wikipedia_article_url(title):
    return (
        "https://en.wikipedia.org/wiki/"
        + quote(str(title).replace(" ", "_"), safe="()_-")
    )


def clean_wikipedia_text(value, limit):
    text = unescape(str(value or "").strip())
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text

    shortened = text[:limit].rstrip()
    sentence_end = max(
        shortened.rfind(". "),
        shortened.rfind("! "),
        shortened.rfind("? "),
    )
    if sentence_end >= limit // 2:
        return shortened[: sentence_end + 1]
    return shortened + "…"


def wikipedia_summary_from_response(fallback_title, payload):
    title = str(payload.get("title") or fallback_title).strip()
    summary = clean_wikipedia_text(
        payload.get("extract"),
        MAX_WIKIPEDIA_SUMMARY_CHARS,
    )
    if not title or not summary or payload.get("type") == "disambiguation":
        return None

    result = {
        "wikipediaTitle": title,
        "wikipediaUrl": wikipedia_article_url(title),
        "wikipediaSummary": summary,
    }
    description = clean_wikipedia_text(payload.get("description"), 320)
    if description:
        result["description"] = description
    return result


def fetch_wikipedia_json(url):
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": WIKIPEDIA_USER_AGENT,
        },
    )
    with urlopen(request, timeout=3) as response:
        return json.loads(response.read())


def fetch_wikipedia_description(name):
    url = f"{WIKIPEDIA_SEARCH_URL}?q={quote(name)}&limit=3"
    return wikipedia_match_from_response(
        name,
        fetch_wikipedia_json(url),
    )


def fetch_wikipedia_summary(title):
    encoded_title = quote(str(title).replace(" ", "_"), safe="()_-")
    url = f"{WIKIPEDIA_SUMMARY_URL}/{encoded_title}"
    return wikipedia_summary_from_response(
        title,
        fetch_wikipedia_json(url),
    )


def enrich_celebrities(celebrities, job_id):
    for person in celebrities:
        try:
            match = fetch_wikipedia_description(person["name"])
            if match:
                person.update(match)
            else:
                person["wikipediaStatus"] = "not_found"
                continue
        except (OSError, TimeoutError, ValueError, json.JSONDecodeError) as error:
            person["wikipediaStatus"] = "unavailable"
            log_event(
                "wikipedia_enrichment_degraded",
                jobId=job_id,
                stage="search",
                errorType=type(error).__name__,
            )
            continue

        try:
            summary = fetch_wikipedia_summary(person["wikipediaTitle"])
            if summary:
                person.update(summary)
                person["wikipediaStatus"] = "complete"
            else:
                person["wikipediaStatus"] = "summary_not_found"
        except (OSError, TimeoutError, ValueError, json.JSONDecodeError) as error:
            person["wikipediaStatus"] = "summary_unavailable"
            log_event(
                "wikipedia_enrichment_degraded",
                jobId=job_id,
                stage="summary",
                errorType=type(error).__name__,
            )
    return celebrities


def process_labels(bucket, object_key, job_id):
    update_job(
        job_id,
        status="processing",
        stage="Amazon Rekognition is detecting objects and scenes",
    )
    response = rekognition.detect_labels(
        Image={"S3Object": {"Bucket": bucket, "Name": object_key}},
        MaxLabels=30,
        MinConfidence=MIN_CONFIDENCE,
    )
    labels = [
        {
            "name": label["Name"],
            "confidence": decimal_number(label["Confidence"]),
            "categories": [
                category["Name"]
                for category in label.get("Categories", [])
                if category.get("Name")
            ],
        }
        for label in response.get("Labels", [])
    ]
    status = "complete" if labels else "no_content"
    update_job(
        job_id,
        status=status,
        stage="Image analysis complete",
        result={"kind": "image", "labels": labels},
    )
    return len(labels)


def process_celebrities(bucket, object_key, job_id):
    update_job(
        job_id,
        status="processing",
        stage="Amazon Rekognition is checking for recognised public figures",
    )
    response = rekognition.recognize_celebrities(
        Image={"S3Object": {"Bucket": bucket, "Name": object_key}}
    )
    celebrities = [
        {
            "name": face["Name"],
            "confidence": decimal_number(face.get("MatchConfidence", 0)),
            "informationUrls": face.get("Urls", [])[:3],
        }
        for face in response.get("CelebrityFaces", [])[:5]
        if face.get("MatchConfidence", 0) >= MIN_CONFIDENCE
    ]
    enrich_celebrities(celebrities, job_id)
    status = "complete" if celebrities else "no_content"
    update_job(
        job_id,
        status=status,
        stage="Celebrity analysis complete",
        result={
            "kind": "celebrity",
            "celebrities": celebrities,
            "unrecognisedFaces": len(response.get("UnrecognizedFaces", [])),
        },
    )
    return len(celebrities)


def start_textract(bucket, object_key, job_id, mode):
    notification_channel = {
        "SNSTopicArn": TEXTRACT_TOPIC_ARN,
        "RoleArn": TEXTRACT_ROLE_ARN,
    }
    document_location = {"S3Object": {"Bucket": bucket, "Name": object_key}}

    if mode == "document":
        response = textract.start_document_text_detection(
            DocumentLocation=document_location,
            ClientRequestToken=job_id,
            JobTag=job_id,
            NotificationChannel=notification_channel,
        )
        stage = "Amazon Textract is reading the document"
    else:
        response = textract.start_expense_analysis(
            DocumentLocation=document_location,
            ClientRequestToken=job_id,
            JobTag=job_id,
            NotificationChannel=notification_channel,
        )
        stage = "Amazon Textract is reading the receipt or invoice"

    textract_job_id = response["JobId"]
    update_job(
        job_id,
        status="processing",
        stage=stage,
        textract_job_id=textract_job_id,
    )
    return textract_job_id


def process_record(record, request_id):
    bucket = record["s3"]["bucket"]["name"]
    object_key = unquote_plus(record["s3"]["object"]["key"])
    object_size = int(record["s3"]["object"].get("size", 0))
    mode, job_id = parse_object_key(object_key)

    log_event(
        "processing_started",
        requestId=request_id,
        jobId=job_id,
        mode=mode,
        objectSize=object_size,
    )

    job = claim_job(job_id, mode, object_key)
    if not job:
        log_event(
            "duplicate_or_unknown_upload_ignored",
            requestId=request_id,
            jobId=job_id,
            mode=mode,
        )
        return

    if object_size <= 0 or object_size > MAX_UPLOAD_BYTES:
        update_job(
            job_id,
            status="error",
            stage="Upload rejected",
            result={
                "kind": mode,
                "message": "The uploaded file is empty or exceeds the 10 MB limit",
            },
        )
        return

    content_type = job.get("contentType", "")
    if not has_expected_signature(bucket, object_key, content_type):
        update_job(
            job_id,
            status="error",
            stage="Upload rejected",
            result={
                "kind": mode,
                "message": "The file contents do not match the selected file type",
            },
        )
        return

    if mode == "image":
        count = process_labels(bucket, object_key, job_id)
        log_event("image_completed", requestId=request_id, jobId=job_id, resultCount=count)
    elif mode == "celebrity":
        count = process_celebrities(bucket, object_key, job_id)
        log_event(
            "celebrity_completed",
            requestId=request_id,
            jobId=job_id,
            resultCount=count,
        )
    else:
        textract_job_id = start_textract(bucket, object_key, job_id, mode)
        log_event(
            "textract_started",
            requestId=request_id,
            jobId=job_id,
            mode=mode,
            textractJobId=textract_job_id,
        )


def lambda_handler(event, context):
    request_id = getattr(context, "aws_request_id", "local")

    for record in event.get("Records", []):
        job_id = None
        try:
            object_key = unquote_plus(record["s3"]["object"]["key"])
            _, job_id = parse_object_key(object_key)
            process_record(record, request_id)
        except ValueError as error:
            log_event(
                "upload_ignored",
                requestId=request_id,
                reason=str(error),
            )
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code", "ClientError")
            log_event(
                "processing_service_failed",
                requestId=request_id,
                jobId=job_id,
                errorCode=code,
            )
            if job_id:
                update_job(
                    job_id,
                    status="error",
                    stage="AWS processing failed",
                    result={
                        "kind": "error",
                        "message": "The file could not be processed. Please try again.",
                    },
                )
            raise

    return {"processedRecords": len(event.get("Records", []))}
