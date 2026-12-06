"""Diagnostics download and restoring state across a restart."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from modbus_connection import ModbusConnectionError, ModbusTimeoutError
from modbus_connection.mock import MockModbusConnection
from pytest_homeassistant.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant.typing import ClientSessionGenerator

from homeassistant.core import HomeAssistant, State

from custom_components.cfos_powerbrain.const import CONF_S0_METERS
from tests.integration.conftest import HOST, poll
from tests.registers import SERIAL


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    assert result["entry"]["data"]["host"] == "**REDACTED**"
    wallbox = result["wallbox"]
    assert wallbox["firmware"] == "1.25.3"
    assert wallbox["readings"]["last_update_success"] is True
    assert wallbox["readings"]["last_exception"] is None
    assert wallbox["readings"]["last_successful_poll"]["updated"] == [
        "meter",
        "status",
    ]
    registers = wallbox["registers"]["holding"]
    assert registers["8001"] == 0xCF05
    assert registers["8092"] == 2
    # Serial number and RFID tag are personal.
    assert registers["8008"] == "**REDACTED**"
    assert registers["8096"] == "**REDACTED**"
    assert SERIAL not in str(result)


async def test_diagnostics_without_an_answer(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
) -> None:
    """A wallbox that stops answering still gives diagnostics, with the error."""
    mock_modbus[4701].for_unit(1).fail_requests(
        ModbusConnectionError(f"could not connect to {HOST}:4701")
    )

    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    # The error, without the host it names.
    assert result["wallbox"]["registers"]["error"] == (
        "could not connect to **REDACTED**:4701"
    )
    assert HOST not in str(result)


async def test_session_energy_survives_restart(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
) -> None:
    # Before the restart, 2 kWh had been charged into the vehicle still plugged in.
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State("sensor.cfos_power_brain_wallbox_session_energy", "1.9"),
                {
                    "native_value": 1.9,
                    "start_energy": 1_234_567 - 2000,
                    "vehicle_connected": True,
                },
            )
        ],
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert (
        hass.states.get("sensor.cfos_power_brain_wallbox_session_energy").state == "2.0"
    )


async def test_diagnostics_after_a_failed_poll(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    freezer: FrozenDateTimeFactory,
) -> None:
    """The last good poll is labelled as such, next to why the next one failed."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_S0_METERS: ["1"]}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    mock_modbus[4701].for_unit(1).fail_requests(ModbusTimeoutError("no answer"))
    await poll(hass, freezer)

    result = await get_diagnostics_for_config_entry(hass, hass_client, config_entry)

    readings = result["wallbox"]["readings"]
    assert readings["last_update_success"] is False
    assert "no answer" in readings["last_exception"]
    assert readings["last_successful_poll"]["updated"] == ["meter", "status"]
    # The S0 meter still answers.
    meter = result["s0_meters"]["1"]["readings"]
    assert meter["last_update_success"] is True
    assert meter["last_successful_poll"]["updated"] == ["readings"]


async def test_session_energy_from_an_unknown_stored_shape(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
) -> None:
    """Stored data of another shape is not used: the session starts afresh."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State("sensor.cfos_power_brain_wallbox_session_energy", "1.9"),
                {"native_value": 1.9},
            )
        ],
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert (
        hass.states.get("sensor.cfos_power_brain_wallbox_session_energy").state == "0.0"
    )
