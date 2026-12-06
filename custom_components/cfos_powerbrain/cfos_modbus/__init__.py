"""Talk to a cFos Power Brain Wallbox and its Charging Manager over Modbus.

A standalone device library built on ``modbus-connection``. It takes a
``ModbusUnit`` and knows nothing about Home Assistant, so it can move to its
own package unchanged.
"""

from __future__ import annotations

from .charging_manager import (
    DEFAULT_CHARGING_MANAGER_PORT,
    DEFAULT_CHARGING_MANAGER_UNIT_ID,
    METERS,
    CfosChargingManager,
    CmFlag,
    CmFlags,
    CmLimit,
    CmMeter,
    CmParameters,
    CmVariables,
    CmVariablesLongName,
    find_variable,
)
from .const import (
    DEFAULT_EVSE_PORT,
    DEFAULT_EVSE_UNIT_ID,
    MAX_CHARGING_CURRENT,
    MIN_CHARGING_CURRENT,
    MIN_FAIL_SAFE_DURATION,
    REDACTED,
    S0_METER_PORTS,
    S0_METER_UNIT_IDS,
    VENDOR_ID,
)
from .device import (
    CfosDevice,
    CfosS0Meter,
    CfosWallbox,
    PowerBrainUnit,
    UnsupportedDeviceError,
)
from .enums import ChargePilotState, PhaseRelay, S0Inputs, S0Phases
from .evse import EvseHealth, EvseMeter, EvseSettings, EvseStatus
from .identity import Identity
from .s0_meter import S0MeterReadings, S0MeterSettings
from .validators import InvalidValueError

__all__ = [
    "DEFAULT_CHARGING_MANAGER_PORT",
    "DEFAULT_CHARGING_MANAGER_UNIT_ID",
    "DEFAULT_EVSE_PORT",
    "DEFAULT_EVSE_UNIT_ID",
    "MAX_CHARGING_CURRENT",
    "METERS",
    "MIN_CHARGING_CURRENT",
    "MIN_FAIL_SAFE_DURATION",
    "REDACTED",
    "S0_METER_PORTS",
    "S0_METER_UNIT_IDS",
    "VENDOR_ID",
    "CfosChargingManager",
    "CfosDevice",
    "CfosS0Meter",
    "CfosWallbox",
    "ChargePilotState",
    "CmFlag",
    "CmFlags",
    "CmLimit",
    "CmMeter",
    "CmParameters",
    "CmVariables",
    "CmVariablesLongName",
    "EvseHealth",
    "EvseMeter",
    "EvseSettings",
    "EvseStatus",
    "Identity",
    "InvalidValueError",
    "PhaseRelay",
    "PowerBrainUnit",
    "S0Inputs",
    "S0MeterReadings",
    "S0MeterSettings",
    "S0Phases",
    "UnsupportedDeviceError",
    "find_variable",
]
