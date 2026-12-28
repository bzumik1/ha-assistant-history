"""LLM tool and prompt provided by the Assistant History integration."""

from dataclasses import replace
from datetime import datetime
from typing import Any, override

import probatio

from homeassistant.components.llm import LLMTools
from homeassistant.components.recorder import get_instance
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.intent import is_blank_slot_value
from homeassistant.helpers.llm import (
    LLM_API_ASSIST,
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from . import AssistantHistoryConfigEntry
from .causes import async_find_causes
from .const import (
    DEFAULT_HOME_SPAN,
    DOMAIN,
    GET_HISTORY,
    MAX_DETAILED_ENTITIES,
    MAX_ENTITIES,
)
from .database import UNKNOWN_STATES
from .entities import (
    Filter,
    NotFoundError,
    Target,
    async_find_targets,
    async_get_targets,
)
from .history import History, Query, read_histories
from .period import GROUPS, PERIODS, PeriodError, Request, Span, parse_request
from .report import Report, describe_span

ATTRIBUTES = (
    "brightness",
    "current_humidity",
    "current_position",
    "current_temperature",
    "current_tilt_position",
    "effect",
    "event_type",
    "fan_mode",
    "humidity",
    "hvac_action",
    "media_album_name",
    "media_artist",
    "media_title",
    "percentage",
    "preset_mode",
    "source",
    "swing_mode",
    "target_temp_high",
    "target_temp_low",
    "temperature",
    "volume_level",
)
LIST_ARGUMENTS = ("domain", "device_class", "state")

PROMPT = """\
You can look into the history of this home. Today is {today}.
Call {tool} for every question about the past of a device, a sensor, a person or the \
whole home: when something last happened, how often, for how long, since when, who or \
what did it, what it was like at some time, the lowest, highest or average value, and \
how much was used. It does not know what the user told you or what you did for the \
user. When this home does not have the thing that the user asks about, say so and do not \
answer about another one. Never say that you have no access to the history, and never guess about the past \
from the current state."""

HINT = (
    "Answer in the language of the user, in a sentence or two, only what the user asks "
    "and only from this data. Say the times and the durations as a person would. If the "
    "data starts later than the time that the user asks about, say so."
)
HINT_CAUSES = (
    " A change without caused_by has no known cause: it may have been a switch, a "
    "remote control, a voice command or the device itself."
)
HINT_CHOOSE = (
    "If one of these names is what the user means, call the tool again with it."
)


class GetHistoryTool(Tool):
    """Tool for looking into the history of the home."""

    name = GET_HISTORY
    title = "Get history"
    description = (
        "Looks up what happened in the home in the past. For devices, doors, people "
        "and other things with states it returns for each state how many times it "
        "began, how long it lasted in total, when it last was, and the changes with "
        "their causes. For numbers such as temperatures it returns the lowest and the "
        "highest one with their times and the average, and for meters such as energy "
        "how much was used. Without any time it searches all records, which is right "
        "for questions about the last time. Without name, area, domain and "
        "device_class it returns what happened in the whole home."
    )
    annotations = ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    integration = DOMAIN
    parameters = probatio.Schema(
        {
            probatio.Optional(
                "name",
                description=(
                    "Name of one entity, exactly as you know it. Omit it to look at "
                    "all entities that fit the other filters."
                ),
            ): cv.string,
            probatio.Optional(
                "area", description="Name of an area or a floor."
            ): cv.string,
            probatio.Optional(
                "domain",
                description=(
                    "Only these kinds of entities, such as light, cover, lock, person, "
                    "media_player, climate or binary_sensor."
                ),
            ): [cv.string],
            probatio.Optional(
                "device_class",
                description=(
                    "Only entities with these device classes, such as door, window, "
                    "motion, temperature, humidity or energy."
                ),
            ): [cv.string],
            probatio.Optional(
                "period", description="The time that the user named."
            ): probatio.In(PERIODS),
            probatio.Optional(
                "hours_back",
                description="The last hours until now. 0.5 is half an hour.",
            ): probatio.All(probatio.Coerce(float), probatio.Range(min=0.01)),
            probatio.Optional(
                "start",
                description=(
                    "Beginning in local time, YYYY-MM-DD HH:MM, YYYY-MM-DD, or HH:MM on "
                    "the day given in period."
                ),
            ): cv.string,
            probatio.Optional(
                "end",
                description=(
                    "End in the same format. A day without a time is included whole."
                ),
            ): cv.string,
            probatio.Optional(
                "at",
                description=(
                    "One moment in the same format, to learn what it was like then. "
                    "Do not use it for a longer time."
                ),
            ): cv.string,
            probatio.Optional(
                "state",
                description=(
                    "Only the times in these states of Home Assistant, such as on, "
                    "off, open, closed, home, not_home, playing, heat or unavailable. "
                    "An open door or window and detected motion are on."
                ),
            ): [cv.string],
            probatio.Optional(
                "above", description="Only the times when the number was above this."
            ): probatio.Coerce(float),
            probatio.Optional(
                "below", description="Only the times when the number was below this."
            ): probatio.Coerce(float),
            probatio.Optional(
                "attribute",
                description=(
                    "Look at this attribute instead of the state, for example "
                    "temperature for the set temperature of a thermostat, hvac_action "
                    "for when it really heated, or media_title for what was played."
                ),
            ): probatio.In(ATTRIBUTES),
            probatio.Optional(
                "group_by",
                description=(
                    "Also return every hour, day, week, month or year separately, to "
                    "compare them or to see a trend."
                ),
            ): probatio.In(GROUPS),
        }
    )

    def __init__(self, entry: AssistantHistoryConfigEntry) -> None:
        """Initialize the tool."""
        self._entry = entry

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Return the history that the user asks about."""
        if self._entry.state is not ConfigEntryState.LOADED:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_loaded"
            )
        now = dt_util.utcnow()
        try:
            args = self.parameters(_clean(tool_input.tool_args))
            request = parse_request(args, now)
            wanted = _create_filter(args)
            if wanted.is_general and request.start is None:
                request = replace(request, start=request.end - DEFAULT_HOME_SPAN)
            targets = async_find_targets(
                hass,
                async_get_targets(
                    hass, llm_context.assistant, self._entry.runtime_data.statistics
                ),
                wanted,
            )
        except probatio.Invalid as err:
            return _error(f"Wrong arguments: {err}")
        except PeriodError as err:
            return _error(str(err))
        except NotFoundError as err:
            return _error(str(err), names=err.suggestions, what_to_do=HINT_CHOOSE)

        query = _create_query(args)
        return ToolResult(
            data=await self._async_answer(
                hass, llm_context.assistant, targets, request, query, now
            )
        )

    async def _async_answer(
        self,
        hass: HomeAssistant,
        assistant: str,
        targets: list[Target],
        request: Request,
        query: Query,
        now: datetime,
    ) -> JsonObjectType:
        """Read the history and describe it."""
        searched = targets[:MAX_ENTITIES]
        histories = await get_instance(hass).async_add_executor_job(
            read_histories, hass, searched, request, query, now
        )
        english: dict[str, str] = {}
        if query.states:
            english = await async_get_translations(
                hass, "en", "entity_component", {target.domain for target in searched}
            )
        report = Report(hass, query, now, english)
        if request.moment is not None:
            answer = report.async_describe_moment(histories)
            answer["how_to_answer"] = HINT
            return answer

        hint = HINT
        if self._entry.runtime_data.causes and query.attribute is None:
            changes = report.async_list_changes(histories)
            if changes:
                report.causes = await async_find_causes(
                    hass,
                    assistant,
                    {entity_id for entity_id, _ in changes},
                    dt_util.utc_from_timestamp(min(start for _, start in changes) - 1),
                    request.end,
                )
                hint += HINT_CAUSES
        answer = {
            "time": describe_span(_whole_span(histories), now),
            **(
                report.async_describe_details(histories)
                if len(histories) <= MAX_DETAILED_ENTITIES
                else report.async_describe_overview(histories)
            ),
        }
        if len(targets) > len(searched):
            answer["entities_not_searched"] = len(targets) - len(searched)
        answer["how_to_answer"] = hint
        return answer


@callback
def async_get_tools(
    hass: HomeAssistant, llm_context: LLMContext, api_id: str
) -> LLMTools | None:
    """Return the history tool for the Assist API."""
    entries: list[AssistantHistoryConfigEntry] = (
        hass.config_entries.async_loaded_entries(DOMAIN)
    )
    if api_id != LLM_API_ASSIST or not entries:
        return None
    return LLMTools(
        tools=[GetHistoryTool(entries[0])],
        prompt=PROMPT.format(today=f"{dt_util.now():%A %Y-%m-%d}", tool=GET_HISTORY),
    )


def _clean(args: dict[str, Any]) -> dict[str, Any]:
    """Return the arguments without the blank ones and with lists where they belong."""
    cleaned = {
        key: value for key, value in args.items() if not is_blank_slot_value(value)
    }
    for key in LIST_ARGUMENTS:
        if isinstance(cleaned.get(key), str):
            cleaned[key] = [part.strip() for part in cleaned[key].split(",")]
    return cleaned


def _create_filter(args: dict[str, Any]) -> Filter:
    """Return which entities the arguments ask about."""
    return Filter(
        name=args.get("name"),
        area=args.get("area"),
        domains=tuple(domain.lower() for domain in args.get("domain", ())),
        device_classes=tuple(kind.lower() for kind in args.get("device_class", ())),
    )


def _create_query(args: dict[str, Any]) -> Query:
    """Return what the arguments ask about the entities."""
    states = frozenset(state.casefold() for state in args.get("state", ()))
    return Query(
        states=states,
        above=args.get("above"),
        below=args.get("below"),
        attribute=args.get("attribute"),
        group=args.get("group_by"),
        keep_unknown=not states.isdisjoint(UNKNOWN_STATES),
    )


def _whole_span(histories: list[History]) -> Span:
    """Return the span that the histories really cover."""
    return Span(
        min(history.span.start for history in histories),
        max(history.span.end for history in histories),
    )


def _error(message: str, **details: Any) -> ToolResult:
    """Return an error that the model can correct."""
    return ToolResult(data={"error": message, **details}, error=True)
