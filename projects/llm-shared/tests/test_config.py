import unittest

from llm_shared.config import ModelClientConfig


class ModelClientConfigTests(unittest.TestCase):
    def test_optional_settings_and_valid_timeout(self):
        defaults = ModelClientConfig(
            "test-key", "https://example.invalid", "test-model"
        )
        configured = ModelClientConfig(
            "test-key",
            "https://example.invalid",
            "test-model",
            connect_timeout_seconds=0.25,
            sdk_max_retries=0,
        )

        self.assertIsNone(defaults.connect_timeout_seconds)
        self.assertIsNone(defaults.sdk_max_retries)
        self.assertEqual(configured.connect_timeout_seconds, 0.25)
        self.assertEqual(configured.sdk_max_retries, 0)

    def test_invalid_connection_timeouts_are_rejected(self):
        for value in (0.0, -1.0, float("nan"), float("inf"), -float("inf")):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "connect_timeout_seconds"),
            ):
                ModelClientConfig(
                    "test-key",
                    "https://example.invalid",
                    "test-model",
                    connect_timeout_seconds=value,
                )


if __name__ == "__main__":
    unittest.main()
