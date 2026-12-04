"""The bug-report script keeps what identifies the owner out of its output."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

from modbus_connection.mock import MockModbusUnit
import pytest

from cfos_modbus import REDACTED, CfosWallbox
from tests.registers import SERIAL, wallbox

RFID = "04A1B2C3D4"


@pytest.fixture(scope="module")
def dump_registers() -> ModuleType:
    """The script, imported as a module."""
    path = Path(__file__).parents[2] / "script" / "dump_registers.py"
    spec = importlib.util.spec_from_file_location("dump_registers", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def unit(mock_modbus_unit: MockModbusUnit) -> MockModbusUnit:
    mock_modbus_unit.holding.update(wallbox())
    return mock_modbus_unit


async def test_redacted_by_default(
    dump_registers: ModuleType, unit: MockModbusUnit
) -> None:
    result = await dump_registers._dump(CfosWallbox(unit), raw=True, redact=True)

    text = json.dumps(result, default=str)
    assert SERIAL not in text
    assert RFID not in text
    assert result["identity"]["serial_number"] == REDACTED
    assert result["status"]["last_rfid"] == REDACTED
    assert result["raw"]["holding"][8008] == REDACTED
    assert result["raw"]["holding"][8096] == REDACTED
    # Everything else is kept.
    assert result["raw"]["holding"][8092] == 2


async def test_unredacted_on_request(
    dump_registers: ModuleType, unit: MockModbusUnit
) -> None:
    result = await dump_registers._dump(CfosWallbox(unit), raw=True, redact=False)

    assert result["identity"]["serial_number"] == SERIAL
    assert result["status"]["last_rfid"] == RFID
