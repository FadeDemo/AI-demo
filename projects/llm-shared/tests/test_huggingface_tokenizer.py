import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import Mock, patch

from llm_shared._vendor.deepseek_ai.deepseek_v41_1214 import (
    encoding_dsv41_1214 as encoding,
)
from llm_shared.budgeter_factory import create_budgeter_for_profile
from llm_shared.message import Message
from llm_shared.model import ModelRequest
from llm_shared.model_profiles import (
    DEEPSEEK_V4_FLASH,
    DEEPSEEK_V41_FLASH,
    DEEPSEEK_V41_FLASH_1017,
    DEEPSEEK_V41_FLASH_1214,
)
from llm_shared.token_counter_factory import create_token_counter
from llm_shared.tools.protocol import ToolCallRequest, ToolCallResult


@unittest.skipUnless(find_spec("transformers") is not None, "Transformers is optional")
class HuggingFaceTokenizerTests(unittest.TestCase):
    def test_load_uses_the_profile_repository_and_revision(self):
        from llm_shared.adapter.huggingface_tokenizer import load_huggingface_tokenizer

        tokenizer = Mock()
        with patch(
            "llm_shared.adapter.huggingface_tokenizer.AutoTokenizer.from_pretrained",
            return_value=tokenizer,
        ) as load:
            for profile in (DEEPSEEK_V41_FLASH_1017, DEEPSEEK_V41_FLASH_1214):
                with self.subTest(profile=profile.profile_id):
                    result = load_huggingface_tokenizer(profile)
                    self.assertIs(result, tokenizer)
                    load.assert_called_once_with(
                        profile.repository, revision=profile.revision
                    )
                    load.reset_mock()

    def test_earlier_prompt_formats_use_tokenizer_encode(self):
        for profile in (DEEPSEEK_V4_FLASH, DEEPSEEK_V41_FLASH, DEEPSEEK_V41_FLASH_1017):
            with (
                self.subTest(profile=profile.profile_id),
                patch(
                    "llm_shared.adapter.huggingface_tokenizer.load_huggingface_tokenizer"
                ) as load,
            ):
                load.return_value.encode.return_value = [10, 20]
                counter = create_token_counter(profile)
                self.assertEqual(counter.count_tokens("encoded request"), 2)
                load.assert_called_once_with(profile)
                load.return_value.encode.assert_called_once_with(
                    "encoded request", add_special_tokens=False
                )

    def test_count_tokens_passes_special_token_option_to_tokenizer(self):
        from llm_shared.adapter.huggingface_tokenizer import HuggingFaceTokenCounter

        tokenizer = Mock()
        tokenizer.encode.return_value = [10, 20, 30]
        counter = HuggingFaceTokenCounter(tokenizer=tokenizer)

        self.assertEqual(counter.count_tokens("你好"), 3)
        tokenizer.encode.assert_called_once_with("你好", add_special_tokens=False)

        tokenizer.encode.reset_mock()
        self.assertEqual(counter.count_tokens("你好", add_special_tokens=True), 3)
        tokenizer.encode.assert_called_once_with("你好", add_special_tokens=True)


@unittest.skipUnless(find_spec("transformers") is not None, "Transformers is optional")
class Flash1214BudgetTests(unittest.TestCase):
    def setUp(self):
        from tokenizers import Tokenizer, models

        # No merges: each literal character costs one token, each control costs one.
        backend = Tokenizer(
            models.BPE(vocab={"[UNK]": 0}, merges=[], unk_token="[UNK]")
        )
        backend.add_special_tokens(
            [
                encoding.bos_token,
                encoding.eos_token,
                encoding.USER_SP_TOKEN,
                encoding.ASSISTANT_SP_TOKEN,
                encoding.thinking_end_token,
                encoding.dsml_token,
            ]
        )
        with patch(
            "llm_shared.adapter.huggingface_tokenizer.load_huggingface_tokenizer",
            return_value=SimpleNamespace(backend_tokenizer=backend),
        ):
            self.budgeter = create_budgeter_for_profile(
                DEEPSEEK_V41_FLASH_1214, safety_margin_tokens=0
            )

    def test_only_template_markers_count_as_controls(self):
        marker = encoding.USER_SP_TOKEN
        request = ModelRequest(
            input=[Message("user", marker)],
            reasoning_effort="none",
            reserved_output_tokens=10,
        )
        # BOS, user, assistant and end-of-thinking delimiters plus literal content.
        self.assertEqual(
            self.budgeter.check(request).estimated_input_tokens, 4 + len(marker)
        )

    def test_tool_result_marker_is_counted_as_literal_text(self):
        def count(output: str) -> int:
            request = ModelRequest(
                input=[
                    Message("user", "check"),
                    ToolCallRequest("c1", "check", "{}"),
                    ToolCallResult("c1", output),
                ],
                reasoning_effort="none",
                reserved_output_tokens=10,
            )
            return self.budgeter.check(request).estimated_input_tokens

        marker = encoding.ASSISTANT_SP_TOKEN
        self.assertEqual(count(marker) - count(""), len(marker))

    def test_prompt_counter_rejects_lost_boundaries_or_extra_special_tokens(self):
        counter = self.budgeter.token_counter
        with self.assertRaisesRegex(TypeError, "intact prompt"):
            counter.count_tokens("plain string")
        with self.assertRaisesRegex(ValueError, "already includes"):
            counter.count_tokens("plain string", add_special_tokens=True)
