import math
from dataclasses import dataclass


@dataclass
class ModelClientConfig:
    api_key: str
    base_url: str
    model: str
    connect_timeout_seconds: float | None = None
    sdk_max_retries: int | None = None

    def __post_init__(self) -> None:
        if self.connect_timeout_seconds is not None and (
            self.connect_timeout_seconds <= 0
            or not math.isfinite(self.connect_timeout_seconds)
        ):
            raise ValueError(
                f"connect_timeout_seconds must be a positive finite number, got {self.connect_timeout_seconds}."
            )
