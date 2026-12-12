import os
import unittest
from unittest.mock import patch

from llm_shared.env import read_float_env, read_nonnegative_int_env


@patch.dict(os.environ, clear=True)
class EnvironmentReaderTests(unittest.TestCase):
    def test_missing_float_uses_the_callers_default(self):
        self.assertIsNone(read_float_env("TIMEOUT"))
        self.assertIsNone(read_float_env("TIMEOUT", None))
        self.assertEqual(read_float_env("TIMEOUT", 10.0), 10.0)

    def test_configured_float_overrides_the_default(self):
        os.environ["TIMEOUT"] = "0.25"
        self.assertEqual(read_float_env("TIMEOUT"), 0.25)
        self.assertEqual(read_float_env("TIMEOUT", 10.0), 0.25)

    def test_invalid_float_is_not_treated_as_missing(self):
        for raw in ("", "invalid"):
            os.environ["TIMEOUT"] = raw
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "TIMEOUT"):
                read_float_env("TIMEOUT")

    def test_missing_retry_limit_and_zero_are_distinct(self):
        self.assertIsNone(read_nonnegative_int_env("RETRIES"))
        os.environ["RETRIES"] = "0"
        self.assertEqual(read_nonnegative_int_env("RETRIES"), 0)

    def test_invalid_retry_limit_identifies_the_variable(self):
        for raw in ("-1", "1.5"):
            os.environ["RETRIES"] = raw
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "RETRIES"):
                read_nonnegative_int_env("RETRIES")
