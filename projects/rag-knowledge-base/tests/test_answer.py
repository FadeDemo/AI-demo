import unittest

from llm_shared.adapter.fake_client import FakeClient
from llm_shared.config import ModelClientConfig
from llm_shared.model import (
    ModelResponse,
    ModelResponseEndReason,
    ModelResponseIncompleteDetails,
)
from llm_shared.structured_output.errors import ErrorCategory, StructuredOutputError

from rag_knowledge_base.answer import (
    classify_candidate_response,
    generate_candidate_answer,
    parse_candidate_answer,
    validate_answer_rules,
)
from rag_knowledge_base.answer_request import build_answer_request
from rag_knowledge_base.chunking import prepare_chunks
from rag_knowledge_base.document import Document


class GenerateCandidateAnswerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = ModelClientConfig(api_key="", base_url="", model="fake")

    def test_empty_evidence_returns_none_without_sending(self) -> None:
        client = FakeClient(self.config)

        result = generate_candidate_answer("最多重试几次？", {}, 400, client)

        self.assertIsNone(result)
        self.assertEqual(client.requests, [])

    def test_sends_selected_evidence_in_one_request_and_returns_original_response(
        self,
    ) -> None:
        question = "只读查询有哪些重试规则？"
        retry, stop = prepare_chunks(
            [
                Document("D1", "重试", "首次失败后最多再试两次。", "docs/D1"),
                Document("D2", "认证", "认证失败立即停止。", "docs/D2"),
            ],
            "v1",
            chunk_size=100,
            overlap=0,
        )
        evidence = {"E1": retry, "E2": stop}
        expected_request = build_answer_request(question, evidence, 256)
        response = ModelResponse(
            text='{"status":',
            reason=ModelResponseEndReason.REQUEST_INCOMPLETE,
            usage=None,
            incomplete_details=ModelResponseIncompleteDetails(
                reason="max_output_tokens"
            ),
        )
        client = FakeClient(self.config, scripted_responses=[response])

        result = generate_candidate_answer(question, evidence, 256, client)

        self.assertEqual(client.requests, [expected_request])
        self.assertIs(result, response)


class ClassifyCandidateResponseTests(unittest.TestCase):
    def test_classifies_by_end_reason_regardless_of_json_completeness(self) -> None:
        expected_by_reason = {
            ModelResponseEndReason.COMPLETED_NORMALLY: "ready_to_parse",
            ModelResponseEndReason.REQUEST_INCOMPLETE: "generation_validation_failed",
        }
        for reason in ModelResponseEndReason:
            expected = expected_by_reason.get(reason, "model_call_failed")
            for text in (
                '{"status":"insufficient_evidence","statements":[]}',
                '{"status":',
            ):
                with self.subTest(reason=reason, text=text):
                    response = ModelResponse(text=text, reason=reason, usage=None)
                    self.assertEqual(classify_candidate_response(response), expected)


class ParseCandidateAnswerTests(unittest.TestCase):
    def test_returns_answer_with_its_statements(self) -> None:
        text = (
            '{"status":"answered","statements":'
            '[{"text":"认证失败立即停止。","evidence_ids":["E1"]}]}'
        )

        self.assertEqual(
            parse_candidate_answer(text),
            {
                "status": "answered",
                "statements": [{"text": "认证失败立即停止。", "evidence_ids": ["E1"]}],
            },
        )

    def test_reports_parse_error_for_incomplete_json(self) -> None:
        with self.assertRaises(StructuredOutputError) as caught:
            parse_candidate_answer('{"status":')
        self.assertEqual(caught.exception.category, ErrorCategory.PARSE_ERROR)

    def test_reports_schema_error_for_missing_statements(self) -> None:
        with self.assertRaises(StructuredOutputError) as caught:
            parse_candidate_answer('{"status":"answered"}')
        self.assertEqual(
            caught.exception.category, ErrorCategory.SCHEMA_VALIDATION_ERROR
        )
        self.assertEqual(caught.exception.field_path, "statements")


class ValidateAnswerRulesTests(unittest.TestCase):
    def test_accepts_insufficient_evidence_with_no_statements(self) -> None:
        data = {"status": "insufficient_evidence", "statements": []}
        self.assertIsNone(validate_answer_rules(data, {"E1"}))

    def test_rejects_statement_count_inconsistent_with_status(self) -> None:
        statement = {"text": "认证失败立即停止。", "evidence_ids": ["E1"]}
        for status, statements in (
            ("answered", []),
            ("insufficient_evidence", [statement]),
        ):
            with self.subTest(status=status):
                data = {"status": status, "statements": statements}
                with self.assertRaises(StructuredOutputError) as caught:
                    validate_answer_rules(data, {"E1"})
                self.assertEqual(
                    caught.exception.category,
                    ErrorCategory.BUSINESS_RULE_VALIDATION_ERROR,
                )
                self.assertEqual(caught.exception.field_path, "statements")

    def test_checks_every_citation_against_the_sent_evidence_ids(self) -> None:
        data = {
            "status": "answered",
            "statements": [
                {"text": "认证失败立即停止。", "evidence_ids": ["E1"]},
                {"text": "仅对只读查询重试。", "evidence_ids": ["E1", "E9"]},
            ],
        }
        self.assertIsNone(validate_answer_rules(data, {"E1", "E9"}))

        with self.assertRaises(StructuredOutputError) as caught:
            validate_answer_rules(data, {"E1"})
        self.assertEqual(
            caught.exception.category, ErrorCategory.BUSINESS_RULE_VALIDATION_ERROR
        )
        self.assertEqual(caught.exception.field_path, "statements.1.evidence_ids")
