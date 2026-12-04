import unittest

from llm_shared.budgeter import Budgeter, BudgetRejectedError, BudgetRejectionReason
from llm_shared.message import Message
from llm_shared.model import ModelLimits, ModelRequest


class MessageEncoder:
    def encode_request(self, request: ModelRequest) -> str:
        message = request.input[0]
        assert isinstance(message, Message)
        return f"{message.role}:{message.content}"


class CharacterCounter:
    def count_tokens(self, text: str, add_special_tokens: bool = False) -> int:
        return len(text)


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
