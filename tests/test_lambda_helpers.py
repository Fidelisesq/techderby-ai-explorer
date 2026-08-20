import importlib.util
import json
import os
import pathlib
import unittest
from decimal import Decimal
from unittest.mock import patch

from botocore.exceptions import ClientError


ROOT = pathlib.Path(__file__).resolve().parents[1]
ENVIRONMENT = {
    "BUCKET_NAME": "test-uploads",
    "DYNAMODB_TABLE": "test-results",
    "PASSCODE_SECRET_ARN": "arn:aws:secretsmanager:us-east-1:123456789012:secret:test",
    "ORIGIN_VERIFY_TOKEN": "origin-token",
    "TEXTRACT_TOPIC_ARN": "arn:aws:sns:us-east-1:123456789012:test",
    "TEXTRACT_ROLE_ARN": "arn:aws:iam::123456789012:role/test",
    "BEDROCK_FALLBACK_MODEL_ID": "amazon.nova-pro-v1:0",
    "BEDROCK_MODEL_ID": "us.anthropic.claude-sonnet-4-6",
}


def load_handler(name):
    path = ROOT / "terraform" / "lambda_packages" / name / "lambda_function.py"
    spec = importlib.util.spec_from_file_location(f"techderby_{name}", path)
    module = importlib.util.module_from_spec(spec)
    with (
        patch.dict(os.environ, ENVIRONMENT, clear=False),
        patch("boto3.client"),
        patch("boto3.resource"),
    ):
        spec.loader.exec_module(module)
    return module


class PresignHelpersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_handler("presign")

    def test_all_four_modes_have_valid_content_types(self):
        examples = {
            "image": "image/jpeg",
            "celebrity": "image/png",
            "document": "application/pdf",
            "receipt": "application/pdf",
        }
        for mode, content_type in examples.items():
            with self.subTest(mode=mode):
                self.assertEqual(
                    self.module.validate_request(
                        {"mode": mode, "contentType": content_type}
                    ),
                    (mode, content_type),
                )

    def test_invalid_mode_content_type_pair_is_rejected(self):
        with self.assertRaises(ValueError):
            self.module.validate_request(
                {"mode": "document", "contentType": "image/png"}
            )

    def test_filename_is_reduced_to_safe_basename(self):
        self.assertEqual(
            self.module.safe_filename("../../private/report.pdf"),
            "report.pdf",
        )

    def test_non_object_body_is_rejected(self):
        with self.assertRaises(ValueError):
            self.module.parse_body({"body": "[]"})


class ProcessorHelpersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_handler("processor")

    def test_upload_key_routes_to_mode_and_job(self):
        self.assertEqual(
            self.module.parse_object_key("uploads/celebrity/job123.jpg"),
            ("celebrity", "job123"),
        )

    def test_unknown_key_layout_is_rejected(self):
        with self.assertRaises(ValueError):
            self.module.parse_object_key("public/image.jpg")

    def test_known_file_signatures(self):
        signatures = self.module.FILE_SIGNATURES
        self.assertTrue(b"\xff\xd8\xff\xe0".startswith(signatures["image/jpeg"]))
        self.assertTrue(b"\x89PNG\r\n\x1a\n".startswith(signatures["image/png"]))
        self.assertTrue(b"%PDF-1.7".startswith(signatures["application/pdf"]))

    def test_wikipedia_exact_title_is_preferred(self):
        result = self.module.wikipedia_match_from_response(
            "Ada Lovelace",
            {
                "pages": [
                    {"title": "Ada", "description": "A disambiguation page"},
                    {
                        "title": "Ada Lovelace",
                        "description": "English mathematician and writer",
                    },
                ]
            },
        )
        self.assertEqual(result["description"], "English mathematician and writer")
        self.assertEqual(
            result["wikipediaUrl"],
            "https://en.wikipedia.org/wiki/Ada_Lovelace",
        )

    def test_wikipedia_description_removes_markup(self):
        result = self.module.wikipedia_match_from_response(
            "Test Person",
            {
                "pages": [
                    {
                        "title": "Test Person",
                        "description": "<b>British</b> test person",
                    }
                ]
            },
        )
        self.assertEqual(result["description"], "British test person")

    def test_wikipedia_summary_is_cleaned_for_on_page_display(self):
        result = self.module.wikipedia_summary_from_response(
            "Ada Lovelace",
            {
                "type": "standard",
                "title": "Ada Lovelace",
                "description": "English <b>mathematician</b> and writer",
                "extract": (
                    "Augusta Ada King was an English mathematician and writer.\n"
                    "She is known for her work on the Analytical Engine."
                ),
            },
        )

        self.assertEqual(
            result["wikipediaSummary"],
            (
                "Augusta Ada King was an English mathematician and writer. "
                "She is known for her work on the Analytical Engine."
            ),
        )
        self.assertEqual(
            result["description"],
            "English mathematician and writer",
        )
        self.assertEqual(
            result["wikipediaUrl"],
            "https://en.wikipedia.org/wiki/Ada_Lovelace",
        )

    def test_wikipedia_disambiguation_is_not_used_as_a_profile(self):
        self.assertIsNone(
            self.module.wikipedia_summary_from_response(
                "Mercury",
                {
                    "type": "disambiguation",
                    "title": "Mercury",
                    "extract": "Mercury may refer to several topics.",
                },
            )
        )

    def test_celebrity_enrichment_includes_wikipedia_summary(self):
        celebrities = [{"name": "Ada Lovelace", "confidence": Decimal("99.1")}]
        with (
            patch.object(
                self.module,
                "fetch_wikipedia_description",
                return_value={
                    "description": "English mathematician and writer",
                    "wikipediaTitle": "Ada Lovelace",
                    "wikipediaUrl": "https://en.wikipedia.org/wiki/Ada_Lovelace",
                },
            ),
            patch.object(
                self.module,
                "fetch_wikipedia_summary",
                return_value={
                    "wikipediaSummary": "Ada Lovelace was an English mathematician.",
                    "wikipediaTitle": "Ada Lovelace",
                    "wikipediaUrl": "https://en.wikipedia.org/wiki/Ada_Lovelace",
                },
            ),
        ):
            self.module.enrich_celebrities(celebrities, "job-123")

        self.assertEqual(
            celebrities[0]["wikipediaSummary"],
            "Ada Lovelace was an English mathematician.",
        )
        self.assertEqual(celebrities[0]["wikipediaStatus"], "complete")


class CollectorHelpersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_handler("collector")

    def test_full_card_like_number_is_masked(self):
        self.assertEqual(
            self.module.clean_value("4111 1111 1111 1234"),
            "card ending 1234",
        )

    def test_short_receipt_reference_is_preserved(self):
        self.assertEqual(self.module.clean_value("ORDER 123456"), "ORDER 123456")

    def test_summary_uses_one_claude_sampling_control(self):
        self.module.bedrock.reset_mock(return_value=True, side_effect=True)
        self.module.bedrock.converse.return_value = {
            "output": {
                "message": {
                    "content": [{"text": "A concise receipt summary."}],
                }
            }
        }

        result = self.module.invoke_summary("Summarise this receipt")

        self.assertEqual(result, "A concise receipt summary.")
        request = self.module.bedrock.converse.call_args.kwargs
        self.assertEqual(
            request["inferenceConfig"],
            {"maxTokens": 700, "temperature": 0.2},
        )
        self.assertNotIn("topP", request["inferenceConfig"])

    def test_summary_falls_back_when_primary_model_access_is_unavailable(self):
        self.module.bedrock.reset_mock(return_value=True, side_effect=True)
        primary_error = ClientError(
            {
                "Error": {
                    "Code": "ResourceNotFoundException",
                    "Message": "Model use case details have not been submitted",
                }
            },
            "Converse",
        )
        fallback_response = {
            "output": {
                "message": {
                    "content": [{"text": "A Nova Pro fallback summary."}],
                }
            }
        }
        self.module.bedrock.converse.side_effect = [
            primary_error,
            fallback_response,
        ]

        with patch.object(self.module, "log_event") as log_event:
            result = self.module.invoke_summary("Summarise this receipt")

        self.assertEqual(result, "A Nova Pro fallback summary.")
        self.assertEqual(
            [
                call.kwargs["modelId"]
                for call in self.module.bedrock.converse.call_args_list
            ],
            [
                "us.anthropic.claude-sonnet-4-6",
                "amazon.nova-pro-v1:0",
            ],
        )
        log_event.assert_called_once_with(
            "bedrock_fallback_used",
            primaryModel="us.anthropic.claude-sonnet-4-6",
            fallbackModel="amazon.nova-pro-v1:0",
            errorCode="ResourceNotFoundException",
        )

    def test_expense_results_follow_service_next_tokens(self):
        self.module.textract.reset_mock()
        self.module.textract.get_expense_analysis.side_effect = [
            {
                "DocumentMetadata": {"Pages": 2},
                "ExpenseDocuments": [
                    {
                        "SummaryFields": [
                            {
                                "Type": {"Text": "VENDOR_NAME"},
                                "ValueDetection": {
                                    "Text": "Trainline",
                                    "Confidence": 98.4,
                                },
                            }
                        ]
                    }
                ],
                "NextToken": "next-page",
            },
            {
                "DocumentMetadata": {"Pages": 2},
                "ExpenseDocuments": [
                    {
                        "SummaryFields": [
                            {
                                "Type": {"Text": "TOTAL"},
                                "ValueDetection": {
                                    "Text": "25.00",
                                    "Confidence": 97.1,
                                },
                            }
                        ]
                    }
                ],
            },
        ]

        summary_fields, line_items, page_count = self.module.parse_expenses(
            "textract-job"
        )

        self.assertEqual(page_count, 2)
        self.assertEqual(line_items, [])
        self.assertEqual(
            [field["value"] for field in summary_fields],
            ["Trainline", "25.00"],
        )
        self.assertEqual(
            self.module.textract.get_expense_analysis.call_args_list[0].kwargs,
            {"JobId": "textract-job", "MaxResults": 20},
        )
        self.assertEqual(
            self.module.textract.get_expense_analysis.call_args_list[1].kwargs,
            {
                "JobId": "textract-job",
                "MaxResults": 20,
                "NextToken": "next-page",
            },
        )

    def test_document_text_results_follow_service_next_tokens(self):
        self.module.textract.reset_mock()
        self.module.textract.get_document_text_detection.side_effect = [
            {
                "DocumentMetadata": {"Pages": 2},
                "Blocks": [
                    {"BlockType": "LINE", "Page": 1, "Text": "First page"},
                    {"BlockType": "WORD", "Page": 1, "Text": "Ignored"},
                ],
                "NextToken": "next-page",
            },
            {
                "DocumentMetadata": {"Pages": 2},
                "Blocks": [
                    {"BlockType": "LINE", "Page": 2, "Text": "Second page"},
                ],
            },
        ]

        text, page_count = self.module.get_document_text("textract-job")

        self.assertEqual(text, "First page\nSecond page")
        self.assertEqual(page_count, 2)
        self.assertEqual(
            self.module.textract.get_document_text_detection.call_args_list[0].kwargs,
            {"JobId": "textract-job", "MaxResults": 1000},
        )
        self.assertEqual(
            self.module.textract.get_document_text_detection.call_args_list[1].kwargs,
            {
                "JobId": "textract-job",
                "MaxResults": 1000,
                "NextToken": "next-page",
            },
        )

    def test_collector_releases_claim_when_processing_fails(self):
        item = {
            "jobId": "job-123",
            "mode": "receipt",
            "status": "processing",
            "textractJobId": "textract-job",
        }
        with (
            patch.object(self.module, "find_job", return_value=item),
            patch.object(self.module, "claim_collection", return_value=True),
            patch.object(
                self.module,
                "collect_receipt",
                side_effect=RuntimeError("processing failed"),
            ),
            patch.object(self.module, "release_collection") as release_collection,
        ):
            with self.assertRaisesRegex(RuntimeError, "processing failed"):
                self.module.process_notification(
                    {"JobId": "textract-job", "Status": "SUCCEEDED"},
                    "request-123",
                )

        release_collection.assert_called_once_with("job-123", "textract-job")


class ResultsEncodingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_handler("results")

    def test_decimal_values_are_json_serializable(self):
        encoded = json.dumps(
            {"confidence": Decimal("91.25")},
            cls=self.module.DecimalEncoder,
        )
        self.assertEqual(json.loads(encoded), {"confidence": 91.25})

    def test_job_id_pattern_accepts_only_generated_references(self):
        self.assertTrue(self.module.JOB_ID_PATTERN.fullmatch("a" * 32))
        self.assertFalse(self.module.JOB_ID_PATTERN.fullmatch("../other-job"))


if __name__ == "__main__":
    unittest.main()
