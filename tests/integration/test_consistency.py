"""Translations, icons, entity descriptions and the README stay consistent."""

from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
import re
from types import ModuleType
from typing import Any

from modbus_connection.mock import MockModbusConnection

from custom_components.cfos_powerbrain import (
    binary_sensor,
    button,
    number,
    select,
    sensor,
    switch,
)
from custom_components.cfos_powerbrain.cfos_modbus import (
    CfosChargingManager,
    CfosDevice,
    CfosS0Meter,
    CfosWallbox,
    InvalidValueError,
)
from custom_components.cfos_powerbrain.entity import (
    CfosEntityDescription,
    CfosFieldEntityDescription,
)
from tests.registers import charging_manager, s0_meter, wallbox

ROOT = Path(__file__).parents[2]
INTEGRATION = ROOT / "custom_components" / "cfos_powerbrain"
PLATFORMS: dict[str, ModuleType] = {
    "binary_sensor": binary_sensor,
    "button": button,
    "number": number,
    "select": select,
    "sensor": sensor,
    "switch": switch,
}
DYNAMIC_KEYS = {("sensor", "variable"), ("switch", "flag")}
"""Translation keys of entities made per variable or flag, not by a description."""


def _load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def _strings(node: dict[str, Any], path: str = "") -> Iterator[tuple[str, str]]:
    """Every text of a translation file, by its dotted path."""
    for key, value in node.items():
        if isinstance(value, dict):
            yield from _strings(value, f"{path}{key}.")
        else:
            yield f"{path}{key}", value


def _descriptions(module: ModuleType) -> Iterator[CfosEntityDescription]:
    """The entity descriptions a platform module defines."""
    for value in vars(module).values():
        items = value if isinstance(value, tuple) else (value,)
        yield from (item for item in items if isinstance(item, CfosEntityDescription))


def _described_keys() -> set[tuple[str, str]]:
    """The translation keys the descriptions use, by platform."""
    return {
        (platform, description.translation_key)
        for platform, module in PLATFORMS.items()
        for description in _descriptions(module)
        if description.translation_key
    } | DYNAMIC_KEYS


def test_german_matches_english() -> None:
    """The same texts, with the same placeholders."""
    english = dict(_strings(_load(INTEGRATION / "translations" / "en.json")))
    german = dict(_strings(_load(INTEGRATION / "translations" / "de.json")))

    assert german.keys() == english.keys()
    for path, text in english.items():
        placeholders = set(re.findall(r"\{(\w+)\}", text))
        assert set(re.findall(r"\{(\w+)\}", german[path])) == placeholders, path


def test_entity_translations_are_used() -> None:
    """Every described entity has a name, and every name an entity."""
    english = _load(INTEGRATION / "translations" / "en.json")["entity"]
    translated = {(platform, key) for platform, keys in english.items() for key in keys}

    assert _described_keys() == translated


def test_icons_belong_to_entities() -> None:
    icons = _load(INTEGRATION / "icons.json")["entity"]

    for platform, keys in icons.items():
        for key in keys:
            assert (platform, key) in _described_keys(), (platform, key)


def test_readme_names_every_entity() -> None:
    """The README tables use the entities' names, up to their placeholders."""
    readme = (ROOT / "README.md").read_text()
    english = _load(INTEGRATION / "translations" / "en.json")["entity"]

    missing = [
        name
        for keys in english.values()
        for value in keys.values()
        if (name := value["name"].split("{")[0].strip()) not in readme
    ]
    assert not missing


async def _device(device_type: type[CfosDevice], registers: dict[int, Any]) -> Any:
    """A device read once from a register image."""
    unit = MockModbusConnection().for_unit(1)
    unit.holding.update(registers)
    device = device_type(unit)
    await device.async_update()
    return device


async def test_descriptions_match_the_components() -> None:
    """Each description names a component and field the device has."""
    devices = {
        "WALLBOX": await _device(CfosWallbox, wallbox()),
        "S0_METER": await _device(CfosS0Meter, s0_meter()),
        "CHARGING_MANAGER": await _device(CfosChargingManager, charging_manager()),
    }
    checked = 0
    for module in PLATFORMS.values():
        for name, value in vars(module).items():
            prefix = next((p for p in devices if name.startswith(p)), None)
            if prefix is None or not isinstance(value, tuple):
                continue
            for description in value:
                component = getattr(devices[prefix], description.component)
                assert component is not None, (name, description.key)
                if isinstance(description, CfosFieldEntityDescription):
                    assert hasattr(component, description.field), description.key
                if (value_fn := getattr(description, "value_fn", None)) is not None:
                    value_fn(component)  # reads what it names
                checked += 1
    assert checked > 40


def test_every_refusal_is_translated() -> None:
    """Each rule of InvalidValueError has a message, with the rule's numbers."""
    english = _load(INTEGRATION / "translations" / "en.json")["exceptions"]

    for reason, message in InvalidValueError.MESSAGES.items():
        key = f"invalid_value_{reason}"
        assert key in english, key
        translated = set(re.findall(r"\{(\w+)\}", english[key]["message"]))
        assert translated == set(re.findall(r"\{(\w+)\}", message)), key
