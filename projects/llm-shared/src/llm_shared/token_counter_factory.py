from llm_shared.model import ModelProfile, PromptFormat
from llm_shared.token_counter import TokenCounter


def create_token_counter(model_profile: ModelProfile) -> TokenCounter:
    """Build the counter for requests encoded with this profile."""
    from llm_shared.adapter.huggingface_tokenizer import (
        HuggingFacePromptTokenCounter,
        HuggingFaceTokenCounter,
        load_huggingface_tokenizer,
    )

    match model_profile.prompt_format:
        case PromptFormat.DEEPSEEK_V41_1214:
            from llm_shared._vendor.deepseek_ai.deepseek_v41_1214 import tokenize_prompt

            return HuggingFacePromptTokenCounter(
                tokenizer=load_huggingface_tokenizer(model_profile),
                tokenize_prompt=tokenize_prompt,
            )
        case (
            PromptFormat.DEEPSEEK_V4
            | PromptFormat.DEEPSEEK_V41
            | PromptFormat.DEEPSEEK_V41_1017
        ):
            return HuggingFaceTokenCounter(
                tokenizer=load_huggingface_tokenizer(model_profile)
            )
        case _:
            raise ValueError(
                f"Unsupported prompt format: {model_profile.prompt_format}"
            )
