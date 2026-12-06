"""Sensors of the cFos Power Brain Wallbox."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
import logging
from operator import attrgetter
from typing import Any, Self, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.helpers.typing import StateType
from homeassistant.util import slugify

from .cfos_modbus import (
    METERS,
    CfosChargingManager,
    CfosDevice,
    CfosWallbox,
    ChargePilotState,
    CmMeter,
    CmVariables,
    CmVariablesLongName,
    EvseHealth,
    EvseMeter,
    EvseStatus,
    S0MeterReadings,
    find_variable,
)
from .coordinator import CfosConfigEntry, CfosUnitData
from .entity import CfosEntity, CfosEntityDescription, supported_entities

PARALLEL_UPDATES = 0

_LOGGER = logging.getLogger(__name__)

DIP_POLLS = 3
"""Polls in a row a total may read lower before that becomes the new total."""


@dataclass(frozen=True, kw_only=True)
class CfosSensorEntityDescription[ComponentT](
    SensorEntityDescription, CfosEntityDescription
):
    """Describe a sensor reading one value of a cFos unit's component."""

    value_fn: Callable[[ComponentT], StateType]


def _phase_currents(
    component: str,
    *,
    key: str = "current",
    translation_key: str = "phase_current",
    enabled: bool = True,
    exists_fn: Callable[[Any], bool] | None = None,
) -> tuple[CfosSensorEntityDescription[Any], ...]:
    """Describe the three phase currents of a meter component."""
    return tuple(
        CfosSensorEntityDescription[Any](
            key=f"{key}_l{phase}",
            translation_key=translation_key,
            translation_placeholders={"phase": f"L{phase}"},
            component=component,
            device_class=SensorDeviceClass.CURRENT,
            native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=1,
            entity_registry_enabled_default=enabled,
            exists_fn=exists_fn,
            value_fn=attrgetter(f"current_l{phase}"),
        )
        for phase in (1, 2, 3)
    )


# Meter flag bit 0 (8057): the meter has individual phases.
_HAS_PHASE_CURRENTS = attrgetter("has_phase_currents")

WALLBOX_SENSORS: tuple[CfosSensorEntityDescription[Any], ...] = (
    CfosSensorEntityDescription[EvseStatus](
        key="charge_pilot_state",
        translation_key="charge_pilot_state",
        component="status",
        device_class=SensorDeviceClass.ENUM,
        options=[state.name.lower() for state in ChargePilotState],
        value_fn=lambda status: (
            None if (state := status.charge_pilot_state) is None else state.name.lower()
        ),
    ),
    CfosSensorEntityDescription[EvseStatus](
        key="charging_current",
        translation_key="charging_current",
        component="status",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda status: status.charging_current,
    ),
    CfosSensorEntityDescription[EvseStatus](
        key="cable_current",
        translation_key="cable_current",
        component="status",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        value_fn=lambda status: status.cable_current,
    ),
    CfosSensorEntityDescription[EvseStatus](
        key="last_rfid",
        translation_key="last_rfid",
        component="status",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda status: status.last_rfid or None,
    ),
    CfosSensorEntityDescription[EvseMeter](
        key="power",
        component="meter",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda meter: meter.power,
    ),
    CfosSensorEntityDescription[EvseMeter](
        key="energy",
        translation_key="total_energy",
        component="meter",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda meter: meter.energy,
    ),
    *_phase_currents("meter", exists_fn=_HAS_PHASE_CURRENTS),
    CfosSensorEntityDescription[EvseMeter](
        key="active_phases",
        translation_key="active_phases",
        component="meter",
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=_HAS_PHASE_CURRENTS,
        value_fn=lambda meter: meter.active_phases,
    ),
    CfosSensorEntityDescription[EvseHealth](
        key="temperature",
        translation_key="controller_temperature",
        component="health",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda health: health.temperature,
    ),
    CfosSensorEntityDescription[EvseHealth](
        key="restart_count",
        translation_key="restart_count",
        component="health",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda health: health.restart_count,
    ),
)

S0_METER_SENSORS: tuple[CfosSensorEntityDescription[Any], ...] = (
    CfosSensorEntityDescription[S0MeterReadings](
        key="power",
        component="readings",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda readings: readings.power,
    ),
    CfosSensorEntityDescription[S0MeterReadings](
        key="energy",
        translation_key="total_energy",
        component="readings",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda readings: readings.energy,
    ),
    *_phase_currents("readings", exists_fn=_HAS_PHASE_CURRENTS),
    CfosSensorEntityDescription[S0MeterReadings](
        key="pulses",
        translation_key="pulses",
        component="readings",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda readings: readings.pulses,
    ),
    CfosSensorEntityDescription[S0MeterReadings](
        key="time_per_pulse",
        translation_key="time_per_pulse",
        component="readings",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda readings: readings.time_per_pulse,
    ),
)

CHARGING_MANAGER_SENSORS: tuple[CfosSensorEntityDescription[Any], ...] = (
    *(
        CfosSensorEntityDescription[CmMeter](
            key=f"{name}_power",
            translation_key=f"{name}_power",
            component=name,
            device_class=SensorDeviceClass.POWER,
            native_unit_of_measurement=UnitOfPower.WATT,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=0,
            value_fn=lambda meter: meter.power,
        )
        for name in METERS
    ),
    *_phase_currents(
        "grid",
        key="grid_current",
        translation_key="grid_current",
        enabled=False,
    ),
    *_phase_currents(
        "wallbox_available",
        key="wallbox_available_current",
        translation_key="wallbox_available_current",
        enabled=False,
    ),
    *(
        CfosSensorEntityDescription[CmMeter](
            key=f"grid_energy_{direction}",
            translation_key=f"grid_energy_{direction}",
            component="grid",
            device_class=SensorDeviceClass.ENERGY,
            native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
            suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            state_class=SensorStateClass.TOTAL_INCREASING,
            entity_registry_enabled_default=False,
            value_fn=attrgetter(f"energy_{direction}"),
        )
        for direction in ("imported", "exported")
    ),
)

SESSION_ENERGY = CfosSensorEntityDescription[EvseMeter](
    key="session_energy",
    translation_key="session_energy",
    component="meter",
    device_class=SensorDeviceClass.ENERGY,
    native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    state_class=SensorStateClass.TOTAL_INCREASING,
    suggested_display_precision=2,
    value_fn=lambda meter: None,  # derived, see CfosSessionEnergySensor
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CfosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    runtime_data = entry.runtime_data
    wallbox = runtime_data.wallbox
    entities: list[SensorEntity] = []
    entities += supported_entities(wallbox, WALLBOX_SENSORS, _create)
    entities += supported_entities(wallbox, [SESSION_ENERGY], CfosSessionEnergySensor)
    for meter in runtime_data.s0_meters.values():
        entities += supported_entities(meter, S0_METER_SENSORS, _create)
    if (manager := runtime_data.charging_manager) is not None:
        entities += supported_entities(manager, CHARGING_MANAGER_SENSORS, _create)
        entities += _variable_sensors(manager)
    async_add_entities(entities)


def _variable_sensors(
    manager: CfosUnitData[CfosChargingManager],
) -> list[CfosSensor[CfosChargingManager]]:
    """One sensor per named variable, keyed by name so it survives reordering.

    Names that only differ in case or punctuation, like "PV Mode" and
    "pv_mode", would share a key; later ones get their position appended.
    The sensors are read-only on purpose: writing a value replaces the
    variable's formula, so that is the separate set_charging_manager_variable
    action.
    """
    sensors: list[CfosSensor[CfosChargingManager]] = []
    keys: set[str] = set()
    for index, name in enumerate(manager.device.variable_names):
        if not name:
            continue
        key = f"variable_{slugify(name)}"
        if key in keys:
            key = f"{key}_{index + 1}"
        keys.add(key)
        description = CfosSensorEntityDescription[CmVariables | CmVariablesLongName](
            key=key,
            translation_key="variable",
            translation_placeholders={"name": name},
            component="variables",
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=_variable_value(name),
        )
        sensors.append(CfosSensor(manager, description))
    return sensors


def _variable_value(
    name: str,
) -> Callable[[CmVariables | CmVariablesLongName], StateType]:
    """Read the value of the variable called ``name``, wherever it is now."""

    def value(variables: CmVariables | CmVariablesLongName) -> StateType:
        variable = find_variable(variables, name)
        return None if variable is None else variable.value

    return value


def _create[DeviceT: CfosDevice](
    unit: CfosUnitData[DeviceT], description: CfosSensorEntityDescription[Any]
) -> CfosSensor[DeviceT]:
    """A plain sensor, or one that ignores brief dips of a total."""
    if description.state_class is SensorStateClass.TOTAL_INCREASING:
        return CfosTotalSensor(unit, description)
    return CfosSensor(unit, description)


class CfosSensor[DeviceT: CfosDevice](CfosEntity[DeviceT], SensorEntity):
    """A sensor reading one value of a cFos unit."""

    entity_description: CfosSensorEntityDescription[Any]

    @property
    @override
    def native_value(self) -> StateType | date | datetime | Decimal:
        """The value from the most recent poll."""
        return self._polled_value()

    def _polled_value(self) -> StateType:
        """The description's value of the component, None while it is absent."""
        component = self._component
        if component is None:
            return None
        return self.entity_description.value_fn(component)


class CfosDerivedSensor[DeviceT: CfosDevice](CfosSensor[DeviceT]):
    """A sensor whose value is worked out from successive polls."""

    @property
    @override
    def native_value(self) -> StateType | date | datetime | Decimal:
        """The value worked out so far."""
        return self._attr_native_value

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Take the new value."""
        self._process_data()
        super()._handle_coordinator_update()

    def _process_data(self) -> None:
        """Take the value from the most recent poll."""
        raise NotImplementedError


class CfosTotalSensor[DeviceT: CfosDevice](CfosDerivedSensor[DeviceT]):
    """A counter that ignores a brief dip just below the last reading.

    Meters briefly report a little less now and then; a total_increasing
    sensor that goes down makes Home Assistant warn about it. A lower reading
    that lasts, e.g. after the meter was replaced, becomes the new total
    after ``DIP_POLLS`` polls.
    """

    _dips = 0

    @override
    async def async_added_to_hass(self) -> None:
        """Take the total from the poll made during setup."""
        await super().async_added_to_hass()
        self._process_data()

    @override
    def _process_data(self) -> None:
        """Keep the new value unless it is a glitch just below the last one."""
        value = self._polled_value()
        if not isinstance(value, int | float):
            return
        last = self._attr_native_value
        if isinstance(last, int | float) and last * 0.99 <= value < last:
            self._dips += 1
            if self._dips < DIP_POLLS:
                return
            _LOGGER.info(
                "%s has read below its last total %s for %s polls; taking %s",
                self.entity_id,
                last,
                DIP_POLLS,
                value,
            )
        self._dips = 0
        self._attr_native_value = value


@dataclass
class SessionExtraStoredData(ExtraStoredData):
    """What the session energy sensor needs across a restart."""

    native_value: float | None
    start_energy: int | None
    vehicle_connected: bool

    @override
    def as_dict(self) -> dict[str, Any]:
        """The data as a dict, for the restore state store."""
        return asdict(self)

    @classmethod
    def from_dict(cls, restored: dict[str, Any]) -> Self | None:
        """Rebuild the data, or None if the stored shape is unknown."""
        try:
            return cls(
                restored["native_value"],
                restored["start_energy"],
                restored["vehicle_connected"],
            )
        except KeyError:
            return None


class CfosSessionEnergySensor(CfosDerivedSensor[CfosWallbox], RestoreEntity):
    """Energy charged since the vehicle was plugged in.

    Derived from the meter total: the session starts when the control pilot
    sees a vehicle and the value stays after unplugging, until the next one.
    """

    _start_energy: int | None = None
    _vehicle_connected = False

    @property
    @override
    def extra_restore_state_data(self) -> SessionExtraStoredData:
        """Remember where the session started."""
        value = self._attr_native_value
        return SessionExtraStoredData(
            float(value) if isinstance(value, int | float) else None,
            self._start_energy,
            self._vehicle_connected,
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Pick up the session where it was before the restart."""
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None and (
            data := SessionExtraStoredData.from_dict(extra.as_dict())
        ) is not None:
            self._attr_native_value = data.native_value
            self._start_energy = data.start_energy
            self._vehicle_connected = data.vehicle_connected
        self._process_data()

    @override
    def _process_data(self) -> None:
        """Start a session on plug-in, and count energy while it lasts."""
        meter = self.device.meter
        connected = self.device.status.vehicle_connected
        if meter is None or meter.energy is None or connected is None:
            return
        energy = meter.energy
        if connected:
            if (
                not self._vehicle_connected
                or self._start_energy is None
                or energy < self._start_energy
            ):
                self._start_energy = energy
            self._attr_native_value = round((energy - self._start_energy) / 1000, 3)
        self._vehicle_connected = connected
