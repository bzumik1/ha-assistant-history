"""Description of histories for the language model."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.translation import (
    async_translate_state,
    async_translate_state_attr,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from .causes import Causes, to_key
from .const import (
    MAX_CHANGES,
    MAX_CHANGES_OF_MORE,
    MAX_DETAILED_ENTITIES,
    MAX_HOME_CHANGES,
    MAX_LISTED_ENTITIES,
    MAX_LISTED_STATES,
)
from .database import PERCENT_ATTRIBUTES
from .entities import Kind, Target
from .history import OUTSIDE, History, Query, describe_limits, fit_group
from .period import Span, describe_bucket, describe_duration, describe_time
from .series import NumberSummary, Stretch, ValueSummary, summarize_values, to_number

TEMPERATURE_ATTRIBUTES = {
    "current_temperature",
    "target_temp_high",
    "target_temp_low",
    "temperature",
}
TOTAL_PERCENT_ATTRIBUTES = {
    *PERCENT_ATTRIBUTES,
    "current_humidity",
    "current_position",
    "current_tilt_position",
    "humidity",
    "percentage",
}

NOT_RECORDED = "Home Assistant does not record the history of this entity."
TOO_OLD = "Home Assistant no longer has records of that time."
NO_DATA = "There are no records of that time."
NO_ATTRIBUTE = "This entity has no records of the attribute."
ONLY_PICTURES = (
    "Only the times when its picture changed. It does not say what the device did."
)


class Report:
    """A description of histories in as few words as possible."""

    def __init__(
        self,
        hass: HomeAssistant,
        query: Query,
        now: datetime,
        english: Mapping[str, str],
    ) -> None:
        """Initialize the report with the English translations of the states."""
        self._hass = hass
        self._query = query
        self._now = now
        self._english = english
        self.causes: Causes = {}

    @callback
    def async_list_changes(
        self, histories: Sequence[History]
    ) -> list[tuple[str, float]]:
        """Return the entities and the times of the changes that will be described."""
        changes = [
            (history.target.id, one.start)
            for history in histories
            if history.target.kind is Kind.STATE
            for one in self._shown_stretches(history)[-MAX_CHANGES:]
            if not one.began_before
        ]
        changes.sort(key=lambda change: change[1])
        if len(histories) > MAX_DETAILED_ENTITIES:
            return changes[-MAX_HOME_CHANGES:]
        return changes

    @callback
    def async_describe_moment(self, histories: Sequence[History]) -> JsonObjectType:
        """Describe what the entities were like at a moment."""
        entities: list[Any] = []
        for history in histories:
            entity = self._introduce(history.target)
            if history.moment is None:
                entity["note"] = NO_DATA if history.is_recorded else NOT_RECORDED
            elif (number := to_number(history.moment)) is not None:
                entity["value"] = self._format_number(number, history.target)
            else:
                entity["state"] = self._label(history.target, history.moment)
            if history.source:
                entity["note"] = "Average of that hour."
            entities.append(entity)
        moment = histories[0].span.start
        return {
            "at": describe_time(moment, self._now),
            "entities": entities[:MAX_LISTED_ENTITIES],
        }

    @callback
    def async_describe_details(self, histories: Sequence[History]) -> JsonObjectType:
        """Describe a few entities with their changes."""
        limit = MAX_CHANGES if len(histories) == 1 else MAX_CHANGES_OF_MORE
        return {"entities": [self._describe_one(one, limit) for one in histories]}

    @callback
    def async_describe_overview(self, histories: Sequence[History]) -> JsonObjectType:
        """Describe many entities briefly and their changes together."""
        entities: list[tuple[float, dict[str, Any]]] = []
        unchanged: defaultdict[str, list[str]] = defaultdict(list)
        unknown: list[str] = []
        changes: list[tuple[History, Stretch]] = []
        for history in histories:
            shown = self._shown_stretches(history)
            new = [one for one in shown if not one.began_before]
            if not _has_data(history):
                unknown.append(history.target.name)
            elif history.is_number or history.occurrences or new:
                weight = self._weigh(history, shown)
                entities.append((weight, self._describe_one(history, 0)))
                changes += [(history, one) for one in new if not history.is_number]
            else:
                label = self._describe_unchanged(history, shown)
                unchanged[label].append(history.target.name)
        entities.sort(key=lambda one: one[0], reverse=True)
        changes.sort(key=lambda change: change[1].start)
        result: dict[str, Any] = {
            "entities": [entity for _, entity in entities[:MAX_LISTED_ENTITIES]],
            "entities_left_out": max(0, len(entities) - MAX_LISTED_ENTITIES),
            "changes": [
                {"name": history.target.name, **self._describe_change(history, one)}
                for history, one in changes[-MAX_HOME_CHANGES:]
            ],
            "earlier_changes_left_out": max(0, len(changes) - MAX_HOME_CHANGES),
            "unchanged": dict(unchanged),
            "nothing_happened_or_no_records": unknown,
        }
        return {key: value for key, value in result.items() if value}

    def _weigh(self, history: History, shown: Sequence[Stretch]) -> float:
        """Return how important an entity is among the others."""
        if history.occurrences:
            return history.occurrences[-1].at
        if history.is_number or not shown:
            return 0
        if self._is_filtered:
            return sum(one.duration for one in shown)
        return shown[-1].start

    @property
    def _is_filtered(self) -> bool:
        """Return whether the user asks only about some states."""
        return bool(self._query.states) or self._query.has_limits

    @callback
    def _introduce(self, target: Target) -> dict[str, Any]:
        """Say which entity it is."""
        entity: dict[str, Any] = {"name": target.name}
        if target.area and (
            area := ar.async_get(self._hass).async_get_area(target.area)
        ):
            entity["area"] = area.name
        entity["type"] = target.device_class or target.domain
        return entity

    @callback
    def _describe_one(self, history: History, max_changes: int) -> dict[str, Any]:
        """Describe one entity."""
        entity = self._introduce(history.target)
        if history.target.kind is Kind.OCCURRENCE and self._query.attribute is None:
            self._add_occurrences(entity, history, max_changes)
        elif history.is_number:
            self._add_numbers(entity, history)
        else:
            self._add_states(entity, history, max_changes)
        if history.parts:
            entity["parts"] = self._describe_parts(history)
        if history.source:
            entity["source"] = history.source
        return entity

    def _add_occurrences(
        self, entity: dict[str, Any], history: History, max_changes: int
    ) -> None:
        """Describe how often and when something happened."""
        entity["times"] = len(history.occurrences)
        entity["last_times"] = [
            {
                "at": self._time(occurrence.at),
                **({"what": occurrence.kind} if occurrence.kind else {}),
            }
            for occurrence in reversed(history.occurrences[-max(max_changes, 1) :])
        ]
        if not history.occurrences:
            entity["note"] = self._explain_nothing(history)
        elif history.target.is_picture:
            entity["note"] = ONLY_PICTURES

    def _add_numbers(self, entity: dict[str, Any], history: History) -> None:
        """Describe the numbers of a span."""
        numbers = history.numbers or NumberSummary()
        described = self._describe_numbers(numbers, history, with_ends=True)
        if described:
            entity.update(described)
        else:
            entity["note"] = self._explain_nothing(history)

    @callback
    def _add_states(
        self, entity: dict[str, Any], history: History, max_changes: int
    ) -> None:
        """Describe how often and for how long an entity was in its states."""
        if not any(one.value is not None for one in history.stretches):
            entity["note"] = self._explain_nothing(history)
            return
        shown = self._shown_stretches(history)
        summaries = summarize_values(shown)
        entity["states"] = {
            self._label(history.target, summary.value): self._describe_state(
                history, summary
            )
            for summary in summaries[:MAX_LISTED_STATES]
        }
        if len(summaries) > MAX_LISTED_STATES:
            entity["states_left_out"] = len(summaries) - MAX_LISTED_STATES
        if self._is_filtered and not shown:
            entity["note"] = "Never in this time."
            if self._query.states:
                entity["its_states"] = [
                    self._label(history.target, summary.value)
                    for summary in summarize_values(history.stretches)
                ][:MAX_LISTED_STATES]
        changes = [one for one in shown if not one.began_before]
        if max_changes and changes:
            entity["changes"] = [
                self._describe_change(history, one) for one in changes[-max_changes:]
            ]
            if len(changes) > max_changes:
                entity["earlier_changes_left_out"] = len(changes) - max_changes

    def _describe_state(
        self, history: History, summary: ValueSummary
    ) -> dict[str, Any]:
        """Describe how often and for how long an entity was in a state."""
        described: dict[str, Any] = {
            "began_times": summary.started,
            "total": describe_duration(summary.total),
        }
        if (last := summary.last) is not None:
            described["last_from"] = self._describe_beginning(last)
            described["last_to"] = self._describe_end(history, last)
        return described

    def _describe_beginning(self, stretch: Stretch) -> str:
        """Say when a stretch began."""
        whole = stretch.whole
        at = self._time(whole.start)
        return f"already before {at}" if whole.began_before else at

    def _describe_end(self, history: History, stretch: Stretch) -> str:
        """Say when a stretch ended."""
        at = self._time(stretch.whole.end)
        if not self._is_open(history, stretch):
            return at
        return "still now" if self._reaches_now(history) else f"still at {at}"

    @staticmethod
    def _is_open(history: History, stretch: Stretch) -> bool:
        """Return whether it is not known when a stretch ended."""
        end = history.known_until or history.span.end
        return stretch is history.stretches[-1] and stretch.whole.end >= end.timestamp()

    def _reaches_now(self, history: History) -> bool:
        """Return whether the last state is known until now."""
        return (history.known_until or history.span.end) >= self._now

    @callback
    def _describe_change(self, history: History, stretch: Stretch) -> dict[str, Any]:
        """Describe one change."""
        change = {
            "at": self._time(stretch.start),
            "to": self._label(history.target, stretch.value or ""),
            "lasted": describe_duration(stretch.whole.duration),
        }
        if self._is_open(history, stretch):
            is_now = self._reaches_now(history)
            change["lasted"] += " so far" if is_now else " or more"
        if cause := self.causes.get(to_key(history.target.id, stretch.start)):
            change["caused_by"] = cause
        return change

    @callback
    def _describe_unchanged(self, history: History, shown: Sequence[Stretch]) -> str:
        """Return in which state an entity was the whole time."""
        if self._is_filtered and not shown:
            return "never"
        return f"all the time {self._label(history.target, shown[-1].value or '')}"

    @callback
    def _describe_parts(self, history: History) -> list[dict[str, Any]]:
        """Describe the hours, days, weeks, months or years of a span."""
        group, _ = fit_group(
            Span(history.parts[0][0].start, history.parts[-1][0].end),
            self._query.group or "day",
        )
        parts = []
        for span, content in history.parts:
            part: dict[str, Any] = {"when": describe_bucket(span, group, self._now)}
            if isinstance(content, NumberSummary):
                part.update(self._describe_numbers(content, history, with_ends=False))
            else:
                part.update(
                    {
                        self._label(history.target, summary.value): (
                            f"{describe_duration(summary.total)}, "
                            f"began {summary.started} times"
                        )
                        for summary in summarize_values(self._filter(history, content))
                    }
                )
            if len(part) > 1:
                parts.append(part)
        return parts

    def _describe_numbers(
        self, numbers: NumberSummary, history: History, *, with_ends: bool
    ) -> dict[str, Any]:
        """Describe the numbers of a span or of its part."""
        target = history.target
        described: dict[str, Any] = {}
        if history.info is not None and history.info.is_meter:
            if numbers.change is not None:
                described["used_in_total"] = self._format_number(numbers.change, target)
            if not history.info.is_measured:
                return described
        lowest, highest = numbers.lowest, numbers.highest
        if not with_ends and lowest and highest and lowest.value == highest.value:
            described["value"] = self._format_number(lowest.value, target)
            return described
        for key, extreme in (("lowest", lowest), ("highest", highest)):
            if extreme is not None:
                value = self._format_number(extreme.value, target)
                described[key] = (
                    {"value": value, "at": self._time(extreme.at)}
                    if with_ends
                    else value
                )
        if numbers.average is not None:
            described["average"] = self._format_number(numbers.average, target)
        if with_ends and numbers.first is not None and numbers.last is not None:
            described["at_the_beginning"] = self._format_number(numbers.first, target)
            described["at_the_end"] = self._format_number(numbers.last, target)
        return described

    def _explain_nothing(self, history: History) -> str:
        """Say why nothing is known."""
        if not history.is_recorded:
            return NOT_RECORDED
        if self._query.attribute is not None:
            return NO_ATTRIBUTE
        if history.span.start >= history.span.end:
            return TOO_OLD
        return NO_DATA if history.target.kind is not Kind.OCCURRENCE else "Never."

    @callback
    def _shown_stretches(self, history: History) -> list[Stretch]:
        """Return the stretches that the user asks about."""
        return self._filter(history, history.stretches)

    @callback
    def _filter(self, history: History, stretches: Iterable[Stretch]) -> list[Stretch]:
        """Return the stretches with the wanted states."""
        known = [one for one in stretches if one.value is not None]
        if self._query.has_limits:
            return [one for one in known if one.value != OUTSIDE]
        if not self._query.states:
            return known
        return [
            one
            for one in known
            if self._query.states & self._names(history.target, one.value or "")
        ]

    @callback
    def _names(self, target: Target, value: str) -> set[str]:
        """Return how a state can be called: its value and its names in the frontend."""
        prefix = f"component.{target.domain}.entity_component"
        english = (
            self._english.get(f"{prefix}.{kind}.state.{value}")
            for kind in (target.device_class, "_")
        )
        names = (value, self._translate(target, value), *english)
        return {name.casefold() for name in names if name}

    @callback
    def _label(self, target: Target, value: str) -> str:
        """Return a state with its name in the language of the home."""
        if self._query.has_limits and value in (describe_limits(self._query), OUTSIDE):
            return value
        if (number := to_number(value)) is not None:
            return self._format_number(number, target)
        if (moment := dt_util.parse_datetime(value)) is not None:
            return describe_time(moment, self._now)
        translated = self._translate(target, value)
        if translated.casefold() == value.casefold():
            return value
        return f"{value} ({translated})"

    @callback
    def _translate(self, target: Target, value: str) -> str:
        """Return the name of a state in the language of the home."""
        if self._query.attribute is not None:
            return async_translate_state_attr(
                self._hass,
                value,
                target.domain,
                target.platform,
                target.translation_key,
                target.device_class,
                self._query.attribute,
            )
        return async_translate_state(
            self._hass,
            value,
            target.domain,
            target.platform,
            target.translation_key,
            target.device_class,
        )

    def _format_number(self, number: float, target: Target) -> str:
        """Return a number with its unit."""
        unit = target.unit
        if (attribute := self._query.attribute) in TEMPERATURE_ATTRIBUTES:
            unit = self._hass.config.units.temperature_unit
        elif attribute is not None:
            unit = "%" if attribute in TOTAL_PERCENT_ATTRIBUTES else None
        text = f"{number:.4g}" if abs(number) < 1 else f"{round(number, 2):g}"
        if abs(number) >= 100_000:
            text = f"{number:.0f}"
        return f"{text} {unit}" if unit else text

    def _time(self, timestamp: float) -> str:
        """Return a time as a text."""
        return describe_time(dt_util.utc_from_timestamp(timestamp), self._now)


def _has_data(history: History) -> bool:
    """Return whether anything is known about an entity."""
    if history.is_number:
        return history.numbers not in (None, NumberSummary())
    return bool(history.occurrences) or any(
        one.value is not None for one in history.stretches
    )


def describe_span(span: Span, now: datetime) -> JsonObjectType:
    """Describe the time that the answer is about."""
    return {
        "today": f"{dt_util.as_local(now):%A %Y-%m-%d}",
        "from": describe_time(span.start, now),
        "to": "now" if span.end >= now else describe_time(span.end, now),
    }
