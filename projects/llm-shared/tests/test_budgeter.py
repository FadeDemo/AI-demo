import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from llm_shared.budgeter import Budgeter, BudgetRejectedError, BudgetRejectionReason
from llm_shared.budgeter_factory import create_budgeter_for_profile
from llm_shared.message import Message
from llm_shared.model import ModelLimits, ModelRequest, PromptFormat
from llm_shared.model_profiles import DEEPSEEK_V41_FLASH_1017
from llm_shared.token_counter_factory import create_token_counter


class MessageEncoder:
    def encode_request(self, request: ModelRequest) -> str:
        message = request.input[0]
        assert isinstance(message, Message)
        return f"{message.role}:{message.content}"


class CharacterCounter:
    def count_tokens(self, text: str, add_special_tokens: bool = False) -> int:
        return len(text)


class BudgeterFactoryTests(unittest.TestCase):
    def test_unsupported_format_is_rejected_before_loading_tokenizer(self) -> None:
        profile = replace(DEEPSEEK_V41_FLASH_1017, prompt_format=PromptFormat.FAKE)
        tokenizer_adapter = Mock()
        with patch.dict(
            "sys.modules",
            {"llm_shared.adapter.huggingface_tokenizer": tokenizer_adapter},
        ):
            with self.assertRaisesRegex(ValueError, "Unsupported prompt format: fake"):
                create_budgeter_for_profile(profile, safety_margin_tokens=0)
            with self.assertRaisesRegex(ValueError, "Unsupported prompt format: fake"):
                create_token_counter(profile)

        tokenizer_adapter.load_huggingface_tokenizer.assert_not_called()


class BudgeterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.request = ModelRequest(
            input=[Message(role="user", content="你好")],
            reserved_output_tokens=10,
        )

    def test_checks_request_with_shared_interfaces(self) -> None:
        budgeter = Budgeter(
            token_counter=CharacterCounter(),
            model_limits=ModelLimits(context_window_tokens=50),
            safety_margin_tokens=5,
            request_encoder=MessageEncoder(),
        )

        result = budgeter.check(self.request)

        self.assertEqual(result.estimated_input_tokens, 7)
        self.assertEqual(result.reserved_output_tokens, 10)
        self.assertEqual(result.safety_margin_tokens, 5)
        self.assertEqual(result.remaining_tokens, 28)

    def test_rejects_request_exceeding_context_window(self) -> None:
        budgeter = Budgeter(
            token_counter=CharacterCounter(),
            model_limits=ModelLimits(context_window_tokens=21),
            safety_margin_tokens=5,
            request_encoder=MessageEncoder(),
        )

        with self.assertRaises(BudgetRejectedError) as caught:
            budgeter.check(self.request)

        self.assertEqual(
            caught.exception.reason, BudgetRejectionReason.CONTEXT_WINDOW_EXCEEDED
        )
