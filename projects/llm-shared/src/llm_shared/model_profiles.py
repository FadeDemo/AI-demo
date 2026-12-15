from dataclasses import replace

from llm_shared.model import (
    ModelLimits,
    ModelProfile,
    PromptFormat,
    TemperatureConfig,
    TopPConfig,
)

DEEPSEEK_V4_FLASH = ModelProfile(
    profile_id="deepseek-v4-flash-0731",
    repository="deepseek-ai/DeepSeek-V4-Flash-0731",
    revision="7872f01b1d1fe23eabc4c98b48bffcef5a386062",
    limit=ModelLimits(context_window_tokens=1_000_000, max_output_tokens=384_000),
    allowed_reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
    default_reasoning_effort="high",
    temperature_config=TemperatureConfig(
        default_temperature=1.0,
        min_temperature=0.0,
        max_temperature=2.0,
    ),
    top_p_config=TopPConfig(
        default_top_p=1.0,
        min_top_p=0.0,
        max_top_p=1.0,
    ),
    prompt_format=PromptFormat.DEEPSEEK_V4,
)

DEEPSEEK_V41_FLASH = ModelProfile(
    profile_id="deepseek-v4.1-flash",
    repository="deepseek-ai/DeepSeek-V4.1-Flash",
    revision="dba1be0a40aa45a94ad051997016db3960a90277",
    limit=ModelLimits(context_window_tokens=1_000_000, max_output_tokens=384_000),
    allowed_reasoning_efforts=(
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ),
    default_reasoning_effort="high",
    temperature_config=TemperatureConfig(
        default_temperature=1.0,
        min_temperature=0.0,
        max_temperature=2.0,
    ),
    top_p_config=TopPConfig(
        default_top_p=1.0,
        min_top_p=0.0,
        max_top_p=1.0,
    ),
    prompt_format=PromptFormat.DEEPSEEK_V41,
)

# https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017
# API limits: https://api-docs.deepseek.com/zh-cn/quick_start/pricing
# Responses API accepted ultra in the 2026-10-17 probe; see
# projects/llm-terminal-assistant/AGENTS.md.
DEEPSEEK_V41_FLASH_1017 = ModelProfile(
    profile_id="deepseek-v4.1-flash-1017",
    repository="deepseek-ai/DeepSeek-V4.1-Flash-1017",
    revision="1bae0e1088993b9b82de08f59de5be5a34e42170",
    limit=ModelLimits(context_window_tokens=1_000_000, max_output_tokens=384_000),
    allowed_reasoning_efforts=(
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
        "ultra",
    ),
    default_reasoning_effort="high",
    temperature_config=TemperatureConfig(
        default_temperature=1.0,
        min_temperature=0.0,
        max_temperature=2.0,
    ),
    top_p_config=TopPConfig(
        default_top_p=1.0,
        min_top_p=0.0,
        max_top_p=1.0,
    ),
    prompt_format=PromptFormat.DEEPSEEK_V41_1017,
)

# https://api-docs.deepseek.com/zh-cn/updates/
# The 1214 release keeps the 1017 API limits and local sampling policy.
DEEPSEEK_V41_FLASH_1214 = replace(
    DEEPSEEK_V41_FLASH_1017,
    profile_id="deepseek-v4.1-flash-1214",
    repository="deepseek-ai/DeepSeek-V4.1-Flash-1214",
    revision="1589ebaad349c28fa53ee02584ff0b48c1728522",
    prompt_format=PromptFormat.DEEPSEEK_V41_1214,
)

MODEL_PROFILES = {
    DEEPSEEK_V4_FLASH.profile_id: DEEPSEEK_V4_FLASH,
    DEEPSEEK_V41_FLASH.profile_id: DEEPSEEK_V41_FLASH,
    DEEPSEEK_V41_FLASH_1017.profile_id: DEEPSEEK_V41_FLASH_1017,
    DEEPSEEK_V41_FLASH_1214.profile_id: DEEPSEEK_V41_FLASH_1214,
}

CURRENT_PROFILE_BY_API_MODEL_ID = {
    "deepseek-flash": DEEPSEEK_V41_FLASH_1214.profile_id,
}


def resolve_model_profile(api_model_id: str) -> ModelProfile:
    profile_id = CURRENT_PROFILE_BY_API_MODEL_ID.get(api_model_id)
    if not profile_id:
        raise ValueError(f"Profile ID for model {api_model_id} not found.")
    model_profile = MODEL_PROFILES.get(profile_id)
    if model_profile is None:
        raise ValueError(f"Model profile for {api_model_id} not found.")
    return model_profile
