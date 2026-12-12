from llm_shared.budgeter import Budgeter
from llm_shared.model import ModelProfile
from llm_shared.request_encoder_factory import create_request_encoder


def create_budgeter_for_profile(
    model_profile: ModelProfile,
    *,
    safety_margin_tokens: int,
) -> Budgeter:
    request_encoder = create_request_encoder(model_profile)

    from llm_shared.adapter.huggingface_tokenizer import (
        HuggingFaceTokenCounter,
        load_huggingface_tokenizer,
    )

    tokenizer = load_huggingface_tokenizer(model_profile)
    return Budgeter(
        token_counter=HuggingFaceTokenCounter(tokenizer=tokenizer),
        request_encoder=request_encoder,
        model_limits=model_profile.limit,
        safety_margin_tokens=safety_margin_tokens,
    )
