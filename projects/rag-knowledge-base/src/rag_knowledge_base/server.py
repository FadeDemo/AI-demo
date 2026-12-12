import os

from dotenv import load_dotenv
from llm_shared.budgeter import Budgeter
from llm_shared.budgeter_factory import create_budgeter_for_profile
from llm_shared.config import ModelClientConfig
from llm_shared.env import read_float_env, read_nonnegative_int_env
from llm_shared.model_profiles import resolve_model_profile


def load_client_config() -> ModelClientConfig:
    load_dotenv(override=False)
    api_key = os.getenv("API_KEY")
    base_url = os.getenv("BASE_URL")
    model = os.getenv("MODEL")
    if api_key is None or not api_key.strip():
        raise ValueError("API_KEY is not set or is blank")
    if base_url is None or not base_url.strip():
        raise ValueError("BASE_URL is not set or is blank")
    if model is None or not model.strip():
        raise ValueError("MODEL is not set or is blank")
    connect_timeout_seconds = read_float_env("CONNECT_SECONDS")
    sdk_max_retries = read_nonnegative_int_env("SDK_MAX_RETRIES")
    return ModelClientConfig(
        api_key=api_key,
        base_url=base_url,
        model=model,
        connect_timeout_seconds=connect_timeout_seconds,
        sdk_max_retries=sdk_max_retries,
    )


def create_budgeter(model: str) -> Budgeter:
    model_profile = resolve_model_profile(model)
    return create_budgeter_for_profile(model_profile, safety_margin_tokens=1_024)
