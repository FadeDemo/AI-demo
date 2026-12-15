from llm_shared.budgeter import Budgeter
from llm_shared.model import ModelProfile
from llm_shared.request_encoder_factory import create_request_encoder
from llm_shared.token_counter_factory import create_token_counter


def create_budgeter_for_profile(
    model_profile: ModelProfile,
    *,
    safety_margin_tokens: int,
) -> Budgeter:
    return Budgeter(
        request_encoder=create_request_encoder(model_profile),
        token_counter=create_token_counter(model_profile),
        model_limits=model_profile.limit,
        safety_margin_tokens=safety_margin_tokens,
    )
