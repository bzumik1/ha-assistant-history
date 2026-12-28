"""Finding out who or what changed an entity."""

from collections.abc import Collection
from datetime import datetime
from typing import Any

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.components.logbook import DOMAIN as LOGBOOK_DOMAIN
from homeassistant.components.logbook.helpers import async_determine_event_types
from homeassistant.components.logbook.processor import EventProcessor
from homeassistant.components.recorder import get_instance
from homeassistant.core import HomeAssistant

NAMED_DOMAINS = ("automation", "script")

type Causes = dict[tuple[str, int], str]


async def async_find_causes(
    hass: HomeAssistant,
    assistant: str,
    entity_ids: Collection[str],
    start: datetime,
    end: datetime,
) -> Causes:
    """Return who or what caused the changes of entities, by the time of the change."""
    if LOGBOOK_DOMAIN not in hass.data or not entity_ids:
        return {}
    ids = list(entity_ids)
    processor = EventProcessor(
        hass, async_determine_event_types(hass, ids, None), ids, timestamp=True
    )
    entries = await get_instance(hass).async_add_executor_job(
        processor.get_events, start, end
    )
    causes: Causes = {}
    for entry in entries:
        entity_id = entry.get("entity_id")
        if entity_id in ids and (cause := await _describe(hass, assistant, entry)):
            causes[to_key(entity_id, entry["when"])] = cause
    return causes


def to_key(entity_id: str, timestamp: float) -> tuple[str, int]:
    """Return the key of a change, which does not depend on rounding of its time."""
    return entity_id, round(timestamp * 10)


async def _describe(
    hass: HomeAssistant, assistant: str, entry: dict[str, Any]
) -> str | None:
    """Return who or what caused a change."""
    domain = entry.get("context_domain")
    if domain in NAMED_DOMAINS and (name := entry.get("context_name")):
        return f"{domain} {name}"
    if user_id := entry.get("context_user_id"):
        user = await hass.auth.async_get_user(user_id)
        if user is not None and not user.system_generated and user.name:
            return user.name
    source = entry.get("context_entity_id")
    if (
        source
        and source != entry["entity_id"]
        and async_should_expose(hass, assistant, source)
    ):
        return str(entry.get("context_entity_id_name"))
    return None
