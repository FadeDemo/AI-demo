import unittest
from importlib.util import find_spec
from unittest.mock import Mock, patch

from llm_shared.adapter.fake_client import FakeClient
from llm_shared.config import ModelClientConfig
from llm_shared.message import Message
from llm_shared.model import ModelRequest
from llm_shared.model_profiles import DEEPSEEK_V41_FLASH_1017

from llm_terminal_assistant.budgeter_factory import create_budgeter
from llm_terminal_assistant.cli import send_conversation_turn
from llm_terminal_assistant.client_factory import create_model_client
from llm_terminal_assistant.config import ModelConfig
from llm_terminal_assistant.model import FAKE_MODEL_ID, FAKE_MODEL_PROFILE


def make_config(provider: str = "faked") -> ModelConfig:
    return ModelConfig(
        client=ModelClientConfig(api_key="", base_url="", model=FAKE_MODEL_ID),
        model_profile=FAKE_MODEL_PROFILE,
        provider=provider,
    )


class BudgeterFactoryTests(unittest.TestCase):
    def test_fake_model_path_is_fully_local(self):
        config = make_config()
        with patch.dict(
            "sys.modules",
            {
                "llm_shared.adapter.huggingface_tokenizer": None,
                "transformers": None,
            },
        ):
            budgeter = create_budgeter(config)
            client = create_model_client(config)
        self.assertIsInstance(client, FakeClient)
        response, trim_result = send_conversation_turn(
            client=client,
            budgeter=budgeter,
            system_message=Message(role="system", content="offline system"),
            completed_turns=[],
            current_user_message=Message(role="user", content="offline request"),
            reserved_output_tokens=config.default_reserved_output_tokens,
            min_reserved_recent_turns=config.min_reserved_recent_turns,
        )

        self.assertEqual(response.text, "This is a fake response")
        self.assertEqual(trim_result.retained_completed_turns, [])
        self.assertEqual(trim_result.dropped_completed_turns_count, 0)

    @unittest.skipUnless(
        find_spec("transformers") is not None, "Transformers is optional"
    )
    def test_real_profile_uses_shared_tokenizer_for_budget(self):
        config = ModelConfig(
            client=ModelClientConfig(api_key="", base_url="", model="deepseek-flash"),
            model_profile=DEEPSEEK_V41_FLASH_1017,
            provider="faked",
            safety_margin_tokens=0,
        )
        tokenizer = Mock()
        tokenizer.encode.return_value = [10, 20, 30]
        with patch(
            "llm_shared.adapter.huggingface_tokenizer.load_huggingface_tokenizer",
            return_value=tokenizer,
        ) as load:
            budgeter = create_budgeter(config)

        request = ModelRequest(
            input=[Message(role="user", content="TOKENIZER_SENTINEL")],
            reserved_output_tokens=20,
        )
        result = budgeter.check(request)

        load.assert_called_once_with(DEEPSEEK_V41_FLASH_1017)
        self.assertEqual(result.estimated_input_tokens, 3)
        self.assertEqual(result.safety_margin_tokens, config.safety_margin_tokens)
        tokenizer.encode.assert_called_once()
        self.assertIn("TOKENIZER_SENTINEL", tokenizer.encode.call_args.args[0])
        self.assertEqual(
            tokenizer.encode.call_args.kwargs, {"add_special_tokens": False}
        )

    def test_fake_model_rejects_non_fake_provider(self):
        with self.assertRaisesRegex(ValueError, "requires the faked provider"):
            create_budgeter(make_config(provider="openai"))


if __name__ == "__main__":
    unittest.main()
