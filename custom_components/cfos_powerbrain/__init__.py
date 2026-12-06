"""The cFos Power Brain Wallbox integration, over Modbus TCP."""

from __future__ import annotations

from datetime import timedelta

from modbus_connection import ModbusTcpParams, ModbusUnit
from yarl import URL

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.device_registry import ChildDeviceInfo, DeviceInfo
from homeassistant.helpers.typing import ConfigType

from .cfos_modbus import (
    S0_METER_PORTS,
    S0_METER_UNIT_IDS,
    CfosChargingManager,
    CfosDevice,
    CfosS0Meter,
    CfosWallbox,
)
from .const import (
    CONF_CHARGING_MANAGER,
    CONF_CHARGING_MANAGER_PORT,
    CONF_CHARGING_MANAGER_UNIT_ID,
    CONF_S0_METERS,
    CONF_UNIT_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MANUFACTURER,
    SETTINGS_SCAN_INTERVAL,
)
from .coordinator import CfosConfigEntry, CfosCoordinator, CfosRuntimeData, CfosUnitData
from .services import async_setup_services

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, whether or not an entry is loaded."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CfosConfigEntry) -> None:
    """Set up a cFos Power Brain Wallbox from a config entry."""
    serial = entry.unique_id
    assert serial is not None
    interval = timedelta(
        seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )

    wallbox = CfosWallbox(
        _async_get_unit(hass, entry, entry.data[CONF_PORT], entry.data[CONF_UNIT_ID])
    )
    readings, settings = _coordinators(hass, entry, wallbox, interval, entry.title)
    # The first read identifies the wallbox and settles its optional blocks,
    # which decides the entities, so it must succeed before them. The
    # settings are not needed for that; their entities go unavailable while
    # the settings block does not answer instead of holding up the rest.
    await readings.async_config_entry_first_refresh()
    if wallbox.serial_number != serial:
        # Another controller answers at the address, e.g. after two wallboxes
        # swapped their DHCP leases: never control it as this one.
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="other_wallbox",
            translation_placeholders={
                "found": wallbox.serial_number or "-",
                "expected": serial,
            },
        )
    await settings.async_refresh()

    identity = wallbox.identity
    wallbox_info = DeviceInfo(
        identifiers={(DOMAIN, serial)},
        manufacturer=MANUFACTURER,
        model=identity.name or "cFos Power Brain Controller",
        name=entry.title,
        serial_number=serial,
        sw_version=identity.firmware_version,
        configuration_url=_configuration_url(entry),
    )
    runtime_data = CfosRuntimeData(
        wallbox=CfosUnitData(
            device=wallbox,
            readings=readings,
            settings=settings,
            device_info=wallbox_info,
            unique_id_prefix=serial,
        )
    )
    # Registered up front: it is the parent of the S0 meters' child devices.
    wallbox_device = dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=entry.entry_id, device_info=wallbox_info
    )

    for number in sorted(int(n) for n in entry.options.get(CONF_S0_METERS, [])):
        runtime_data.s0_meters[number] = await _async_setup_s0_meter(
            hass, entry, serial, interval, number, wallbox_device.id
        )
    if entry.options.get(CONF_CHARGING_MANAGER):
        runtime_data.charging_manager = await _async_setup_charging_manager(
            hass, entry, serial, interval
        )
    _async_remove_stale_devices(hass, entry)

    entry.runtime_data = runtime_data
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def _async_setup_s0_meter(
    hass: HomeAssistant,
    entry: CfosConfigEntry,
    serial: str,
    interval: timedelta,
    number: int,
    wallbox_device_id: str,
) -> CfosUnitData[CfosS0Meter]:
    """Reach an S0 meter input of the wallbox's controller."""
    meter = CfosS0Meter(
        _async_get_unit(hass, entry, S0_METER_PORTS[number], S0_METER_UNIT_IDS[number])
    )
    readings, settings = _coordinators(
        hass, entry, meter, interval, f"{entry.title} S0 meter {number}", optional=True
    )
    # Optional: its entities go unavailable while it does not answer instead
    # of holding up the wallbox. Its settings wait for their own poll then,
    # so an unreachable meter costs one timeout, not two.
    await readings.async_refresh()
    if readings.last_update_success:
        await settings.async_refresh()
    prefix = f"{serial}_s0_{number}"
    return CfosUnitData(
        device=meter,
        readings=readings,
        settings=settings,
        # An input of the controller, so a part of the wallbox device. The
        # S0 device of an older version becomes a child in place.
        device_info=ChildDeviceInfo(
            identifiers={(DOMAIN, prefix)},
            parent_device_id=wallbox_device_id,
            translation_key="s0_meter",
            translation_placeholders={"number": str(number)},
        ),
        unique_id_prefix=prefix,
    )


async def _async_setup_charging_manager(
    hass: HomeAssistant, entry: CfosConfigEntry, serial: str, interval: timedelta
) -> CfosUnitData[CfosChargingManager]:
    """Reach the Charging Manager through its SunSpec server, next to the wallbox."""
    manager = CfosChargingManager(
        _async_get_unit(
            hass,
            entry,
            entry.options[CONF_CHARGING_MANAGER_PORT],
            entry.options[CONF_CHARGING_MANAGER_UNIT_ID],
        )
    )
    readings, settings = _coordinators(
        hass, entry, manager, interval, f"{entry.title} Charging Manager", optional=True
    )
    await readings.async_refresh()
    if readings.last_update_success:
        await settings.async_refresh()
    else:
        # The coordinator has logged the failure. The entities follow the
        # models the scan finds, so set up again once the server answers
        # rather than leaving them out.
        @callback
        def _async_reload_once_answered() -> None:
            if readings.last_update_success:
                hass.config_entries.async_schedule_reload(entry.entry_id)

        entry.async_on_unload(readings.async_add_listener(_async_reload_once_answered))

    common = manager.common
    return CfosUnitData(
        device=manager,
        readings=readings,
        settings=settings,
        device_info=DeviceInfo(
            identifiers={(DOMAIN, f"{serial}_charging_manager")},
            manufacturer=MANUFACTURER,
            model=(common.model if common else None) or "Charging Manager",
            translation_key="charging_manager",
            serial_number=manager.serial_number,
            sw_version=manager.firmware_version,
            configuration_url=_configuration_url(entry),
        ),
        unique_id_prefix=f"{serial}_charging_manager",
    )


def _device_identifiers(entry: CfosConfigEntry) -> set[tuple[str, str]]:
    """The identifiers of the devices the entry provides with its options."""
    serial = entry.unique_id
    assert serial is not None
    identifiers = {(DOMAIN, serial)}
    identifiers |= {
        (DOMAIN, f"{serial}_s0_{number}")
        for number in entry.options.get(CONF_S0_METERS, [])
    }
    if entry.options.get(CONF_CHARGING_MANAGER):
        identifiers.add((DOMAIN, f"{serial}_charging_manager"))
    return identifiers


@callback
def _async_remove_stale_devices(hass: HomeAssistant, entry: CfosConfigEntry) -> None:
    """Remove the devices, with their entities, of units switched off."""
    registry = dr.async_get(hass)
    current = _device_identifiers(entry)
    devices: list[dr.AnyDeviceEntry] = [
        *dr.async_entries_for_config_entry(registry, entry.entry_id),
        *dr.async_child_entries_for_config_entry(registry, entry.entry_id),
    ]
    for device in devices:
        if not device.identifiers & current:
            registry.async_remove_device(device.id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: CfosConfigEntry, device: dr.AnyDeviceEntry
) -> bool:
    """Let a device be deleted in the UI once the entry no longer provides it."""
    return not device.identifiers & _device_identifiers(entry)


def _configuration_url(entry: CfosConfigEntry) -> str:
    """The web interface on the wallbox's host; an IPv6 address in brackets."""
    return str(URL.build(scheme="http", host=entry.data[CONF_HOST]))


@callback
def _async_get_unit(
    hass: HomeAssistant, entry: CfosConfigEntry, port: int, unit_id: int
) -> ModbusUnit:
    """A unit on the wallbox's host, over a connection the modbus integration shares."""
    params = ModbusTcpParams(host=entry.data[CONF_HOST], port=port)
    return async_get_unit(hass, entry, params, unit_id)


def _coordinators(
    hass: HomeAssistant,
    entry: CfosConfigEntry,
    device: CfosDevice,
    interval: timedelta,
    name: str,
    *,
    optional: bool = False,
) -> tuple[CfosCoordinator, CfosCoordinator]:
    """Coordinators for a unit's readings, every ``interval``, and its settings."""
    return (
        CfosCoordinator(
            hass, entry, device.async_update_readings, interval, name, optional=optional
        ),
        CfosCoordinator(
            hass,
            entry,
            device.async_update_settings,
            SETTINGS_SCAN_INTERVAL,
            f"{name} settings",
            optional=optional,
        ),
    )


async def async_unload_entry(hass: HomeAssistant, entry: CfosConfigEntry) -> None:
    """Unload a config entry; the modbus integration closes the connections."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
