"""The modbus integration's requirements, for testing another Home Assistant."""

from __future__ import annotations

import pytest

from tests.scripts import load_script

modbus_requirements = load_script("modbus_requirements")


def test_requirements(capsys: pytest.CaptureFixture[str]) -> None:
    modbus_requirements.main()

    requirements = capsys.readouterr().out.split()
    assert any(r.startswith("modbus-connection") for r in requirements)
