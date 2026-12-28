"""Test the config and options flow."""

from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.assistant_history.const import (
    CONF_CAUSES,
    CONF_STATISTICS,
    DOMAIN,
)
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType


@pytest.mark.parametrize(
    ("language", "title"),
    [
        ("cs", "Historie pro asistenta"),
        ("de", "Assistant history"),
        ("en", "Assistant history"),
    ],
)
async def test_user_flow(hass: HomeAssistant, language: str, title: str) -> None:
    """Test setting up the integration."""
    hass.config.language = language
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == title
    assert result["data"] == {}


async def test_migration_in_progress(hass: HomeAssistant) -> None:
    """Test that the setup can be finished after the database is ready."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with patch(
        "custom_components.assistant_history.config_flow.async_migration_in_progress",
        return_value=True,
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "migration_in_progress"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("history")
async def test_already_set_up(hass: HomeAssistant) -> None:
    """Test that the integration can be set up only once."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


@pytest.mark.usefixtures("history")
async def test_options(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> None:
    """Test that the options are used at once."""
    assert mock_config_entry.runtime_data.causes is True
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    options = {CONF_CAUSES: False, CONF_STATISTICS: []}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], options
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == options
    await hass.async_block_till_done()
    assert mock_config_entry.runtime_data.causes is False
