import unittest

from pydantic import ValidationError

from rag_knowledge_base.api import RetrievalRequest


class RetrievalRequestTests(unittest.TestCase):
    def test_accepts_both_methods_and_strips_question_whitespace(self) -> None:
        for method, k in (("keyword", 1), ("vector", 3)):
            with self.subTest(method=method, k=k):
                request = RetrievalRequest.model_validate(
                    {"question": "  认证失败还要重试吗？\n", "method": method, "k": k}
                )
                self.assertEqual(request.question, "认证失败还要重试吗？")
                self.assertEqual(request.method, method)
                self.assertEqual(request.k, k)

    def test_requires_each_field(self) -> None:
        valid = {"question": "超时", "method": "keyword", "k": 1}
        for field in valid:
            with self.subTest(missing=field):
                payload = valid.copy()
                del payload[field]
                with self.assertRaises(ValidationError) as caught:
                    RetrievalRequest.model_validate(payload)
                self.assertEqual(caught.exception.errors()[0]["loc"], (field,))

    def test_rejects_invalid_field_values(self) -> None:
        valid = {"question": "超时", "method": "keyword", "k": 1}
        for field, value in (
            ("question", ""),
            ("question", " \t\n"),
            ("method", "other"),
            ("k", 0),
            ("k", -1),
            ("k", True),
            ("k", "1"),
            ("k", 1.0),
            ("k", None),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises(ValidationError) as caught:
                    RetrievalRequest.model_validate({**valid, field: value})
                self.assertEqual(caught.exception.errors()[0]["loc"], (field,))
