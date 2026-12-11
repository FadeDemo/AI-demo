import unittest

from fastapi import HTTPException

from rag_knowledge_base.answer import AnswerResult, CitedStatement
from rag_knowledge_base.api import to_answer_response
from rag_knowledge_base.chunking import Chunk


class AnswerResponseTests(unittest.TestCase):
    def test_returns_answer_with_its_citation(self) -> None:
        text = "认证失败立即停止。"
        chunk = Chunk("c1", "D1", "v1", "请求处理", "requests.md", 0, len(text), text)
        answer = AnswerResult("answered", [CitedStatement(text, [("E1", chunk)])])

        result = to_answer_response(answer)

        self.assertIs(result, answer)
        self.assertEqual(result.status, "answered")
        self.assertEqual(result.statements, [CitedStatement(text, [("E1", chunk)])])

    def test_returns_insufficient_evidence_as_a_normal_result(self) -> None:
        answer = AnswerResult("insufficient_evidence", [])
        self.assertIs(to_answer_response(answer), answer)
        self.assertEqual(answer, AnswerResult("insufficient_evidence", []))

    def test_technical_failures_raise_502_with_their_own_status(self) -> None:
        for status in ("model_call_failed", "generation_validation_failed"):
            with self.subTest(status=status):
                with self.assertRaises(HTTPException) as caught:
                    to_answer_response(AnswerResult(status, []))
                self.assertEqual(caught.exception.status_code, 502)
                self.assertEqual(caught.exception.detail, status)
