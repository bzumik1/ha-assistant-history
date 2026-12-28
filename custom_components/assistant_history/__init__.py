"""The Assistant History integration."""

from dataclasses import dataclass

from homeassistant.components.recorder.statistics import async_list_statistic_ids
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.recorder import async_migration_in_progress

from .const import (
    CONF_CAUSES,
    CONF_STATISTICS,
    DEFAULT_CAUSES,
    DOMAIN,
    ISSUE_MISSING_STATISTICS,
)
from .entities import STATISTIC_DOMAIN, Kind, Target


@dataclass(frozen=True, slots=True)
class HistoryData:
    """The runtime data of the Assistant History integration."""

    causes: bool
    statistics: tuple[Target, ...]


type AssistantHistoryConfigEntry = ConfigEntry[HistoryData]


async def async_setup_entry(
    hass: HomeAssistant, entry: AssistantHistoryConfigEntry
) -> None:
    """Set up Assistant History from a config entry."""
    if async_migration_in_progress(hass):
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="migration_in_progress"
        )
    wanted: list[str] = entry.options.get(CONF_STATISTICS, [])
    statistics = await _async_get_statistics(hass, wanted) if wanted else ()
    _async_report_missing(hass, wanted, statistics)
    entry.runtime_data = HistoryData(
        causes=entry.options.get(CONF_CAUSES, DEFAULT_CAUSES), statistics=statistics
    )


async def async_unload_entry(
    hass: HomeAssistant, entry: AssistantHistoryConfigEntry
) -> None:
    """Unload a config entry."""
    ir.async_delete_issue(hass, DOMAIN, ISSUE_MISSING_STATISTICS)


async def _async_get_statistics(
    hass: HomeAssistant, statistic_ids: list[str]
) -> tuple[Target, ...]:
    """Return the statistics that the user chose for the assistant."""
    found = await async_list_statistic_ids(hass, set(statistic_ids))
    return tuple(
        Target(
            id=statistic["statistic_id"],
            name=(name := statistic["name"] or statistic["statistic_id"]),
            names=(name, statistic["statistic_id"]),
            kind=Kind.NUMBER,
            domain=STATISTIC_DOMAIN,
            unit=statistic["display_unit_of_measurement"],
        )
        for statistic in found
    )


@callback
def _async_report_missing(
    hass: HomeAssistant, wanted: list[str], statistics: tuple[Target, ...]
) -> None:
    """Tell the user about the chosen statistics that no longer exist."""
    missing = sorted(set(wanted) - {statistic.id for statistic in statistics})
    if not missing:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_MISSING_STATISTICS)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_MISSING_STATISTICS,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_MISSING_STATISTICS,
        translation_placeholders={"statistics": ", ".join(missing)},
    )
