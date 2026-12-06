"""Base entity for the cFos Power Brain Wallbox."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, override

from modbus_connection import ModbusError
from modbus_connection.model.sunspec import SunSpecError

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .cfos_modbus import CfosDevice, InvalidValueError
from .const import DOMAIN
from .coordinator import CfosCoordinator, CfosUnitData


@dataclass(frozen=True, kw_only=True)
class CfosEntityDescription(EntityDescription):
    """Describe an entity backed by one component of a cFos unit."""

    component: str
    """Attribute name of the component on the device, e.g. ``status``."""

    exists_fn: Callable[[Any], bool] | None = None
    """Whether the component has what the entity controls, settled at setup."""

    def supported(self, device: CfosDevice) -> bool:
        """Whether to create the entity for this device."""
        component = getattr(device, self.component)
        return component is not None and (
            self.exists_fn is None or self.exists_fn(component)
        )


@dataclass(frozen=True, kw_only=True)
class CfosFieldEntityDescription(CfosEntityDescription):
    """Describe an entity that shows and writes one field of a component."""

    field: str
    """Attribute name of the field on the component."""

    flash: bool = False
    """The device stores the field in flash, so unchanged values are not written."""


def supported_entities[
    DeviceT: CfosDevice,
    DescriptionT: CfosEntityDescription,
    EntityT,
](
    unit: CfosUnitData[DeviceT],
    descriptions: Iterable[DescriptionT],
    create: Callable[[CfosUnitData[DeviceT], DescriptionT], EntityT],
) -> list[EntityT]:
    """The entities of the descriptions the unit supports."""
    return [create(unit, d) for d in descriptions if d.supported(unit.device)]


class CfosEntity[DeviceT: CfosDevice](CoordinatorEntity[CfosCoordinator]):
    """An entity of one cFos Modbus unit."""

    _attr_has_entity_name = True
    entity_description: CfosEntityDescription

    def __init__(
        self, unit: CfosUnitData[DeviceT], description: CfosEntityDescription
    ) -> None:
        """Initialize the entity."""
        super().__init__(unit.coordinator_for(description.component))
        self.entity_description = description
        self.device: DeviceT = unit.device
        self._attr_unique_id = f"{unit.unique_id_prefix}_{description.key}"
        self._attr_device_info = unit.device_info

    @property
    def _component(self) -> Any:
        """The component this entity shows, or None while the device lacks it."""
        return getattr(self.device, self.entity_description.component)

    @property
    @override
    def available(self) -> bool:
        """Whether this entity's component answered the most recent poll."""
        if not super().available or self.coordinator.data is None:
            return False
        return self.entity_description.component not in self.coordinator.data.failed

    async def _async_write(self, write: Awaitable[None]) -> None:
        """Run a write, report a failure in the UI, then read the device back.

        The read-back is immediate rather than debounced, so a control shows
        what the device accepted even when several writes follow each other.
        """
        try:
            await write
        except InvalidValueError as err:
            # Worded here, in the user's language, rather than by the library.
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=f"invalid_value_{err.reason}",
                translation_placeholders={
                    name: f"{number:g}"
                    for name, number in {"value": err.value, **err.limits}.items()
                },
            ) from err
        except ValueError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="invalid_value",
                translation_placeholders={"error": str(err)},
            ) from err
        except (ModbusError, SunSpecError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.coordinator.async_refresh()


class CfosFieldEntity[DeviceT: CfosDevice](CfosEntity[DeviceT]):
    """An entity that shows and writes one field of a component."""

    entity_description: CfosFieldEntityDescription

    @property
    def _field_value(self) -> Any:
        """The field from the most recent poll, None while the component is absent."""
        return getattr(self._component, self.entity_description.field, None)

    async def _async_write_field(self, value: float) -> None:
        """Write the field; one kept in flash only when the device holds another."""
        description = self.entity_description
        component = self._component

        async def write() -> None:
            if description.flash:
                # The last poll of the settings may be minutes old.
                await component.async_update()
                if value == getattr(component, description.field):
                    return
            await component.write(description.field, value)

        await self._async_write(write())
