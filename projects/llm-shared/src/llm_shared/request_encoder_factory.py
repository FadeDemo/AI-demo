from llm_shared.adapter.deepseek_prompt_encoder import DeepSeekRequestEncoder
from llm_shared.model import ModelProfile, PromptFormat
from llm_shared.request_encoder import RequestEncoder


def create_request_encoder(model_profile: ModelProfile) -> RequestEncoder:
    match model_profile.prompt_format:
        case PromptFormat.DEEPSEEK_V4:
            from llm_shared._vendor.deepseek_ai.deepseek_v4 import (
                encode_messages,
            )
        case PromptFormat.DEEPSEEK_V41:
            from llm_shared._vendor.deepseek_ai.deepseek_v41 import (
                encode_messages,
            )
        case PromptFormat.DEEPSEEK_V41_1017:
            from llm_shared._vendor.deepseek_ai.deepseek_v41_1017 import (
                encode_messages,
            )
        case PromptFormat.DEEPSEEK_V41_1214:
            from llm_shared._vendor.deepseek_ai.deepseek_v41_1214 import (
                encode_messages,
            )
        case _:
            raise ValueError(
                f"Unsupported prompt format: {model_profile.prompt_format}"
            )

    return DeepSeekRequestEncoder(
        default_reasoning_effort=model_profile.default_reasoning_effort,
        deepseek_message_encoder=encode_messages,
    )
