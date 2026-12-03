import io
import unittest
from zipfile import Path as ZipPath
from zipfile import ZipFile

from llm_shared.structured_output.errors import ErrorCategory, StructuredOutputError
from llm_shared.structured_output.schema_validator import (
    load_schema_from_file,
    validate_schema,
)


class SchemaValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                        "required": ["name"],
                    },
                }
            },
            "required": ["items"],
        }

    def test_valid_data_passes(self) -> None:
        self.assertIsNone(validate_schema(self.schema, {"items": [{"name": "one"}]}))

    def test_invalid_data_reports_nested_field_path(self) -> None:
        cases = (({}, "items.0.name"), ({"name": 1}, "items.0.name"))
        for item, path in cases:
            with (
                self.subTest(item=item),
                self.assertRaises(StructuredOutputError) as error,
            ):
                validate_schema(self.schema, {"items": [item]})
            self.assertEqual(
                error.exception.category, ErrorCategory.SCHEMA_VALIDATION_ERROR
            )
            self.assertEqual(error.exception.field_path, path)

    def test_invalid_schema_reports_schema_error(self) -> None:
        with self.assertRaises(StructuredOutputError) as error:
            validate_schema({"type": "invalid"}, {})
        self.assertEqual(
            error.exception.category, ErrorCategory.SCHEMA_VALIDATION_ERROR
        )
        self.assertIsNone(error.exception.field_path)

    def test_non_dictionary_schema_and_empty_path_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Schema must be a dictionary"):
            validate_schema([], {})
        with self.assertRaisesRegex(ValueError, "Schema file path must not be empty"):
            load_schema_from_file("")

    def test_loads_schema_from_package_like_resource(self) -> None:
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("schemas/answer.json", '{"type": "object"}')
        buffer.seek(0)
        with ZipFile(buffer) as archive:
            resource = ZipPath(archive, "schemas/answer.json")
            self.assertEqual(load_schema_from_file(resource), {"type": "object"})
