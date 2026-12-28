"""Common fixtures for the Assistant History tests."""

from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.assistant_history.const import DOMAIN
from homeassistant.components.homeassistant.const import DATA_EXPOSED_ENTITIES
from homeassistant.components.homeassistant.exposed_entities import ExposedEntities
from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from . import NOW, local, setup_integration


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    recorder_mock: Recorder, enable_custom_integrations: None
) -> None:
    """Enable custom integrations for all tests."""


@pytest.fixture
def recorder_config() -> dict[str, Any]:
    """Return the config of the recorder."""
    return {"commit_interval": 0}


@pytest.fixture(autouse=True)
async def setup_home(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Set up the integrations that questions about the past need."""
    freezer.move_to(local("10 00:00"))
    await hass.config.async_set_time_zone("Europe/Prague")
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    assert await async_setup_component(hass, "logbook", {})
    exposed: ExposedEntities = hass.data[DATA_EXPOSED_ENTITIES]
    exposed.async_set_expose_new_entities("conversation", True)
    await hass.async_block_till_done()
    freezer.move_to(NOW)


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return the default mocked config entry."""
    return MockConfigEntry(domain=DOMAIN, title="History", data={})


@pytest.fixture
async def history(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> None:
    """Set up the integration."""
    await setup_integration(hass, mock_config_entry)
