"""Diagnostics of the cFos Power Brain Wallbox: poll outcomes and raw registers."""

from __future__ import annotations

import asyncio
from typing import Any

from modbus_connection import ModbusError
from modbus_connection.model.sunspec import SunSpecError

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .cfos_modbus import REDACTED, UnsupportedDeviceError
from .coordinator import CfosConfigEntry, CfosUnitData

TO_REDACT = {CONF_HOST}


def _without_host(data: Any, host: str) -> Any:
    """``data`` with the host masked in every text, e.g. in connection errors."""
    if isinstance(data, str):
        return data.replace(host, REDACTED)
    if isinstance(data, dict):
        return {key: _without_host(value, host) for key, value in data.items()}
    if isinstance(data, list):
        return [_without_host(value, host) for value in data]
    return data


async def _async_unit_diagnostics(unit: CfosUnitData[Any]) -> dict[str, Any]:
    """The poll outcome and the live raw registers of one unit."""
    result: dict[str, Any] = {}
    for name, coordinator in (
        ("readings", unit.readings),
        ("settings", unit.settings),
    ):
        report = coordinator.data
        failure = (
            None if coordinator.last_update_success else coordinator.last_exception
        )
        result[name] = {
            "last_update_success": coordinator.last_update_success,
            # The cause: the failure itself only carries a translation key.
            "last_exception": None
            if failure is None
            else repr(failure.__cause__ or failure),
            # The last poll that succeeded, which may be older than the failure.
            "last_successful_poll": None
            if report is None
            else {
                "updated": sorted(report.updated),
                "failed": {key: str(err) for key, err in report.failed.items()},
            },
        }
    device = unit.device
    try:
        registers = await device.async_read_raw()
    except (ModbusError, SunSpecError, UnsupportedDeviceError) as err:
        result["registers"] = {"error": str(err)}
        return result
    result |= device.summary()
    result["registers"] = device.redact(registers)
    return result


async def _async_optional_unit_diagnostics(
    unit: CfosUnitData[Any] | None,
) -> dict[str, Any] | None:
    """The diagnostics of a unit that may be switched off."""
    return None if unit is None else await _async_unit_diagnostics(unit)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CfosConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime_data = entry.runtime_data
    meters = runtime_data.s0_meters
    # Concurrently: units that do not answer cost one timeout, not one each.
    wallbox, charging_manager, *meter_results = await asyncio.gather(
        _async_unit_diagnostics(runtime_data.wallbox),
        _async_optional_unit_diagnostics(runtime_data.charging_manager),
        *(_async_unit_diagnostics(meter) for meter in meters.values()),
    )
    diagnostics = {
        "entry": async_redact_data(
            {"data": dict(entry.data), "options": dict(entry.options)}, TO_REDACT
        ),
        "wallbox": wallbox,
        "s0_meters": dict(zip(map(str, meters), meter_results, strict=True)),
        "charging_manager": charging_manager,
    }
    result: dict[str, Any] = _without_host(diagnostics, entry.data[CONF_HOST])
    return result
