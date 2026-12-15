import unittest

from llm_shared.adapter.deepseek_prompt_encoder import DeepSeekRequestEncoder
from llm_shared.budgeter import (
    Budgeter,
    BudgetRejectedError,
    BudgetRejectionReason,
)
from llm_shared.message import Message
from llm_shared.model import ModelLimits, ModelRequest
from llm_shared.model_profiles import (
    DEEPSEEK_V4_FLASH,
    DEEPSEEK_V41_FLASH,
    DEEPSEEK_V41_FLASH_1017,
    DEEPSEEK_V41_FLASH_1214,
)
from llm_shared.request_encoder_factory import create_request_encoder
from llm_shared.tools.definition import ToolDefinition
from llm_shared.tools.protocol import ToolCallRequest, ToolCallResult


class FixedTokenCounter:
    def __init__(self, token_count: int):
        self.token_count = token_count
        self.received_texts: list[str] = []

    def count_tokens(
        self,
        text: str,
        add_special_tokens: bool = False,
    ) -> int:
        self.received_texts.append(text)
        return self.token_count


class StubRequestEncoder:
    def __init__(self, encoded_request: str = "encoded-request"):
        self.encoded_request = encoded_request
        self.requests: list[ModelRequest] = []

    def encode_request(self, request: ModelRequest) -> str:
        self.requests.append(request)
        return self.encoded_request


def make_request(reserved_output_tokens: int = 20) -> ModelRequest:
    return ModelRequest(
        input=[
            Message(role="system", content="system instruction"),
            Message(role="user", content="user question"),
        ],
        reserved_output_tokens=reserved_output_tokens,
    )


def make_budgeter(
    estimated_input_tokens: int,
    *,
    model_limits: ModelLimits | None = None,
    safety_margin_tokens: int = 10,
) -> tuple[Budgeter, FixedTokenCounter, StubRequestEncoder]:
    counter = FixedTokenCounter(estimated_input_tokens)
    encoder = StubRequestEncoder()
    budgeter = Budgeter(
        token_counter=counter,
        request_encoder=encoder,
        model_limits=model_limits
        or ModelLimits(
            context_window_tokens=100,
            max_input_tokens=80,
            max_output_tokens=30,
        ),
        safety_margin_tokens=safety_margin_tokens,
    )
    return budgeter, counter, encoder


class BudgeterTests(unittest.TestCase):
    def test_ultra_budget_encoding_matches_max_for_1017_and_1214(self):
        for profile in (DEEPSEEK_V41_FLASH_1017, DEEPSEEK_V41_FLASH_1214):
            with self.subTest(profile=profile.profile_id):
                counter = FixedTokenCounter(10)
                budgeter = Budgeter(
                    token_counter=counter,
                    request_encoder=create_request_encoder(profile),
                    model_limits=profile.limit,
                    safety_margin_tokens=0,
                )
                requests = [
                    ModelRequest(
                        input=[Message("user", "QUESTION_SENTINEL")],
                        reserved_output_tokens=20,
                        reasoning_effort=effort,
                    )
                    for effort in ("ultra", "max")
                ]

                for request in requests:
                    result = budgeter.check(request)
                    self.assertEqual(result.estimated_input_tokens, 10)

                self.assertEqual(len(counter.received_texts), 2)
                self.assertEqual(counter.received_texts[0], counter.received_texts[1])
                self.assertIn("Reasoning Effort: 100", counter.received_texts[0])
                self.assertIn("QUESTION_SENTINEL", counter.received_texts[0])
                self.assertEqual(requests[0].reasoning_effort, "ultra")

    def test_deepseek_profiles_use_separate_shared_encoder_versions(self):
        from llm_shared._vendor.deepseek_ai.deepseek_v4 import (
            encode_messages as v4_encode,
        )
        from llm_shared._vendor.deepseek_ai.deepseek_v41 import (
            encode_messages as old_encode,
        )
        from llm_shared._vendor.deepseek_ai.deepseek_v41_1017 import (
            encode_messages as encode_1017,
        )
        from llm_shared._vendor.deepseek_ai.deepseek_v41_1214 import (
            encode_messages as encode_1214,
        )

        for profile, expected_encoder in (
            (DEEPSEEK_V4_FLASH, v4_encode),
            (DEEPSEEK_V41_FLASH, old_encode),
            (DEEPSEEK_V41_FLASH_1017, encode_1017),
            (DEEPSEEK_V41_FLASH_1214, encode_1214),
        ):
            with self.subTest(profile=profile.profile_id):
                encoder = create_request_encoder(profile)
                self.assertIsInstance(encoder, DeepSeekRequestEncoder)
                self.assertIs(encoder.deepseek_message_encoder, expected_encoder)

        self.assertEqual(len({v4_encode, old_encode, encode_1017, encode_1214}), 4)

    def test_empty_input_is_rejected_before_encoding_or_counting(self):
        for tools in ([], [ToolDefinition("clock", "Read clock", {"type": "object"})]):
            with self.subTest(tools=tools):
                request = ModelRequest(input=[], reserved_output_tokens=20, tools=tools)
                budgeter, counter, encoder = make_budgeter(estimated_input_tokens=10)

                with self.assertRaisesRegex(
                    ValueError, "Request input cannot be empty"
                ):
                    budgeter.check(request)

                self.assertEqual(encoder.requests, [])
                self.assertEqual(counter.received_texts, [])

    def test_message_with_empty_content_is_allowed(self):
        request = ModelRequest(input=[Message("user", "")], reserved_output_tokens=20)
        budgeter, counter, encoder = make_budgeter(estimated_input_tokens=10)

        result = budgeter.check(request)

        self.assertEqual(result.estimated_input_tokens, 10)
        self.assertEqual(encoder.requests, [request])
        self.assertEqual(counter.received_texts, [encoder.encoded_request])

    def test_real_encoders_include_tool_definition_call_and_result_in_budget(self):
        request = ModelRequest(
            input=[
                Message("user", "QUESTION_SENTINEL"),
                ToolCallRequest(
                    "call-1", "lookup_clock", '{"timezone":"UTC_SENTINEL"}'
                ),
                Message("assistant", "CHECKING_SENTINEL"),
                ToolCallResult("call-1", "RESULT_SENTINEL"),
            ],
            reserved_output_tokens=20,
            tools=[
                ToolDefinition(
                    "lookup_clock",
                    "DESCRIPTION_SENTINEL",
                    {
                        "type": "object",
                        "properties": {
                            "timezone": {
                                "type": "string",
                                "description": "SCHEMA_SENTINEL",
                                "minLength": 1,
                            }
                        },
                        "required": ["timezone"],
                        "additionalProperties": False,
                    },
                )
            ],
        )
        for profile in (
            DEEPSEEK_V4_FLASH,
            DEEPSEEK_V41_FLASH,
            DEEPSEEK_V41_FLASH_1017,
            DEEPSEEK_V41_FLASH_1214,
        ):
            with self.subTest(profile=profile.profile_id):
                counter = FixedTokenCounter(10)
                budgeter = Budgeter(
                    token_counter=counter,
                    request_encoder=create_request_encoder(profile),
                    model_limits=ModelLimits(context_window_tokens=100),
                    safety_margin_tokens=0,
                )

                result = budgeter.check(request)

                self.assertEqual(result.estimated_input_tokens, 10)
                self.assertEqual(len(counter.received_texts), 1)
                encoded_request = counter.received_texts[0]
                for sentinel in (
                    "QUESTION_SENTINEL",
                    "CHECKING_SENTINEL",
                    "DESCRIPTION_SENTINEL",
                    "SCHEMA_SENTINEL",
                    "UTC_SENTINEL",
                    "RESULT_SENTINEL",
                ):
                    self.assertEqual(encoded_request.count(sentinel), 1)
                self.assertIn("minLength", encoded_request)
                self.assertIn("required", encoded_request)
                self.assertIn("additionalProperties", encoded_request)
                self.assertIn(
                    "<tool_result>RESULT_SENTINEL</tool_result>", encoded_request
                )

    def test_budgeted_request_returns_result(self):
        request = make_request()
        budgeter, counter, encoder = make_budgeter(estimated_input_tokens=60)

        result = budgeter.check(request)

        self.assertEqual(result.estimated_input_tokens, 60)
        self.assertEqual(result.remaining_tokens, 10)
        self.assertEqual(encoder.requests, [request])
        self.assertEqual(counter.received_texts, [encoder.encoded_request])

    def test_zero_remaining_tokens_is_allowed(self):
        request = make_request()
        budgeter, _, _ = make_budgeter(estimated_input_tokens=70)

        result = budgeter.check(request)

        self.assertEqual(result.remaining_tokens, 0)

    def test_context_window_excess_is_rejected(self):
        request = make_request()
        budgeter, _, _ = make_budgeter(estimated_input_tokens=71)

        with self.assertRaises(BudgetRejectedError) as caught:
            budgeter.check(request)

        self.assertEqual(
            caught.exception.reason,
            BudgetRejectionReason.CONTEXT_WINDOW_EXCEEDED,
        )

    def test_max_input_excess_is_rejected(self):
        request = make_request()
        limits = ModelLimits(
            context_window_tokens=100,
            max_input_tokens=50,
            max_output_tokens=30,
        )
        budgeter, _, _ = make_budgeter(51, model_limits=limits)

        with self.assertRaises(BudgetRejectedError) as caught:
            budgeter.check(request)

        self.assertEqual(
            caught.exception.reason,
            BudgetRejectionReason.MAX_INPUT_EXCEEDED,
        )

    def test_max_output_excess_is_rejected(self):
        request = make_request(reserved_output_tokens=31)
        budgeter, _, _ = make_budgeter(estimated_input_tokens=20)

        with self.assertRaises(BudgetRejectedError) as caught:
            budgeter.check(request)

        self.assertEqual(
            caught.exception.reason,
            BudgetRejectionReason.MAX_OUTPUT_EXCEEDED,
        )

    def test_negative_limits_are_rejected(self):
        cases = (
            (
                "context window",
                ModelLimits(-1, max_input_tokens=80, max_output_tokens=30),
                20,
                10,
            ),
            (
                "reserved output",
                ModelLimits(100, max_input_tokens=80, max_output_tokens=30),
                -1,
                10,
            ),
            (
                "safety margin",
                ModelLimits(100, max_input_tokens=80, max_output_tokens=30),
                20,
                -1,
            ),
            (
                "max input",
                ModelLimits(100, max_input_tokens=-1, max_output_tokens=30),
                20,
                10,
            ),
            (
                "max output",
                ModelLimits(100, max_input_tokens=80, max_output_tokens=-1),
                20,
                10,
            ),
        )

        for name, limits, reserved_output_tokens, safety_margin_tokens in cases:
            with self.subTest(name=name):
                request = make_request(reserved_output_tokens)
                budgeter, _, _ = make_budgeter(
                    20,
                    model_limits=limits,
                    safety_margin_tokens=safety_margin_tokens,
                )

                with self.assertRaises(BudgetRejectedError) as caught:
                    budgeter.check(request)

                self.assertEqual(
                    caught.exception.reason,
                    BudgetRejectionReason.NEGATIVE_LIMIT,
                )

    def test_real_encoder_includes_system_message_and_message_wrappers(self):
        request = ModelRequest(
            input=[
                Message(role="system", content="SYSTEM_SENTINEL"),
                Message(role="user", content="USER_SENTINEL"),
            ],
            reserved_output_tokens=20,
        )
        estimated_input_tokens = 10
        separator = "\N{FULLWIDTH VERTICAL LINE}"

        for profile in (
            DEEPSEEK_V4_FLASH,
            DEEPSEEK_V41_FLASH,
            DEEPSEEK_V41_FLASH_1017,
            DEEPSEEK_V41_FLASH_1214,
        ):
            with self.subTest(profile=profile.profile_id):
                counter = FixedTokenCounter(estimated_input_tokens)
                budgeter = Budgeter(
                    token_counter=counter,
                    request_encoder=create_request_encoder(profile),
                    model_limits=ModelLimits(context_window_tokens=100),
                    safety_margin_tokens=0,
                )

                result = budgeter.check(request)

                self.assertEqual(result.estimated_input_tokens, estimated_input_tokens)
                self.assertEqual(len(counter.received_texts), 1)
                encoded_request = counter.received_texts[0]
                self.assertIn("SYSTEM_SENTINEL", encoded_request)
                self.assertIn(
                    f"<{separator}User{separator}>USER_SENTINEL", encoded_request
                )
                self.assertIn(f"<{separator}Assistant{separator}>", encoded_request)


if __name__ == "__main__":
    unittest.main()
