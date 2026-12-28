"""Diagnostics support for the Assistant History integration."""

from typing import Any

from homeassistant.components.conversation import DOMAIN as CONVERSATION_DOMAIN
from homeassistant.components.recorder import get_instance
from homeassistant.core import HomeAssistant

from . import AssistantHistoryConfigEntry
from .database import recorded_since
from .entities import async_get_targets


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AssistantHistoryConfigEntry
) -> dict[str, Any]:
    """Return diagnostics without the names and the history of the entities."""
    data = entry.runtime_data
    instance = get_instance(hass)
    targets = async_get_targets(hass, CONVERSATION_DOMAIN, ())
    return {
        "options": {
            "causes": data.causes,
            "statistics": len(data.statistics),
        },
        "recorder": {
            "database": instance.dialect_name,
            "keep_days": instance.keep_days,
            "auto_purge": instance.auto_purge,
            "recorded_since": recorded_since(hass).isoformat(),
        },
        "exposed_entities": len(targets),
    }
