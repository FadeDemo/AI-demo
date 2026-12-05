import unittest
from importlib.util import find_spec
from unittest.mock import Mock, patch


@unittest.skipUnless(find_spec("transformers") is not None, "Transformers is optional")
class HuggingFaceTokenizerTests(unittest.TestCase):
    def test_load_uses_the_profile_repository_and_revision(self):
        from llm_shared.adapter.huggingface_tokenizer import load_huggingface_tokenizer
        from llm_shared.model_profiles import DEEPSEEK_V41_FLASH_1017

        tokenizer = Mock()
        with patch(
            "llm_shared.adapter.huggingface_tokenizer.AutoTokenizer.from_pretrained",
            return_value=tokenizer,
        ) as load:
            result = load_huggingface_tokenizer(DEEPSEEK_V41_FLASH_1017)

        self.assertIs(result, tokenizer)
        load.assert_called_once_with(
            DEEPSEEK_V41_FLASH_1017.repository,
            revision=DEEPSEEK_V41_FLASH_1017.revision,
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
