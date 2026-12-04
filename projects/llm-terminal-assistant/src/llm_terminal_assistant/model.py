from __future__ import annotations

from llm_shared.model import (
    ModelLimits,
    ModelProfile,
    PromptFormat,
    TemperatureConfig,
    TopPConfig,
)
from llm_shared.model_profiles import (
    DEEPSEEK_V4_FLASH,
    DEEPSEEK_V41_FLASH,
    DEEPSEEK_V41_FLASH_1017,
)

FAKE_MODEL_ID = "fake-model"
FAKE_MODEL_LIMITS = ModelLimits(
    context_window_tokens=32_768,
    max_output_tokens=8_192,
    max_input_tokens=16_384,
)
FAKE_MODEL_PROFILE = ModelProfile(
    profile_id="fake-profile",
    repository="fake-repo/fake-model",
    revision="fake-revision",
    limit=FAKE_MODEL_LIMITS,
    default_reasoning_effort="none",
    allowed_reasoning_efforts=("none",),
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
    prompt_format=PromptFormat.FAKE,
)


MODEL_PROFILES = {
    DEEPSEEK_V4_FLASH.profile_id: DEEPSEEK_V4_FLASH,
    DEEPSEEK_V41_FLASH.profile_id: DEEPSEEK_V41_FLASH,
    DEEPSEEK_V41_FLASH_1017.profile_id: DEEPSEEK_V41_FLASH_1017,
    FAKE_MODEL_PROFILE.profile_id: FAKE_MODEL_PROFILE,
}

CURRENT_PROFILE_BY_API_MODEL_ID = {
    "deepseek-flash": DEEPSEEK_V41_FLASH_1017.profile_id,
    "fake-model": FAKE_MODEL_PROFILE.profile_id,
}
