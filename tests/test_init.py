"""Test the setup, the unloading and the diagnostics."""

from unittest.mock import patch

from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.assistant_history.const import (
    CONF_STATISTICS,
    DOMAIN,
    GET_HISTORY,
    ISSUE_MISSING_STATISTICS,
)
from custom_components.assistant_history.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.assistant_history.llm import async_get_tools
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.llm import LLM_API_HOME_ASSISTANT

from . import add_statistics, create_context, get_api, local, setup_integration


async def test_load_and_unload(
    hass: HomeAssistant, history: None, mock_config_entry: MockConfigEntry
) -> None:
    """Test that the tool is there only while the integration is loaded."""
    api = await get_api(hass)
    assert GET_HISTORY in [tool.name for tool in api.tools]
    assert "Today is Monday 2026-12-28" in api.api_prompt
    assert async_get_tools(hass, create_context(), LLM_API_HOME_ASSISTANT) is None

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
    api = await get_api(hass)
    assert GET_HISTORY not in [tool.name for tool in api.tools]


async def test_retry_during_migration(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that the setup waits for the upgrade of the database."""
    mock_config_entry.add_to_hass(hass)
    with patch(
        "custom_components.assistant_history.async_migration_in_progress",
        return_value=True,
    ):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_missing_statistics(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry
) -> None:
    """Test that the user learns about statistics that no longer exist."""
    entry = MockConfigEntry(
        domain=DOMAIN, options={CONF_STATISTICS: ["supplier:gas", "supplier:power"]}
    )
    add_statistics(
        hass,
        "supplier:power",
        [{"start": local("20 10:00"), "state": 1, "sum": 1}],
        unit="kWh",
        unit_class="energy",
        is_meter=True,
    )
    await async_wait_recording_done(hass)
    await setup_integration(hass, entry)
    assert [one.name for one in entry.runtime_data.statistics] == ["Supplier"]
    issue = issue_registry.async_get_issue(DOMAIN, ISSUE_MISSING_STATISTICS)
    assert issue is not None
    assert issue.translation_placeholders == {"statistics": "supplier:gas"}

    hass.config_entries.async_update_entry(
        entry, options={CONF_STATISTICS: ["supplier:power"]}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    assert not issue_registry.issues


async def test_diagnostics(
    hass: HomeAssistant, history: None, mock_config_entry: MockConfigEntry
) -> None:
    """Test that the diagnostics do not contain anything personal."""
    hass.states.async_set("light.secret_room", "on")
    diagnostics = await async_get_config_entry_diagnostics(hass, mock_config_entry)
    recorder = diagnostics.pop("recorder")
    assert diagnostics == {
        "options": {"causes": True, "statistics": 0},
        "exposed_entities": 1,
    }
    assert set(recorder) == {"database", "keep_days", "auto_purge", "recorded_since"}
    assert recorder["keep_days"] == 10
