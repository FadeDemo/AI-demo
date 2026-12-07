"""解析结构化输出中的 JSON 文本。"""

import json
from typing import Any

from llm_shared.structured_output.errors import (
    ErrorCategory,
    StructuredOutputError,
)


def parse_json(json_text: str) -> Any:
    """将整段 JSON 文本解码为 Python 值，语法错误时抛出类别为 PARSE_ERROR 的 StructuredOutputError。"""
    try:
        return json.loads(json_text)
    except json.JSONDecodeError as e:
        raise StructuredOutputError(ErrorCategory.PARSE_ERROR) from e
