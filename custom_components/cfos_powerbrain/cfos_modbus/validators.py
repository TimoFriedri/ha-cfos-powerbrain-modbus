"""Vet values before they are written to the device."""

from __future__ import annotations

from collections.abc import Callable
import math

from .const import MAX_CHARGING_CURRENT, MIN_CHARGING_CURRENT, MIN_FAIL_SAFE_DURATION

FLOAT32_MAX = 3.4028234663852886e38


def in_range(low: float, high: float) -> Callable[[float], float]:
    """Accept a value within ``low`` and ``high``, inclusive."""

    def validate(value: float) -> float:
        if not low <= value <= high:
            raise ValueError(f"{value} is outside {low}..{high}")
        return value

    return validate


def off_or_in_range(low: float, high: float) -> Callable[[float], float]:
    """Accept 0, which switches the function off, or a value within the range."""

    def validate(value: float) -> float:
        if value != 0 and not low <= value <= high:
            raise ValueError(f"{value} is neither 0 (off) nor within {low}..{high}")
        return value

    return validate


fail_safe_duration = off_or_in_range(MIN_FAIL_SAFE_DURATION, 86400)
"""Accept 0 (off) or a timeout long enough not to trip between polls."""


def float32(value: float) -> float:
    """Accept a number a 32-bit float register holds, but no NaN or infinity."""
    if not math.isfinite(value) or abs(value) > FLOAT32_MAX:
        raise ValueError(f"{value} is not a finite 32-bit float")
    return value


def charging_current(value: float) -> float:
    """Accept a current a vehicle may be told to draw."""
    return in_range(MIN_CHARGING_CURRENT, MAX_CHARGING_CURRENT)(value)


def charging_current_or_off(value: float) -> float:
    """Accept a charging current, or 0 to stop charging."""
    if value == 0:
        return value
    return charging_current(value)
