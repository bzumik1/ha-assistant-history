"""Tests for the Assistant History integration."""

from collections.abc import Iterable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.assistant_history.const import GET_HISTORY
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import Statistics, StatisticsShortTerm
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers.llm import (
    LLM_API_ASSIST,
    APIInstance,
    LLMContext,
    ToolInput,
    async_get_api,
)

TIME_ZONE = ZoneInfo("Europe/Prague")
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=TIME_ZONE)


def local(text: str) -> datetime:
    """Return a local time in December 2026 written as DD HH:MM."""
    day, clock = text.split(" ")
    return datetime.fromisoformat(f"2026-12-{day} {clock}").replace(tzinfo=TIME_ZONE)


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the integration."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def play(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    changes: Iterable[tuple[str, str, str]],
    *,
    attributes: dict[str, Any] | None = None,
    context: Context | None = None,
) -> None:
    """Let the states change at the given times and return to the present."""
    for time, entity_id, state in sorted(changes):
        if hass.states.get(entity_id) is None:
            async_expose_entity(hass, "conversation", entity_id, True)
        freezer.move_to(local(time))
        hass.states.async_set(entity_id, state, attributes, context=context)
        await hass.async_block_till_done()
    freezer.move_to(NOW)
    await async_wait_recording_done(hass)


def create_context(**changes: Any) -> LLMContext:
    """Return the context of a request to a conversation agent."""
    values: dict[str, Any] = {
        "platform": "test",
        "context": Context(),
        "language": "en",
        "assistant": "conversation",
        "device_id": None,
    }
    return LLMContext(**values | changes)


async def get_api(hass: HomeAssistant) -> APIInstance:
    """Return the Assist API for a request."""
    return await async_get_api(hass, LLM_API_ASSIST, create_context())


async def ask(hass: HomeAssistant, **args: Any) -> dict[str, Any]:
    """Call the tool and return its answer."""
    result = await (await get_api(hass)).async_call_tool(ToolInput(GET_HISTORY, args))
    assert result.error == ("error" in result.data)
    return result.data


def only(answer: dict[str, Any]) -> dict[str, Any]:
    """Return the only entity of an answer."""
    (entity,) = answer["entities"]
    assert isinstance(entity, dict)
    return entity


def add_statistics(
    hass: HomeAssistant,
    statistic_id: str,
    rows: list[StatisticData],
    *,
    unit: str = "°C",
    unit_class: str | None = "temperature",
    is_meter: bool = False,
    short: bool = False,
) -> None:
    """Add rows to the long-term statistics."""
    get_instance(hass).async_import_statistics(
        StatisticMetaData(
            has_sum=is_meter,
            mean_type=(
                StatisticMeanType.NONE if is_meter else StatisticMeanType.ARITHMETIC
            ),
            name="Supplier" if ":" in statistic_id else None,
            source=statistic_id.split(":", maxsplit=1)[0]
            if ":" in statistic_id
            else "recorder",
            statistic_id=statistic_id,
            unit_class=unit_class,
            unit_of_measurement=unit,
        ),
        rows,
        StatisticsShortTerm if short else Statistics,
    )
