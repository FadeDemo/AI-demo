"""结构化输出验证过程中的通用错误类别。"""

from enum import StrEnum


class ErrorCategory(StrEnum):
    """错误类别枚举。"""

    PARSE_ERROR = "parse_error"
    SCHEMA_VALIDATION_ERROR = "schema_validation_error"
    BUSINESS_RULE_VALIDATION_ERROR = "business_rule_validation_error"


class StructuredOutputError(Exception):
    """携带验证错误类别与可选字段路径，不保存完整模型输出。"""

    def __init__(self, category: ErrorCategory, field_path: str | None = None):
        message: str = f"{category}"
        if field_path:
            message += f" at {field_path}"
        super().__init__(message)
        self.category = category
        self.field_path = field_path
