import unittest
from unittest.mock import patch

from llm_shared.model_profiles import (
    CURRENT_PROFILE_BY_API_MODEL_ID,
    DEEPSEEK_V41_FLASH_1017,
    resolve_model_profile,
)


class ResolveModelProfileTests(unittest.TestCase):
    def test_api_model_id_resolves_to_current_profile(self) -> None:
        self.assertIs(resolve_model_profile("deepseek-flash"), DEEPSEEK_V41_FLASH_1017)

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
