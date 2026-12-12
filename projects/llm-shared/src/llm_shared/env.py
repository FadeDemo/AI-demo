import os
from typing import overload


@overload
def read_float_env(name: str, default: float) -> float: ...


@overload
def read_float_env(name: str, default: None = None) -> float | None: ...


def read_float_env(name: str, default: float | None = None) -> float | None:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        return float(raw_value)
    except ValueError as error:
        raise ValueError(f"{name} must be a float, got {raw_value}.") from error


def read_nonnegative_int_env(name: str) -> int | None:
    raw_value = os.getenv(name)
    if raw_value is None:
        return None
    try:
        value = int(raw_value)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer, got {raw_value}.") from error
    if value < 0:
        raise ValueError(f"{name} must be nonnegative, got {value}.")
    return value
