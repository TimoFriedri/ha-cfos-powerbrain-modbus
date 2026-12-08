"""The flows' forms load in the frontend.

The frontend gets a form's schema as JSON. A validator the serializer does not
know makes starting the flow fail with 500 Internal Server Error, which
starting a flow in Python does not show: these tests go through the HTTP API.
"""

from __future__ import annotations

from typing import Any

from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import ClientSessionGenerator

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.cfos_powerbrain.const import DOMAIN


async def _form(
    hass: HomeAssistant, hass_client: ClientSessionGenerator, url: str, body: Any
) -> list[dict[str, Any]]:
    """Start a flow over HTTP and return its form's fields."""
    assert await async_setup_component(hass, "config", {})
    client = await hass_client()
    response = await client.post(url, json=body)
    assert response.status == 200, await response.text()
    result = await response.json()
    assert result["type"] == "form"
    fields: list[dict[str, Any]] = result["data_schema"]
    return fields


async def test_setup_form(
    hass: HomeAssistant, hass_client: ClientSessionGenerator
) -> None:
    fields = await _form(
        hass, hass_client, "/api/config/config_entries/flow", {"handler": DOMAIN}
    )

    port = next(field for field in fields if field["name"] == "port")
    assert port["type"] == "integer"
    assert port["selector"]["number"]["mode"] == "box"


async def test_reconfigure_form(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    await _form(
        hass,
        hass_client,
        "/api/config/config_entries/flow",
        {"handler": DOMAIN, "entry_id": init_integration.entry_id},
    )


async def test_options_form(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    await _form(
        hass,
        hass_client,
        "/api/config/config_entries/options/flow",
        {"handler": init_integration.entry_id},
    )
