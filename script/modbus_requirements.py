"""Print the requirements of the installed Home Assistant's modbus integration.

The integration has no requirements of its own: its Modbus connections come
from Home Assistant's modbus integration, which installs its requirements at
run time. A test environment upgraded to another Home Assistant needs them:

    uv pip install $(uv run --no-sync python script/modbus_requirements.py)

The manifest is read by path; importing the modbus package would need them.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path


def main() -> None:
    """Print the requirements, separated by spaces."""
    spec = importlib.util.find_spec("homeassistant")
    assert spec is not None and spec.origin is not None
    manifest = Path(spec.origin).parent / "components" / "modbus" / "manifest.json"
    print(" ".join(json.loads(manifest.read_text())["requirements"]))


if __name__ == "__main__":
    main()
