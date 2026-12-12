from llm_shared.budgeter import Budgeter
from llm_shared.budgeter_factory import create_budgeter_for_profile

from llm_terminal_assistant.config import ModelConfig
from llm_terminal_assistant.model import (
    FAKE_MODEL_ID,
    FAKE_MODEL_LIMITS,
)


def create_budgeter(config: ModelConfig) -> Budgeter:
    if config.client.model == FAKE_MODEL_ID:
        if config.provider != "faked":
            raise ValueError("The fake model requires the faked provider.")

        from llm_terminal_assistant.adapter.fake_model import (
            CodePointTokenCounter,
            FakeModelRequestEncoder,
        )

        return Budgeter(
            token_counter=CodePointTokenCounter(),
            request_encoder=FakeModelRequestEncoder(),
            model_limits=FAKE_MODEL_LIMITS,
            safety_margin_tokens=config.safety_margin_tokens,
        )

    model_profile = config.model_profile
    if model_profile is None:
        raise ValueError(f"Model profile for {config.client.model} not found.")

    return create_budgeter_for_profile(
        model_profile,
        safety_margin_tokens=config.safety_margin_tokens,
    )
