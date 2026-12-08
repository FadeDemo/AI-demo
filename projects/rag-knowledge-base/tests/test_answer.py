import unittest
from unittest.mock import Mock

from llm_shared.adapter.fake_client import FakeClient
from llm_shared.budgeter import Budgeter, BudgetRejectionReason
from llm_shared.config import ModelClientConfig
from llm_shared.model import (
    ModelLimits,
    ModelResponse,
    ModelResponseEndReason,
    ModelResponseIncompleteDetails,
)
from llm_shared.request_encoder import RequestEncoder
from llm_shared.structured_output.errors import ErrorCategory, StructuredOutputError
from llm_shared.token_counter import TokenCounter

from rag_knowledge_base.answer import (
    AnswerResult,
    CitedStatement,
    answer_from_evidence,
    answer_with_keywords,
    build_cited_statements,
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


class BuildCitedStatementsTests(unittest.TestCase):
    def setUp(self) -> None:
        retry_rule = "最多重试两次。"
        document = Document("D1", "请求规则", retry_rule + "认证失败停止。", "docs/D1")
        self.retry, self.auth = prepare_chunks(
            [document], "v1", chunk_size=len(retry_rule), overlap=0
        )
        self.evidence = {"E1": self.retry, "E2": self.auth}

    def test_resolves_only_cited_chunks_in_statement_and_citation_order(self) -> None:
        data = {
            "status": "answered",
            "statements": [
                {"text": "认证失败时应停止。", "evidence_ids": ["E2"]},
                {
                    "text": "认证失败应停止，最多重试两次。",
                    "evidence_ids": ["E2", "E1"],
                },
            ],
        }

        self.assertEqual(
            build_cited_statements(data, self.evidence),
            [
                CitedStatement("认证失败时应停止。", [("E2", self.auth)]),
                CitedStatement(
                    "认证失败应停止，最多重试两次。",
                    [("E2", self.auth), ("E1", self.retry)],
                ),
            ],
        )

    def test_insufficient_evidence_returns_no_cited_statements(self) -> None:
        data = {"status": "insufficient_evidence", "statements": []}

        self.assertEqual(build_cited_statements(data, self.evidence), [])


class AnswerFromEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = ModelClientConfig(api_key="", base_url="", model="fake")
        self.question = "认证失败后还要重试吗？"
        retry, auth = prepare_chunks(
            [
                Document("D1", "重试", "只读查询最多重试两次。", "docs/D1"),
                Document("D2", "认证", "认证失败立即停止。", "docs/D2"),
            ],
            "v1",
            chunk_size=100,
            overlap=0,
        )
        self.evidence = {"E1": retry, "E2": auth}
        self.answer_text = (
            '{"status":"answered","statements":'
            '[{"text":"应停止重试。","evidence_ids":["E2"]}]}'
        )

    def answer_with_response(
        self,
        text: str,
        reason: ModelResponseEndReason = ModelResponseEndReason.COMPLETED_NORMALLY,
    ) -> AnswerResult:
        response = ModelResponse(text=text, reason=reason, usage=None)
        client = FakeClient(self.config, scripted_responses=[response])

        result = answer_from_evidence(self.question, self.evidence, 256, client)

        self.assertEqual(
            client.requests, [build_answer_request(self.question, self.evidence, 256)]
        )
        return result

    def test_no_selected_evidence_skips_generation(self) -> None:
        client = FakeClient(self.config, scripted_responses=[])

        result = answer_from_evidence(self.question, {}, 256, client)

        self.assertEqual(result, AnswerResult("insufficient_evidence", []))
        self.assertEqual(client.requests, [])

    def test_returns_the_model_status_and_only_the_cited_evidence(self) -> None:
        self.assertEqual(
            self.answer_with_response(self.answer_text),
            AnswerResult(
                "answered",
                [CitedStatement("应停止重试。", [("E2", self.evidence["E2"])])],
            ),
        )
        self.assertEqual(
            self.answer_with_response(
                '{"status":"insufficient_evidence","statements":[]}'
            ),
            AnswerResult("insufficient_evidence", []),
        )

    def test_rejects_invalid_candidate_answers(self) -> None:
        for case, text in (
            ("malformed JSON", '{"status":'),
            ("missing field", '{"status":"answered"}'),
            ("empty answered result", '{"status":"answered","statements":[]}'),
            ("unknown citation", self.answer_text.replace('"E2"', '"E9"')),
        ):
            with self.subTest(case=case):
                self.assertEqual(
                    self.answer_with_response(text),
                    AnswerResult("generation_validation_failed", []),
                )

    def test_end_reason_takes_precedence_over_valid_answer_text(self) -> None:
        for reason, expected_status in (
            (ModelResponseEndReason.REQUEST_INCOMPLETE, "generation_validation_failed"),
            (ModelResponseEndReason.CONNECTION_TIMEOUT, "model_call_failed"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(
                    self.answer_with_response(self.answer_text, reason),
                    AnswerResult(expected_status, []),
                )


class AnswerWithKeywordsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.question = "认证失败怎么办？"
        self.chunks = prepare_chunks(
            [
                Document("D1", "日志", "记录运行耗时。", "docs/logs"),
                Document("D2", "认证", "认证信息来自配置。", "docs/config"),
                Document("D3", "认证失败", "认证失败立即停止。", "docs/auth"),
            ],
            "v1",
            chunk_size=100,
            overlap=0,
        )
        self.auth_chunk = self.chunks[2]
        self.expected_request = build_answer_request(
            self.question, {"E1": self.auth_chunk}, 256
        )
        self.config = ModelClientConfig(api_key="", base_url="", model="fake")
        self.encoder = Mock(spec=RequestEncoder)
        self.encoder.encode_request.side_effect = lambda request: "\n".join(
            message.content for message in request.input
        )
        counter = Mock(spec=TokenCounter)
        counter.count_tokens.side_effect = len
        self.budgeter = Budgeter(
            token_counter=counter,
            model_limits=ModelLimits(context_window_tokens=8192),
            safety_margin_tokens=0,
            request_encoder=self.encoder,
        )

    def test_sends_and_cites_the_top_keyword_match(self) -> None:
        response = ModelResponse(
            text='{"status":"answered","statements":[{"text":"应停止重试。","evidence_ids":["E1"]}]}',
            reason=ModelResponseEndReason.COMPLETED_NORMALLY,
            usage=None,
        )
        client = FakeClient(self.config, scripted_responses=[response])

        result = answer_with_keywords(
            self.question, self.chunks, 1, 256, self.budgeter, client
        )

        self.encoder.encode_request.assert_called_once_with(self.expected_request)
        self.assertEqual(client.requests, [self.expected_request])
        self.assertEqual(
            result,
            AnswerResult(
                "answered", [CitedStatement("应停止重试。", [("E1", self.auth_chunk)])]
            ),
        )

    def test_skips_generation_when_the_keyword_match_exceeds_the_input_budget(
        self,
    ) -> None:
        self.budgeter.model_limits = ModelLimits(
            context_window_tokens=8192, max_input_tokens=1
        )
        client = FakeClient(self.config, scripted_responses=[])

        with self.assertLogs("rag_knowledge_base.evidence", level="INFO") as logs:
            result = answer_with_keywords(
                self.question, self.chunks, 1, 256, self.budgeter, client
            )

        self.encoder.encode_request.assert_called_once_with(self.expected_request)
        self.assertTrue(
            any(
                self.auth_chunk.chunk_id in message
                and BudgetRejectionReason.MAX_INPUT_EXCEEDED.value in message
                for message in logs.output
            )
        )
        self.assertEqual(result, AnswerResult("insufficient_evidence", []))
        self.assertEqual(client.requests, [])
