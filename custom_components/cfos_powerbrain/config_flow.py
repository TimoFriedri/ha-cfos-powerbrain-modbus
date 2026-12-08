"""Config flow for the cFos Power Brain Wallbox."""

from __future__ import annotations

from collections.abc import Iterable
import logging
from typing import Any, override

from modbus_connection import ModbusError, ModbusTcpParams
import probatio

from homeassistant import data_entry_flow
from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.field_visibility import FieldCondition
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
)

from .cfos_modbus import (
    DEFAULT_CHARGING_MANAGER_PORT,
    DEFAULT_CHARGING_MANAGER_UNIT_ID,
    DEFAULT_EVSE_PORT,
    DEFAULT_EVSE_UNIT_ID,
    S0_METER_PORTS,
    S0_METER_UNIT_IDS,
    CfosChargingManager,
    CfosDevice,
    CfosS0Meter,
    CfosWallbox,
    UnsupportedDeviceError,
)
from .const import (
    CONF_CHARGING_MANAGER,
    CONF_CHARGING_MANAGER_PORT,
    CONF_CHARGING_MANAGER_UNIT_ID,
    CONF_S0_METERS,
    CONF_UNIT_ID,
    DEFAULT_NAME,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .coordinator import CfosConfigEntry

_LOGGER = logging.getLogger(__name__)


class _Integer(probatio.Coerce[int]):
    """The number as an int; a fraction is refused rather than cut off.

    A ``Coerce``, so the form still serializes for the frontend: a bare
    function in a schema makes loading the flow fail with a server error.
    """

    def __init__(self) -> None:
        """Coerce to int."""
        super().__init__(int)

    @override
    def __call__(self, value: Any) -> int:
        """Return the value as an int, refused if it has a fraction."""
        if value != int(value):
            raise probatio.CoerceInvalid("expected a whole number")
        return int(value)


def _whole_number(maximum: int) -> probatio.All[Any]:
    """A whole number from 1 to ``maximum``, typed into a box."""
    return probatio.All(
        NumberSelector(
            NumberSelectorConfig(mode=NumberSelectorMode.BOX, min=1, max=maximum)
        ),
        _Integer(),
    )


PORT_FIELD = _whole_number(65535)
UNIT_ID_FIELD = _whole_number(247)

CONNECTION_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): TextSelector(),
        probatio.Required(CONF_PORT, default=DEFAULT_EVSE_PORT): PORT_FIELD,
        probatio.Required(CONF_UNIT_ID, default=DEFAULT_EVSE_UNIT_ID): UNIT_ID_FIELD,
    }
)

SCAN_INTERVAL_SCHEMA = {
    probatio.Required(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): probatio.All(
        NumberSelector(
            NumberSelectorConfig(
                mode=NumberSelectorMode.SLIDER,
                min=MIN_SCAN_INTERVAL,
                max=MAX_SCAN_INTERVAL,
                step=1,
                unit_of_measurement="s",
            )
        ),
        probatio.Coerce(int),
    ),
}

# The port and Modbus ID only show while it is on.
CHARGING_MANAGER_ON: FieldCondition = {"field": CONF_CHARGING_MANAGER, "value": True}

CHARGING_MANAGER_SCHEMA = {
    probatio.Required(CONF_CHARGING_MANAGER, default=False): BooleanSelector(),
    data_entry_flow.Required(
        CONF_CHARGING_MANAGER_PORT,
        default=DEFAULT_CHARGING_MANAGER_PORT,
        visible=CHARGING_MANAGER_ON,
    ): PORT_FIELD,
    data_entry_flow.Required(
        CONF_CHARGING_MANAGER_UNIT_ID,
        default=DEFAULT_CHARGING_MANAGER_UNIT_ID,
        visible=CHARGING_MANAGER_ON,
    ): UNIT_ID_FIELD,
}

STEP_USER_DATA_SCHEMA = CONNECTION_SCHEMA.extend(
    {**SCAN_INTERVAL_SCHEMA, **CHARGING_MANAGER_SCHEMA}
)

OPTIONS_SCHEMA = probatio.Schema(
    {
        **SCAN_INTERVAL_SCHEMA,
        probatio.Required(CONF_S0_METERS, default=[]): SelectSelector(
            SelectSelectorConfig(
                options=[str(number) for number in S0_METER_PORTS],
                multiple=True,
                translation_key=CONF_S0_METERS,
            )
        ),
        **CHARGING_MANAGER_SCHEMA,
    }
)


def _connection(user_input: dict[str, Any]) -> dict[str, Any]:
    """How to reach the wallbox: the host without blanks or IPv6 brackets."""
    return {
        CONF_HOST: user_input[CONF_HOST].strip().removeprefix("[").removesuffix("]"),
        CONF_PORT: user_input[CONF_PORT],
        CONF_UNIT_ID: user_input[CONF_UNIT_ID],
    }


async def _async_probe[DeviceT: CfosDevice](
    hass: HomeAssistant,
    device_type: type[DeviceT],
    params: ModbusTcpParams,
    unit_id: int,
    placeholders: dict[str, str],
) -> DeviceT | str:
    """Set a device up once: the device, or not_found, cannot_connect or unknown."""
    try:
        async with async_get_temporary_unit(hass, params, unit_id) as unit:
            device = device_type(unit)
            await device.async_ensure_setup()
    except UnsupportedDeviceError:
        return "not_found"
    except (ModbusError, HomeAssistantError) as err:
        placeholders["error"] = str(err)
        return "cannot_connect"
    except Exception:
        _LOGGER.exception("Unexpected error setting up the %s", device_type.__name__)
        return "unknown"
    return device


def _error(unit: str, reason: str) -> str:
    """The translation key of a failed probe of ``unit``."""
    return reason if reason == "unknown" else f"{unit}{reason}"


async def _async_identify_wallbox(
    hass: HomeAssistant,
    data: dict[str, Any],
    errors: dict[str, str],
    placeholders: dict[str, str],
) -> str | None:
    """Return the wallbox's serial number, or fill in the errors."""
    params = ModbusTcpParams(host=data[CONF_HOST], port=data[CONF_PORT])
    wallbox = await _async_probe(
        hass, CfosWallbox, params, data[CONF_UNIT_ID], placeholders
    )
    if isinstance(wallbox, str):
        errors["base"] = wallbox
        return None
    if serial := wallbox.serial_number:
        return serial
    errors["base"] = "not_found"  # nothing to tell this controller apart by
    return None


async def _async_check_charging_manager(
    hass: HomeAssistant,
    host: str,
    options: dict[str, Any],
    errors: dict[str, str],
    placeholders: dict[str, str],
) -> None:
    """Make sure the Charging Manager answers if it is switched on, or fill in the errors."""
    if not options[CONF_CHARGING_MANAGER]:
        return
    params = ModbusTcpParams(host=host, port=options[CONF_CHARGING_MANAGER_PORT])
    result = await _async_probe(
        hass,
        CfosChargingManager,
        params,
        options[CONF_CHARGING_MANAGER_UNIT_ID],
        placeholders,
    )
    if isinstance(result, str):
        errors["base"] = _error("charging_manager_", result)


async def _async_check_s0_meters(
    hass: HomeAssistant,
    host: str,
    numbers: Iterable[str],
    errors: dict[str, str],
    placeholders: dict[str, str],
) -> None:
    """Make sure each of the S0 meters answers, or fill in the errors."""
    for number in sorted(int(n) for n in numbers):
        params = ModbusTcpParams(host=host, port=S0_METER_PORTS[number])
        result = await _async_probe(
            hass, CfosS0Meter, params, S0_METER_UNIT_IDS[number], placeholders
        )
        if isinstance(result, str):
            errors["base"] = _error("s0_meter_", result)
            placeholders["number"] = str(number)
            return


class CfosPowerBrainConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for the cFos Power Brain Wallbox."""

    VERSION = 1

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: CfosConfigEntry) -> CfosOptionsFlow:
        """Create the options flow."""
        return CfosOptionsFlow()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the wallbox, the polling interval and the Charging Manager."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            # How to reach the wallbox is data; the rest can change in the options.
            data = _connection(user_input)
            options = {
                key: value for key, value in user_input.items() if key not in data
            }
            serial = await _async_identify_wallbox(
                self.hass, data, errors, placeholders
            )
            if serial is not None:
                await self.async_set_unique_id(serial)
                # A new address for it is Reconfigure's job, not a side effect.
                self._abort_if_unique_id_configured()
                await _async_check_charging_manager(
                    self.hass, data[CONF_HOST], options, errors, placeholders
                )
                if not errors:
                    # Another wallbox is told apart by its serial number.
                    title = DEFAULT_NAME
                    if self._async_current_entries(include_ignore=False):
                        title = f"{DEFAULT_NAME} {serial}"
                    return self.async_create_entry(
                        title=title, data=data, options=options
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, user_input
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change how the wallbox is reached, e.g. after a new IP address."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            data = _connection(user_input)
            serial = await _async_identify_wallbox(
                self.hass, data, errors, placeholders
            )
            if serial is not None:
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(entry, data=data)

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, user_input or entry.data
            ),
            errors=errors,
            description_placeholders=placeholders,
        )


class CfosOptionsFlow(OptionsFlowWithReload):
    """Polling interval, the S0 meters and the Charging Manager."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            host = self.config_entry.data[CONF_HOST]
            # Meters already on keep their options even while they do not answer.
            added = set(user_input[CONF_S0_METERS]) - set(
                self.config_entry.options.get(CONF_S0_METERS, [])
            )
            await _async_check_s0_meters(self.hass, host, added, errors, placeholders)
            if not errors:
                await _async_check_charging_manager(
                    self.hass, host, user_input, errors, placeholders
                )
            if not errors:
                # Hidden fields are left out of the input: keep what they held,
                # so the Charging Manager's port and ID survive switching it off.
                return self.async_create_entry(
                    data={**self.config_entry.options, **user_input}
                )

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
            description_placeholders=placeholders,
        )
