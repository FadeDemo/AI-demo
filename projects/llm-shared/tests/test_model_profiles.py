import unittest
from unittest.mock import patch

from llm_shared.model import ModelLimits, PromptFormat, TemperatureConfig, TopPConfig
from llm_shared.model_profiles import (
    CURRENT_PROFILE_BY_API_MODEL_ID,
    DEEPSEEK_V4_FLASH,
    DEEPSEEK_V41_FLASH,
    DEEPSEEK_V41_FLASH_1017,
    DEEPSEEK_V41_FLASH_1214,
    MODEL_PROFILES,
    resolve_model_profile,
)


class ResolveModelProfileTests(unittest.TestCase):
    def test_api_model_id_resolves_to_current_profile(self) -> None:
        profile = resolve_model_profile("deepseek-flash")
        self.assertIs(profile, DEEPSEEK_V41_FLASH_1214)
        self.assertEqual(profile.profile_id, "deepseek-v4.1-flash-1214")
        self.assertEqual(profile.repository, "deepseek-ai/DeepSeek-V4.1-Flash-1214")
        self.assertEqual(profile.revision, "1589ebaad349c28fa53ee02584ff0b48c1728522")
        self.assertEqual(profile.prompt_format, PromptFormat.DEEPSEEK_V41_1214)
        self.assertEqual(profile.limit, ModelLimits(1_000_000, 384_000))
        self.assertEqual(profile.default_reasoning_effort, "high")
        self.assertEqual(
            profile.allowed_reasoning_efforts,
            ("minimal", "low", "medium", "high", "xhigh", "max", "ultra"),
        )
        self.assertEqual(profile.temperature_config, TemperatureConfig(1.0, 0.0, 2.0))
        self.assertEqual(profile.top_p_config, TopPConfig(1.0, 0.0, 1.0))

    def test_local_profiles_remain_distinct_from_api_model_ids(self) -> None:
        for profile in (
            DEEPSEEK_V4_FLASH,
            DEEPSEEK_V41_FLASH,
            DEEPSEEK_V41_FLASH_1017,
            DEEPSEEK_V41_FLASH_1214,
        ):
            with self.subTest(profile=profile.profile_id):
                self.assertIs(MODEL_PROFILES[profile.profile_id], profile)
                with self.assertRaisesRegex(ValueError, "Profile ID"):
                    resolve_model_profile(profile.profile_id)

    def test_unknown_api_model_id_is_rejected(self) -> None:
        with self.assertRaisesRegex(
            ValueError, "Profile ID for model unknown not found"
        ):
            resolve_model_profile("unknown")

    def test_missing_profile_is_distinct_from_unknown_api_model_id(self) -> None:
        with (
            patch.dict(CURRENT_PROFILE_BY_API_MODEL_ID, {"example": "missing-profile"}),
            self.assertRaisesRegex(ValueError, "Model profile for example not found"),
        ):
            resolve_model_profile("example")
