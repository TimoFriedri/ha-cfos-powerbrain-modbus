"""Vet values before they are written to the device."""

from __future__ import annotations

from collections.abc import Callable
import math
from typing import Final

from .const import MAX_CHARGING_CURRENT, MIN_CHARGING_CURRENT, MIN_FAIL_SAFE_DURATION

FLOAT32_MAX = 3.4028234663852886e38


class InvalidValueError(ValueError):
    """A value the device does not take.

    ``reason`` names the rule it breaks and ``limits`` holds the rule's numbers,
    so a caller can word the error in its own language.
    """

    MESSAGES: Final = {
        "out_of_range": "{value} is outside {low}..{high}",
        "off_or_out_of_range": "{value} is neither 0 (off) nor within {low}..{high}",
        "not_finite": "{value} is not a finite 32-bit float",
        "above_cable_rating": "{value} A is above the plugged cable's {rating} A",
    }

    def __init__(self, reason: str, value: float, **limits: float) -> None:
        """Describe the value, the rule it breaks and the rule's numbers."""
        self.reason = reason
        self.value = value
        self.limits = limits
        super().__init__(self.MESSAGES[reason].format(value=value, **limits))


def in_range(low: float, high: float) -> Callable[[float], float]:
    """Accept a value within ``low`` and ``high``, inclusive."""

    def validate(value: float) -> float:
        if not low <= value <= high:
            raise InvalidValueError("out_of_range", value, low=low, high=high)
        return value

    return validate


def off_or_in_range(low: float, high: float) -> Callable[[float], float]:
    """Accept 0, which switches the function off, or a value within the range."""

    def validate(value: float) -> float:
        if value != 0 and not low <= value <= high:
            raise InvalidValueError("off_or_out_of_range", value, low=low, high=high)
        return value

    return validate


fail_safe_duration = off_or_in_range(MIN_FAIL_SAFE_DURATION, 86400)
"""Accept 0 (off) or a timeout of at least ``MIN_FAIL_SAFE_DURATION``."""


def float32(value: float) -> float:
    """Accept a number a 32-bit float register holds, but no NaN or infinity."""
    if not math.isfinite(value) or abs(value) > FLOAT32_MAX:
        raise InvalidValueError("not_finite", value)
    return value


def charging_current(value: float) -> float:
    """Accept a current a vehicle may be told to draw."""
    return in_range(MIN_CHARGING_CURRENT, MAX_CHARGING_CURRENT)(value)


charging_current_or_off = off_or_in_range(MIN_CHARGING_CURRENT, MAX_CHARGING_CURRENT)
"""Accept a charging current, or 0 to stop charging."""
