"""Setting up and unloading a config entry."""

from __future__ import annotations

import logging

from freezegun.api import FrozenDateTimeFactory
from modbus_connection import (
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusTimeoutError,
)
from modbus_connection.mock import MockModbusConnection
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.cfos_powerbrain import async_remove_config_entry_device
from custom_components.cfos_powerbrain.const import (
    CONF_CHARGING_MANAGER,
    CONF_CHARGING_MANAGER_PORT,
    CONF_CHARGING_MANAGER_UNIT_ID,
    CONF_S0_METERS,
    DOMAIN,
)
from tests.integration.conftest import ENTRY_DATA, ReopenableMockConnection, poll
from tests.registers import SERIAL, ascii_words


async def test_setup_and_unload(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    device_registry: dr.DeviceRegistry,
) -> None:
    assert init_integration.state is ConfigEntryState.LOADED

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), init_integration.entry_id
    )
    assert device is not None
    assert device.manufacturer == "cFos"
    assert device.model == "cFos Power Brain Controller"
    assert device.sw_version == "1.25.3"
    assert device.serial_number == SERIAL

    assert await hass.config_entries.async_unload(init_integration.entry_id)
    assert init_integration.state is ConfigEntryState.NOT_LOADED
    # The modbus integration closed the connection behind the last holder.
    connection = mock_modbus[4701]
    assert isinstance(connection, ReopenableMockConnection)
    assert connection.closed_count >= 1


async def test_setup_with_an_ipv6_address(
    hass: HomeAssistant,
    mock_modbus: dict[int, MockModbusConnection],
    device_registry: dr.DeviceRegistry,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL,
        data={**ENTRY_DATA, CONF_HOST: "fd00::50"},
        title="cFos Power Brain Wallbox",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), entry.entry_id
    )
    assert device is not None
    assert device.configuration_url == "http://[fd00::50]"


async def test_setup_retries_while_unreachable(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
) -> None:
    mock_modbus[4701].for_unit(1).fail_requests(ModbusConnectionError("refused"))
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_fails_for_other_vendor(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
) -> None:
    mock_modbus[4701].for_unit(1).holding[8000] = [0, 0x1234]
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_setup_fails_for_another_wallbox(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
) -> None:
    """Another controller at the address, e.g. after a DHCP swap, is not used."""
    mock_modbus[4701].for_unit(1).holding[8008] = ascii_words("PB2X999999", 8)
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert "PB2X999999" in str(config_entry.reason)
    assert hass.states.get("sensor.cfos_power_brain_wallbox_power") is None


async def test_refused_settings_block_does_not_block_setup(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
) -> None:
    mock_modbus[4701].for_unit(1).fail_read(8080, IllegalDataAddressError())
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.cfos_power_brain_wallbox_power").state == "7360"


async def test_failing_block_is_logged_once(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A block that stops answering is logged once at info, as is its return."""
    caplog.set_level(logging.INFO)
    unit = mock_modbus[4701].for_unit(1)

    unit.fail_read(8057, IllegalDataAddressError())
    await poll(hass, freezer)
    await poll(hass, freezer)
    assert (
        hass.states.get("sensor.cfos_power_brain_wallbox_power").state
        == STATE_UNAVAILABLE
    )
    # The status block still answers.
    assert (
        hass.states.get("binary_sensor.cfos_power_brain_wallbox_charging").state == "on"
    )

    unit.fail_read(8057, None)
    await poll(hass, freezer)
    await poll(hass, freezer)
    assert hass.states.get("sensor.cfos_power_brain_wallbox_power").state == "7360"

    # "<entry title>: <what happened>: <cause>"
    logged = [
        (record.levelno, record.getMessage().split(": ")[1])
        for record in caplog.records
        if record.name.startswith("custom_components.cfos_powerbrain")
    ]
    assert logged == [
        (logging.INFO, "meter failed to refresh, its entities are unavailable"),
        (logging.INFO, "meter is available again"),
    ]


async def test_no_block_answering(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    freezer: FrozenDateTimeFactory,
) -> None:
    """A wallbox that answers no readings block at all is unavailable."""
    unit = mock_modbus[4701].for_unit(1)
    for address in (8057, 8086):
        unit.fail_read(address, IllegalDataAddressError())
    await poll(hass, freezer)

    assert (
        hass.states.get("binary_sensor.cfos_power_brain_wallbox_charging").state
        == STATE_UNAVAILABLE
    )


async def test_outage_and_recovery(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    freezer: FrozenDateTimeFactory,
) -> None:
    unit = mock_modbus[4701].for_unit(1)
    entity_ids = {
        "sensor.cfos_power_brain_wallbox_power": "7360",
        "sensor.cfos_power_brain_wallbox_total_energy": "1234.567",
        "sensor.cfos_power_brain_wallbox_session_energy": "0.0",
    }

    unit.fail_requests(ModbusTimeoutError("no answer"))
    await poll(hass, freezer)
    for entity_id in entity_ids:
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE, entity_id

    unit.fail_requests(None)
    await poll(hass, freezer)
    for entity_id, state in entity_ids.items():
        assert hass.states.get(entity_id).state == state, entity_id


async def test_s0_meters(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    device_registry: dr.DeviceRegistry,
) -> None:
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_S0_METERS: ["1", "2"]}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    wallbox = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), config_entry.entry_id
    )
    meter = device_registry.async_get_child_device_by_identifier(
        (DOMAIN, f"{SERIAL}_s0_2"), config_entry.entry_id
    )
    assert wallbox is not None
    assert meter is not None
    assert meter.parent_device_id == wallbox.id

    prefix = "sensor.cfos_power_brain_wallbox_s0_meter"
    assert hass.states.get(f"{prefix}_1_power").state == "3000"
    assert hass.states.get(f"{prefix}_2_total_energy").state == "5000.0"


async def test_s0_meter_of_0_5_becomes_a_child_device(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Up to 0.5, an S0 meter was a device of its own, linked via the wallbox."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_S0_METERS: ["1"]}
    )
    wallbox = device_registry.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={(DOMAIN, SERIAL)}
    )
    old_meter = device_registry.async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, f"{SERIAL}_s0_1")},
        via_device_id=wallbox.id,
    )
    entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{SERIAL}_s0_1_power",
        suggested_object_id="s0_meter_1_power",
        config_entry=config_entry,
        device_id=old_meter.id,
    )
    # As after a restart: the devices are stored, not registered in this run.
    device_registry.async_config_entry_unloaded(config_entry.entry_id)

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    meter = device_registry.async_get_child_device_by_identifier(
        (DOMAIN, f"{SERIAL}_s0_1"), config_entry.entry_id
    )
    assert meter is not None
    assert meter.id == old_meter.id  # device automations keep working
    assert meter.parent_device_id == wallbox.id
    assert hass.states.get("sensor.s0_meter_1_power").state == "3000"


async def test_switched_off_units_lose_their_devices(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """S0 meter 2 and the Charging Manager switched off: their devices go."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry,
        options={
            CONF_S0_METERS: ["1", "2"],
            CONF_CHARGING_MANAGER: True,
            CONF_CHARGING_MANAGER_PORT: 502,
            CONF_CHARGING_MANAGER_UNIT_ID: 1,
        },
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    meter_2 = device_registry.async_get_child_device_by_identifier(
        (DOMAIN, f"{SERIAL}_s0_2"), config_entry.entry_id
    )
    assert meter_2 is not None
    assert entity_registry.async_get_entity_id("sensor", DOMAIN, f"{SERIAL}_s0_2_power")

    hass.config_entries.async_update_entry(
        config_entry, options={CONF_S0_METERS: ["1"], CONF_CHARGING_MANAGER: False}
    )
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()

    assert device_registry.async_get(meter_2.id) is None
    assert not entity_registry.async_get_entity_id(
        "sensor", DOMAIN, f"{SERIAL}_s0_2_power"
    )
    assert device_registry.async_get_child_device_by_identifier(
        (DOMAIN, f"{SERIAL}_s0_1"), config_entry.entry_id
    )
    assert not device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{SERIAL}_charging_manager"), config_entry.entry_id
    )
    assert device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), config_entry.entry_id
    )


async def test_only_devices_no_longer_provided_can_be_deleted(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    wallbox = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), init_integration.entry_id
    )
    stale = device_registry.async_get_or_create(
        config_entry_id=init_integration.entry_id,
        identifiers={(DOMAIN, f"{SERIAL}_charging_manager")},
    )
    assert wallbox is not None

    assert not await async_remove_config_entry_device(hass, init_integration, wallbox)
    assert await async_remove_config_entry_device(hass, init_integration, stale)


async def test_unanswering_s0_meter_does_not_block_setup(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
) -> None:
    meter = mock_modbus[4702].for_unit(2)
    meter.fail_requests(ModbusTimeoutError("no answer"))
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_S0_METERS: ["1"]}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert (
        hass.states.get("sensor.cfos_power_brain_wallbox_s0_meter_1_power").state
        == STATE_UNAVAILABLE
    )
    assert hass.states.get("sensor.cfos_power_brain_wallbox_power").state == "7360"
    # One timeout for the meter: its settings (8042-8047) were not tried too.
    assert [event.address for event in meter.read_events] == [8000]


async def test_s0_meter_of_another_vendor_does_not_fail_the_entry(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_modbus: dict[int, MockModbusConnection],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A wrong unit at an S0 port leaves the meter unavailable, not the entry."""
    mock_modbus[4702].for_unit(2).holding[8000] = [0, 0x1234]
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_S0_METERS: ["1"]}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert (
        hass.states.get("sensor.cfos_power_brain_wallbox_s0_meter_1_power").state
        == STATE_UNAVAILABLE
    )
    # Logged once as unavailable, not as a failed setup of the entry.
    assert "setup failed" not in caplog.text
    unavailable = [
        r for r in caplog.records if "S0 meter 1 cannot be read" in r.getMessage()
    ]
    assert len(unavailable) == 1


async def test_entry_from_0_2_is_left_as_it_is(
    hass: HomeAssistant,
    mock_modbus: dict[int, MockModbusConnection],
    entity_registry: er.EntityRegistry,
) -> None:
    """An entry set up with 0.2 keeps its title and entity IDs."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL, data=ENTRY_DATA, title="cFos Power Brain"
    )
    entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{SERIAL}_power",
        suggested_object_id="cfos_power_brain_power",
        config_entry=entry,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.title == "cFos Power Brain"
    assert hass.states.get("sensor.cfos_power_brain_power").state == "7360"
    assert hass.states.get("sensor.cfos_power_brain_wallbox_power") is None
