import json
import os
import re
from datetime import UTC, datetime
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config
from botocore.exceptions import ClientError


AWS_CONFIG = Config(
    retries={"total_max_attempts": 5, "mode": "adaptive"},
    connect_timeout=3,
    read_timeout=45,
    user_agent_appid="techderby-ai/collector",
)

textract = boto3.client("textract", config=AWS_CONFIG)
bedrock = boto3.client("bedrock-runtime", config=AWS_CONFIG)
dynamodb = boto3.resource("dynamodb", config=AWS_CONFIG)

TABLE_NAME = os.environ["DYNAMODB_TABLE"]
BEDROCK_MODEL_ID = os.environ["BEDROCK_MODEL_ID"]
BEDROCK_FALLBACK_MODEL_ID = os.environ.get("BEDROCK_FALLBACK_MODEL_ID", "").strip()
MAX_PAGES = int(os.environ.get("MAX_PAGES", "20"))
MAX_BEDROCK_INPUT_CHARS = int(os.environ.get("MAX_BEDROCK_INPUT_CHARS", "50000"))
TEXT_PREVIEW_CHARS = int(os.environ.get("TEXT_PREVIEW_CHARS", "12000"))
table = dynamodb.Table(TABLE_NAME)
TERMINAL_STATUSES = {"complete", "no_content", "error"}
BEDROCK_FALLBACK_ERROR_CODES = {
    "AccessDeniedException",
    "ResourceNotFoundException",
}


def log_event(event_name, **fields):
    print(json.dumps({"event": event_name, **fields}, separators=(",", ":")))


def decimal_number(value):
    return Decimal(str(round(float(value), 2)))


def find_job(textract_job_id):
    response = table.query(
        IndexName="textractJobId-index",
        KeyConditionExpression=Key("textractJobId").eq(textract_job_id),
        Limit=1,
    )
    items = response.get("Items", [])
    return items[0] if items else None


def update_job(job_id, *, status, stage, result):
    try:
        table.update_item(
            Key={"jobId": job_id},
            UpdateExpression=(
                "SET #status = :status, stage = :stage, #result = :result, "
                "updatedAt = :updatedAt"
            ),
            ConditionExpression=Attr("jobId").exists(),
            ExpressionAttributeNames={"#status": "status", "#result": "result"},
            ExpressionAttributeValues={
                ":status": status,
                ":stage": stage,
                ":result": result,
                ":updatedAt": datetime.now(UTC).isoformat(),
            },
        )
        return True
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        log_event("job_update_skipped", jobId=job_id, reason="job_deleted")
        return False


def claim_collection(job_id, textract_job_id):
    try:
        table.update_item(
            Key={"jobId": job_id},
            UpdateExpression=(
                "SET #status = :summarising, stage = :stage, updatedAt = :updatedAt"
            ),
            ConditionExpression=(
                Attr("jobId").exists()
                & Attr("status").eq("processing")
                & Attr("textractJobId").eq(textract_job_id)
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":summarising": "summarising",
                ":stage": "Preparing the extracted information",
                ":updatedAt": datetime.now(UTC).isoformat(),
            },
        )
        return True
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return False


def release_collection(job_id, textract_job_id):
    try:
        table.update_item(
            Key={"jobId": job_id},
            UpdateExpression=(
                "SET #status = :processing, stage = :stage, updatedAt = :updatedAt"
            ),
            ConditionExpression=(
                Attr("jobId").exists()
                & Attr("status").eq("summarising")
                & Attr("textractJobId").eq(textract_job_id)
            ),
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":processing": "processing",
                ":stage": "Retrying the extracted information",
                ":updatedAt": datetime.now(UTC).isoformat(),
            },
        )
        return True
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return False


def get_document_text(textract_job_id):
    lines = []
    page_count = 0
    next_token = None
    seen_tokens = set()

    while True:
        request = {"JobId": textract_job_id, "MaxResults": 1000}
        if next_token:
            request["NextToken"] = next_token

        response = textract.get_document_text_detection(**request)
        page_count = max(
            page_count,
            int((response.get("DocumentMetadata") or {}).get("Pages", 0)),
        )
        for block in response.get("Blocks", []):
            page_count = max(page_count, int(block.get("Page", 0)))
            if block.get("BlockType") == "LINE" and block.get("Text"):
                lines.append(block["Text"])

        next_token = response.get("NextToken")
        if not next_token:
            break
        if next_token in seen_tokens:
            raise RuntimeError("Amazon Textract returned a repeated pagination token")
        seen_tokens.add(next_token)

    return "\n".join(lines), page_count


def clean_value(value):
    if not value:
        return ""
    text = str(value).strip()
    return re.sub(
        r"(?<!\d)(?:\d[ -]?){11,18}\d(?!\d)",
        lambda match: "card ending " + re.sub(r"\D", "", match.group(0))[-4:],
        text,
    )


def field_type(field):
    type_data = field.get("Type") or {}
    return type_data.get("Text") or "OTHER"


def field_value(field):
    value_data = field.get("ValueDetection") or {}
    return clean_value(value_data.get("Text"))


def parse_expenses(textract_job_id):
    documents = []
    page_count = 0
    next_token = None
    seen_tokens = set()

    while True:
        request = {"JobId": textract_job_id, "MaxResults": 20}
        if next_token:
            request["NextToken"] = next_token

        response = textract.get_expense_analysis(**request)
        documents.extend(response.get("ExpenseDocuments", []))
        page_count = max(
            page_count,
            int((response.get("DocumentMetadata") or {}).get("Pages", 0)),
        )

        next_token = response.get("NextToken")
        if not next_token:
            break
        if next_token in seen_tokens:
            raise RuntimeError("Amazon Textract returned a repeated pagination token")
        seen_tokens.add(next_token)

    summaries = []
    line_items = []
    for document in documents:
        for field in document.get("SummaryFields", [])[:60]:
            value = field_value(field)
            if not value:
                continue
            summaries.append(
                {
                    "type": field_type(field),
                    "label": clean_value(
                        (field.get("LabelDetection") or {}).get("Text")
                    ),
                    "value": value,
                    "confidence": decimal_number(
                        (field.get("ValueDetection") or {}).get("Confidence", 0)
                    ),
                }
            )

        for group in document.get("LineItemGroups", []):
            for item in group.get("LineItems", []):
                parsed_item = {}
                for expense_field in item.get("LineItemExpenseFields", []):
                    value = field_value(expense_field)
                    if value:
                        parsed_item[field_type(expense_field)] = value
                if parsed_item:
                    line_items.append(parsed_item)

    return summaries, line_items[:100], page_count or len(documents)


def converse_summary(model_id, prompt):
    response = bedrock.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [{"text": prompt}]}],
        inferenceConfig={
            "maxTokens": 700,
            "temperature": 0.2,
        },
    )
    content = response.get("output", {}).get("message", {}).get("content", [])
    summary = "\n".join(part["text"] for part in content if part.get("text")).strip()
    if not summary:
        raise ValueError("Amazon Bedrock returned an empty summary")
    return summary


def invoke_summary(prompt):
    try:
        return converse_summary(BEDROCK_MODEL_ID, prompt)
    except ClientError as error:
        error_code = error.response.get("Error", {}).get("Code", "ClientError")
        can_fallback = (
            BEDROCK_FALLBACK_MODEL_ID
            and BEDROCK_FALLBACK_MODEL_ID != BEDROCK_MODEL_ID
            and error_code in BEDROCK_FALLBACK_ERROR_CODES
        )
        if not can_fallback:
            raise

        log_event(
            "bedrock_fallback_used",
            primaryModel=BEDROCK_MODEL_ID,
            fallbackModel=BEDROCK_FALLBACK_MODEL_ID,
            errorCode=error_code,
        )
        return converse_summary(BEDROCK_FALLBACK_MODEL_ID, prompt)


def summarise_document(text):
    truncated = len(text) > MAX_BEDROCK_INPUT_CHARS
    source = text[:MAX_BEDROCK_INPUT_CHARS]
    prompt = (
        "Summarise the following document in plain English for a general audience. "
        "Return a short overview followed by up to five key points. Do not invent "
        "facts, and explicitly say when the document is unclear.\n\nDOCUMENT:\n"
        + source
    )
    return invoke_summary(prompt), truncated


def summarise_receipt(summary_fields, line_items):
    payload = json.dumps(
        {"summaryFields": summary_fields, "lineItems": line_items},
        default=str,
        separators=(",", ":"),
    )
    prompt = (
        "Explain this receipt or invoice in two or three plain-language sentences. "
        "Use only the supplied extracted facts. Mention the vendor, date, total and "
        "tax when present. Do not repeat account or payment-card numbers.\n\n"
        + payload[:MAX_BEDROCK_INPUT_CHARS]
    )
    return invoke_summary(prompt)


def collect_document(job_id, textract_job_id):
    text, page_count = get_document_text(textract_job_id)
    if page_count > MAX_PAGES:
        update_job(
            job_id,
            status="error",
            stage="Document rejected",
            result={
                "kind": "document",
                "message": f"The document contains more than {MAX_PAGES} pages",
                "pageCount": page_count,
            },
        )
        return

    if not text.strip():
        update_job(
            job_id,
            status="no_content",
            stage="No readable text found",
            result={
                "kind": "document",
                "message": "Amazon Textract did not find readable text",
                "pageCount": page_count,
            },
        )
        return

    result = {
        "kind": "document",
        "pageCount": page_count,
        "characterCount": len(text),
        "textPreview": text[:TEXT_PREVIEW_CHARS],
    }
    try:
        summary, truncated = summarise_document(text)
        result["summary"] = summary
        result["summaryCoversPartialDocument"] = truncated
        result["summaryStatus"] = "complete"
    except (ClientError, ValueError) as error:
        result["summaryStatus"] = "unavailable"
        result["summaryMessage"] = (
            "The text was extracted successfully, but the AI summary is unavailable."
        )
        log_event(
            "bedrock_degraded",
            jobId=job_id,
            errorCode=(
                error.response.get("Error", {}).get("Code", "ClientError")
                if isinstance(error, ClientError)
                else "EmptyModelResponse"
            ),
        )

    update_job(
        job_id,
        status="complete",
        stage="Document analysis complete",
        result=result,
    )


def collect_receipt(job_id, textract_job_id):
    summary_fields, line_items, page_count = parse_expenses(textract_job_id)
    if page_count > MAX_PAGES:
        update_job(
            job_id,
            status="error",
            stage="Receipt rejected",
            result={
                "kind": "receipt",
                "message": f"The receipt or invoice contains more than {MAX_PAGES} pages",
                "pageCount": page_count,
            },
        )
        return

    if not summary_fields and not line_items:
        update_job(
            job_id,
            status="no_content",
            stage="No expense information found",
            result={
                "kind": "receipt",
                "message": "Amazon Textract did not find receipt or invoice fields",
                "pageCount": page_count,
            },
        )
        return

    result = {
        "kind": "receipt",
        "pageCount": page_count,
        "summaryFields": summary_fields,
        "lineItems": line_items,
    }
    try:
        result["summary"] = summarise_receipt(summary_fields, line_items)
        result["summaryStatus"] = "complete"
    except (ClientError, ValueError) as error:
        result["summaryStatus"] = "unavailable"
        result["summaryMessage"] = (
            "The expense fields were extracted, but the AI summary is unavailable."
        )
        log_event(
            "bedrock_degraded",
            jobId=job_id,
            errorCode=(
                error.response.get("Error", {}).get("Code", "ClientError")
                if isinstance(error, ClientError)
                else "EmptyModelResponse"
            ),
        )

    update_job(
        job_id,
        status="complete",
        stage="Receipt analysis complete",
        result=result,
    )


def process_notification(message, request_id):
    textract_job_id = message.get("JobId")
    textract_status = message.get("Status")
    if not textract_job_id:
        log_event("textract_notification_ignored", requestId=request_id)
        return

    item = find_job(textract_job_id)
    if not item:
        log_event(
            "textract_job_unmatched",
            requestId=request_id,
            textractJobId=textract_job_id,
        )
        return

    job_id = item["jobId"]
    mode = item["mode"]
    if item.get("status") in TERMINAL_STATUSES:
        log_event("textract_duplicate_ignored", requestId=request_id, jobId=job_id)
        return
    if not claim_collection(job_id, textract_job_id):
        log_event(
            "textract_duplicate_ignored",
            requestId=request_id,
            jobId=job_id,
        )
        return

    try:
        if textract_status != "SUCCEEDED":
            update_job(
                job_id,
                status="error",
                stage="Amazon Textract could not process the file",
                result={
                    "kind": mode,
                    "message": "The document analysis service could not read this file",
                },
            )
            return

        if mode == "document":
            collect_document(job_id, textract_job_id)
        elif mode == "receipt":
            collect_receipt(job_id, textract_job_id)
        else:
            update_job(
                job_id,
                status="error",
                stage="Unsupported document analysis mode",
                result={
                    "kind": mode,
                    "message": "The requested document analysis mode is not supported",
                },
            )
            return
    except Exception:
        release_collection(job_id, textract_job_id)
        raise

    log_event("textract_collected", requestId=request_id, jobId=job_id, mode=mode)


def lambda_handler(event, context):
    request_id = getattr(context, "aws_request_id", "local")

    for record in event.get("Records", []):
        try:
            message = json.loads(record["Sns"]["Message"])
            process_notification(message, request_id)
        except (KeyError, json.JSONDecodeError) as error:
            log_event(
                "sns_message_invalid",
                requestId=request_id,
                errorType=type(error).__name__,
            )
        except ClientError as error:
            log_event(
                "collector_service_failed",
                requestId=request_id,
                errorCode=error.response.get("Error", {}).get("Code", "ClientError"),
            )
            raise

    return {"processedRecords": len(event.get("Records", []))}
