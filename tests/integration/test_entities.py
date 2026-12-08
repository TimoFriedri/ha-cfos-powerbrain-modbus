"""Entity states and the writes they make."""

from __future__ import annotations

import logging
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from modbus_connection import ModbusTimeoutError
from modbus_connection.mock import MockModbusConnection, MockModbusUnit
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
)

from homeassistant.components.button import SERVICE_PRESS
from homeassistant.components.number import ATTR_VALUE, SERVICE_SET_VALUE
from homeassistant.components.select import ATTR_OPTION, SERVICE_SELECT_OPTION
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.cfos_powerbrain.cfos_modbus import MIN_FAIL_SAFE_DURATION
from custom_components.cfos_powerbrain.const import MAX_SCAN_INTERVAL
from tests.integration.conftest import poll, state_of
from tests.registers import record_writes, wallbox, words


@pytest.fixture
def evse(mock_modbus: dict[int, MockModbusConnection]) -> MockModbusUnit:
    return mock_modbus[4701].for_unit(1)


@pytest.mark.usefixtures("init_integration")
async def test_states(hass: HomeAssistant) -> None:
    expected = {
        "sensor.cfos_power_brain_wallbox_charging_state": "charging",
        "sensor.cfos_power_brain_wallbox_signaled_charging_current": "16.0",
        "sensor.cfos_power_brain_wallbox_power": "7360",
        "sensor.cfos_power_brain_wallbox_total_energy": "1234.567",
        "sensor.cfos_power_brain_wallbox_current_l1": "10.7",
        "sensor.cfos_power_brain_wallbox_current_l3": "10.8",
        "sensor.cfos_power_brain_wallbox_active_phases": "3",
        "sensor.cfos_power_brain_wallbox_session_energy": "0.0",
        "sensor.cfos_power_brain_wallbox_controller_temperature": "35",
        "binary_sensor.cfos_power_brain_wallbox_vehicle_connected": STATE_ON,
        "binary_sensor.cfos_power_brain_wallbox_charging": STATE_ON,
        "binary_sensor.cfos_power_brain_wallbox_problem": STATE_OFF,
        "switch.cfos_power_brain_wallbox_charging_enabled": STATE_ON,
        "number.cfos_power_brain_wallbox_charging_current_limit": "16.0",
        "select.cfos_power_brain_wallbox_phase_mode": "three_phase",
    }
    for entity_id, state in expected.items():
        assert (current := hass.states.get(entity_id)) is not None, entity_id
        assert current.state == state, entity_id

    # Kept in the long-term statistics.
    cable = hass.states.get("sensor.cfos_power_brain_wallbox_cable_current_rating")
    assert cable is not None
    assert cable.attributes["state_class"] == "measurement"

    # Settings that go to flash are hidden until enabled.
    assert hass.states.get("number.cfos_power_brain_wallbox_fail_safe_current") is None
    assert hass.states.get("sensor.cfos_power_brain_wallbox_last_rfid") is None


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_hidden_entities(hass: HomeAssistant) -> None:
    expected = {
        "sensor.cfos_power_brain_wallbox_last_rfid": "04A1B2C3D4",
        "number.cfos_power_brain_wallbox_fail_safe_current": "6.0",
        "number.cfos_power_brain_wallbox_fail_safe_timeout": "300",
        "switch.cfos_power_brain_wallbox_default_charging_enabled": STATE_ON,
    }
    for entity_id, state in expected.items():
        assert (current := hass.states.get(entity_id)) is not None, entity_id
        assert current.state == state, entity_id


async def test_optional_entities(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    evse: MockModbusUnit,
    entity_registry: er.EntityRegistry,
) -> None:
    """A wallbox without meter, phase switching or relay 2 gets no entities for them."""
    evse.holding.update(wallbox(has_meter=False, s0_inputs=0))
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    entity_ids = {
        entry.entity_id
        for entry in er.async_entries_for_config_entry(
            entity_registry, config_entry.entry_id
        )
    }
    assert "sensor.cfos_power_brain_wallbox_power" not in entity_ids
    assert "sensor.cfos_power_brain_wallbox_session_energy" not in entity_ids
    assert "select.cfos_power_brain_wallbox_phase_mode" not in entity_ids
    assert "switch.cfos_power_brain_wallbox_relay_2" not in entity_ids
    assert "switch.cfos_power_brain_wallbox_charging_enabled" in entity_ids


async def test_meter_without_individual_phases(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    evse: MockModbusUnit,
    entity_registry: er.EntityRegistry,
) -> None:
    """Meter flag bit 0 clear: no phase currents, which would only read 0."""
    evse.holding[8057] = 0
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    entity_ids = {
        entry.entity_id
        for entry in er.async_entries_for_config_entry(
            entity_registry, config_entry.entry_id
        )
    }
    assert "sensor.cfos_power_brain_wallbox_current_l1" not in entity_ids
    assert "sensor.cfos_power_brain_wallbox_active_phases" not in entity_ids
    assert "sensor.cfos_power_brain_wallbox_power" in entity_ids


async def test_relay2_switch(
    hass: HomeAssistant, config_entry: MockConfigEntry, evse: MockModbusUnit
) -> None:
    evse.holding[8113] = 0b0110_0000_0000  # presence known, relay 2 fitted
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    writes = record_writes(evse)

    await hass.services.async_call(
        "switch",
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: "switch.cfos_power_brain_wallbox_relay_2"},
        blocking=True,
    )
    assert writes == [(8088, [1])]


@pytest.mark.usefixtures("init_integration")
async def test_controls_write_volatile_registers(
    hass: HomeAssistant, evse: MockModbusUnit
) -> None:
    writes = record_writes(evse)

    await hass.services.async_call(
        "number",
        SERVICE_SET_VALUE,
        {
            ATTR_ENTITY_ID: "number.cfos_power_brain_wallbox_charging_current_limit",
            ATTR_VALUE: 10.7,
        },
        blocking=True,
    )
    await hass.services.async_call(
        "switch",
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: "switch.cfos_power_brain_wallbox_charging_enabled"},
        blocking=True,
    )
    await hass.services.async_call(
        "select",
        SERVICE_SELECT_OPTION,
        {
            ATTR_ENTITY_ID: "select.cfos_power_brain_wallbox_phase_mode",
            ATTR_OPTION: "single_phase",
        },
        blocking=True,
    )
    await hass.services.async_call(
        "button",
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: "button.cfos_power_brain_wallbox_wake_up_vehicle"},
        blocking=True,
    )
    await hass.async_block_till_done()

    assert writes == [(8093, [107]), (8094, [0]), (8087, [1]), (8086, [5])]
    assert (
        state_of(hass, "number.cfos_power_brain_wallbox_charging_current_limit")
        == "10.7"
    )
    assert state_of(hass, "switch.cfos_power_brain_wallbox_charging_enabled") == "off"


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_flash_settings_skip_unchanged_writes(
    hass: HomeAssistant, evse: MockModbusUnit
) -> None:
    writes = record_writes(evse)
    entity_id = "number.cfos_power_brain_wallbox_default_charging_current_limit"

    for value in (16.0, 10.0):
        await hass.services.async_call(
            "number",
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
            blocking=True,
        )

    assert writes == [(8081, [100])]


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_flash_setting_compared_with_the_device(
    hass: HomeAssistant, evse: MockModbusUnit
) -> None:
    """Changed on the device since the last poll: setting the old value writes."""
    entity_id = "number.cfos_power_brain_wallbox_default_charging_current_limit"
    evse.holding[8081] = 100  # 10 A, set elsewhere; Home Assistant still shows 16
    assert state_of(hass, entity_id) == "16.0"
    writes = record_writes(evse)

    await hass.services.async_call(
        "number",
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 16.0},
        blocking=True,
    )

    assert writes == [(8081, [160])]


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_rejected_value(hass: HomeAssistant, evse: MockModbusUnit) -> None:
    writes = record_writes(evse)

    with pytest.raises(
        HomeAssistantError,
        match=r"^3 is neither 0 \(off\) nor within 6 to 63$",
    ):
        await hass.services.async_call(
            "number",
            SERVICE_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.cfos_power_brain_wallbox_cable_current_override",
                ATTR_VALUE: 3,
            },
            blocking=True,
        )
    assert writes == []


def test_polling_never_trips_the_fail_safe() -> None:
    """The slowest polling interval leaves room within the shortest timeout."""
    assert 2 * MAX_SCAN_INTERVAL <= MIN_FAIL_SAFE_DURATION


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_fail_safe_timeout_shorter_than_a_minute_is_rejected(
    hass: HomeAssistant, evse: MockModbusUnit
) -> None:
    writes = record_writes(evse)

    with pytest.raises(HomeAssistantError, match="neither 0"):
        await hass.services.async_call(
            "number",
            SERVICE_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.cfos_power_brain_wallbox_fail_safe_timeout",
                ATTR_VALUE: 5,
            },
            blocking=True,
        )
    assert writes == []


@pytest.mark.usefixtures("init_integration")
async def test_failed_write(hass: HomeAssistant, evse: MockModbusUnit) -> None:
    evse.fail_write(8094, ModbusTimeoutError("no answer"))

    with pytest.raises(HomeAssistantError, match="Writing failed: no answer"):
        await hass.services.async_call(
            "switch",
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: "switch.cfos_power_brain_wallbox_charging_enabled"},
            blocking=True,
        )


@pytest.mark.usefixtures("init_integration")
async def test_session_energy(
    hass: HomeAssistant, evse: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    entity_id = "sensor.cfos_power_brain_wallbox_session_energy"
    assert state_of(hass, entity_id) == "0.0"

    evse.holding[8058] = words(1_234_567 + 1500, 4)
    await poll(hass, freezer)
    assert state_of(hass, entity_id) == "1.5"

    # Unplugged: the finished session stays.
    evse.holding[8092] = 0
    evse.holding[8058] = words(1_234_567 + 1600, 4)
    await poll(hass, freezer)
    assert state_of(hass, entity_id) == "1.5"

    # The next vehicle starts a new session.
    evse.holding[8092] = 1
    await poll(hass, freezer)
    assert state_of(hass, entity_id) == "0.0"

    evse.holding[8092] = 2
    evse.holding[8058] = words(1_234_567 + 1600 + 250, 4)
    await poll(hass, freezer)
    assert state_of(hass, entity_id) == "0.25"


@pytest.mark.usefixtures("init_integration")
async def test_session_energy_through_a_fault(
    hass: HomeAssistant, evse: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """One poll in an error state does not end the session."""
    entity_id = "sensor.cfos_power_brain_wallbox_session_energy"
    plug = "binary_sensor.cfos_power_brain_wallbox_vehicle_connected"
    evse.holding[8058] = words(1_234_567 + 1500, 4)
    await poll(hass, freezer)
    assert state_of(hass, entity_id) == "1.5"

    evse.holding[8092] = 5  # F: error
    await poll(hass, freezer)
    assert state_of(hass, plug) == STATE_UNKNOWN
    assert state_of(hass, entity_id) == "1.5"

    evse.holding[8092] = 2  # charging again
    evse.holding[8058] = words(1_234_567 + 1700, 4)
    await poll(hass, freezer)
    assert state_of(hass, plug) == STATE_ON
    assert state_of(hass, entity_id) == "1.7"


@pytest.mark.usefixtures("init_integration")
async def test_total_energy_ignores_glitch(
    hass: HomeAssistant, evse: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    entity_id = "sensor.cfos_power_brain_wallbox_total_energy"

    # 0 Wh right after a controller restart keeps the last total: no reset.
    evse.holding[8058] = words(0, 4)
    await poll(hass, freezer)
    assert state_of(hass, entity_id) == "1234.567"

    evse.holding[8058] = words(1_234_000, 4)  # a hair below the last value
    await poll(hass, freezer)
    assert state_of(hass, entity_id) == "1234.567"

    evse.holding[8058] = words(1_240_000, 4)
    await poll(hass, freezer)
    assert state_of(hass, entity_id) == "1240.0"


@pytest.mark.usefixtures("init_integration")
async def test_total_takes_a_lasting_lower_reading(
    hass: HomeAssistant,
    evse: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A replaced meter reads a little lower for good: the total follows."""
    caplog.set_level(logging.INFO)
    entity_id = "sensor.cfos_power_brain_wallbox_total_energy"

    for wh, expected in (
        (1_234_000, "1234.567"),  # the first and second poll below: a dip
        (1_234_100, "1234.567"),
        (1_234_200, "1234.2"),  # the third in a row: the new total
        (1_234_300, "1234.3"),
    ):
        evse.holding[8058] = words(wh, 4)
        await poll(hass, freezer)
        assert state_of(hass, entity_id) == expected, wh

    assert caplog.text.count("for 3 polls; taking 1234200") == 1


@pytest.mark.usefixtures("entity_registry_enabled_by_default", "init_integration")
async def test_cable_override_above_the_cable_rating(
    hass: HomeAssistant, evse: MockModbusUnit, freezer: FrozenDateTimeFactory
) -> None:
    """A 16 A cable is plugged in: 20 A is refused, with the rating named."""
    evse.holding[8090] = 160
    await poll(hass, freezer)
    writes = record_writes(evse)

    with pytest.raises(
        HomeAssistantError,
        match=r"^20 A is above the plugged cable's rating of 16 A$",
    ):
        await hass.services.async_call(
            "number",
            SERVICE_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.cfos_power_brain_wallbox_cable_current_override",
                ATTR_VALUE: 20,
            },
            blocking=True,
        )
    assert writes == []


@pytest.mark.usefixtures("init_integration")
async def test_other_refusal_of_the_library(
    hass: HomeAssistant, evse: MockModbusUnit
) -> None:
    """A ValueError that names no rule is passed on with its text."""
    writes = record_writes(evse)

    with (
        patch(
            "custom_components.cfos_powerbrain.cfos_modbus.evse.EvseStatus.write",
            side_effect=ValueError("cannot scale"),
        ),
        pytest.raises(
            HomeAssistantError,
            match=r"^The device does not accept this value: cannot scale",
        ),
    ):
        await hass.services.async_call(
            "number",
            SERVICE_SET_VALUE,
            {
                ATTR_ENTITY_ID: "number.cfos_power_brain_wallbox_charging_current_limit",
                ATTR_VALUE: 10,
            },
            blocking=True,
        )
    assert writes == []
