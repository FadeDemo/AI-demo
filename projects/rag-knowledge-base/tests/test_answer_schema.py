import unittest
from importlib.resources import files

from jsonschema import Draft202012Validator
from llm_shared.structured_output.errors import ErrorCategory, StructuredOutputError
from llm_shared.structured_output.schema_validator import (
    load_schema_from_file,
    validate_schema,
)


class AnswerSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        schema_file = files("rag_knowledge_base").joinpath(
            "schemas", "answer.schema.json"
        )
        cls.schema = load_schema_from_file(schema_file)
        Draft202012Validator.check_schema(cls.schema)
        cls.validator = Draft202012Validator(cls.schema)

    def test_shared_validator_accepts_and_rejects_answer(self) -> None:
        answer = {
            "status": "answered",
            "statements": [{"text": "认证失败立即停止。", "evidence_ids": ["E1"]}],
        }
        self.assertIsNone(validate_schema(self.schema, answer))

        answer["statements"][0]["evidence_ids"] = []
        with self.assertRaises(StructuredOutputError) as error:
            validate_schema(self.schema, answer)
        self.assertEqual(
            error.exception.category, ErrorCategory.SCHEMA_VALIDATION_ERROR
        )
        self.assertEqual(error.exception.field_path, "statements.0.evidence_ids")

    def test_accepts_valid_answer_and_insufficient_evidence(self) -> None:
        cases = (
            {
                "status": "answered",
                "statements": [{"text": "认证失败立即停止。", "evidence_ids": ["E1"]}],
            },
            {"status": "insufficient_evidence", "statements": []},
            {
                "status": "answered",
                "statements": [
                    {"text": "认证失败立即停止。", "evidence_ids": ["E1", "E1"]},
                    {"text": "不可重试。", "evidence_ids": ["E1"]},
                ],
            },
        )
        for case in cases:
            with self.subTest(answer=case):
                self.assertTrue(self.validator.is_valid(case))

    def test_rejects_invalid_top_level_structure(self) -> None:
        cases = (
            [],
            {"statements": []},
            {"status": "answered"},
            {"status": "unknown", "statements": []},
            {"status": "answered", "statements": "not an array"},
            {"status": "answered", "statements": [], "extra": True},
        )
        for case in cases:
            with self.subTest(answer=case):
                self.assertFalse(self.validator.is_valid(case))

    def test_rejects_invalid_statements(self) -> None:
        cases = (
            "not an object",
            {"evidence_ids": ["E1"]},
            {"text": "answer"},
            {"text": "answer", "evidence_ids": ["E1"], "extra": True},
            {"text": "", "evidence_ids": ["E1"]},
            {"text": 1, "evidence_ids": ["E1"]},
            {"text": "answer", "evidence_ids": []},
            {"text": "answer", "evidence_ids": [""]},
            {"text": "answer", "evidence_ids": [1]},
        )
        for statement in cases:
            with self.subTest(statement=statement):
                answer = {"status": "answered", "statements": [statement]}
                self.assertFalse(self.validator.is_valid(answer))
