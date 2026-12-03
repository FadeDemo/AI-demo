"""读取 JSON Schema，并校验数据的结构。"""

import json
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

from llm_shared.structured_output.errors import ErrorCategory, StructuredOutputError


def _field_path(error: ValidationError) -> str:
    path_parts = [str(part) for part in error.absolute_path]

    if error.validator == "required" and isinstance(error.instance, dict):
        missing_field = next(
            (field for field in error.validator_value if field not in error.instance),
            None,
        )
        if missing_field is not None:
            path_parts.append(missing_field)

    return ".".join(path_parts) if path_parts else "$"


def validate_schema(schema: dict, data: Any) -> None:
    if not isinstance(schema, dict):
        raise ValueError("Schema must be a dictionary.")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as e:
        raise StructuredOutputError(
            category=ErrorCategory.SCHEMA_VALIDATION_ERROR
        ) from e
    validator = Draft202012Validator(schema)
    try:
        validator.validate(data)
    except ValidationError as e:
        raise StructuredOutputError(
            category=ErrorCategory.SCHEMA_VALIDATION_ERROR,
            field_path=_field_path(e),
        ) from e


def load_schema_from_file(schema_file_path: str | Path | Traversable) -> Any:
    """从文件路径或包资源加载 JSON Schema。"""
    if not schema_file_path:
        raise ValueError("Schema file path must not be empty.")
    resource = (
        Path(schema_file_path)
        if isinstance(schema_file_path, str)
        else schema_file_path
    )
    with resource.open("r", encoding="utf-8") as file:
        return json.load(file)
