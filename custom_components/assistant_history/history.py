"""Putting the history of entities together. Everything here runs in the executor."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import StatisticsRow
from homeassistant.core import HomeAssistant

from .const import (
    MAX_ATTRIBUTE_SPAN,
    MAX_BUCKETS,
    MAX_DETAILED_ENTITIES,
    MAX_ROWS,
    MAX_ROWS_PER_ENTITY,
    MAX_STATISTICS_SEARCH,
    REACH,
)
from .database import (
    ONE_MOMENT,
    STARTUP,
    Occurrence,
    RowPeriod,
    StatisticInfo,
    attribute_value,
    known,
    read_attribute,
    read_hourly_rows,
    read_occurrences,
    read_startups,
    read_states,
    read_statistic_infos,
    read_statistic_moment,
    read_statistic_parts,
    read_statistic_rows,
    read_statistic_summary,
    recorded_since,
)
from .entities import Kind, Target
from .period import GROUPS, Group, Request, Span, split
from .series import (
    NumberSummary,
    Sample,
    Stretch,
    clip,
    summarize_numbers,
    to_number,
    to_stretches,
)

SOURCE_HOURLY = "hourly statistics"
SOURCE_SHORT = "5-minute statistics"


@dataclass(frozen=True, slots=True)
class Query:
    """What the user wants to know about the entities."""

    states: frozenset[str] = frozenset()
    above: float | None = None
    below: float | None = None
    attribute: str | None = None
    group: Group | None = None
    keep_unknown: bool = False

    @property
    def has_limits(self) -> bool:
        """Return whether the user asks when a number was above or below another."""
        return self.above is not None or self.below is not None

    def is_inside(self, lowest: float, highest: float) -> bool:
        """Return whether a number that moved between two others got in the limits."""
        return (self.above is None or highest > self.above) and (
            self.below is None or lowest < self.below
        )


@dataclass(slots=True)
class History:
    """The history of one entity in a span of time."""

    target: Target
    span: Span
    is_number: bool = False
    is_recorded: bool = True
    stretches: list[Stretch] = field(default_factory=list)
    occurrences: list[Occurrence] = field(default_factory=list)
    numbers: NumberSummary | None = None
    info: StatisticInfo | None = None
    parts: list[tuple[Span, NumberSummary | list[Stretch]]] = field(
        default_factory=list
    )
    moment: str | None = None
    known_until: datetime | None = None
    source: str | None = None


def read_histories(
    hass: HomeAssistant,
    targets: Sequence[Target],
    request: Request,
    query: Query,
    now: datetime,
) -> list[History]:
    """Return the histories of the targets."""
    return HistoryReader(hass, targets, request, query, now).read()


def fit_group(span: Span, group: Group) -> tuple[Group, list[Span]]:
    """Return the parts of a span, longer ones when there would be too many."""
    for longer in GROUPS[GROUPS.index(group) :]:
        parts = split(span, longer)
        if len(parts) <= MAX_BUCKETS:
            break
    return longer, parts


class HistoryReader:
    """A reader of the history of several entities at once."""

    def __init__(
        self,
        hass: HomeAssistant,
        targets: Sequence[Target],
        request: Request,
        query: Query,
        now: datetime,
    ) -> None:
        """Initialize the reader."""
        self._hass = hass
        self._targets = targets
        self._request = request
        self._query = query
        self._now = now
        self._since = recorded_since(hass)
        self._limit = min(MAX_ROWS_PER_ENTITY, MAX_ROWS // max(1, len(targets)))
        self._infos: dict[str, StatisticInfo] = {}
        self._startups: list[float] = []
        self._reach = REACH if len(targets) <= MAX_DETAILED_ENTITIES else timedelta()

    def read(self) -> list[History]:
        """Return the history of every target."""
        self._infos = read_statistic_infos(
            self._hass,
            (target.id for target in self._targets if target.kind is Kind.NUMBER),
        )
        self._startups = read_startups(self._hass, self._since)
        read_one = self._read_moment if self._request.moment else self._read_span
        return [read_one(target) for target in self._targets]

    def _read_span(self, target: Target) -> History:
        """Return the history of a target in a span."""
        history = History(
            target,
            Span(self._request.start or min(self._since, self._now), self._request.end),
            is_recorded=self._is_recorded(target),
            info=self._infos.get(target.id),
        )
        if self._query.attribute is not None:
            self._read_attribute(history, self._query.attribute)
        elif target.kind is Kind.OCCURRENCE:
            self._limit_to_records(history)
            history.occurrences = read_occurrences(
                self._hass, target.id, history.span, target.live
            )
        elif target.kind is Kind.NUMBER:
            history.is_number = True
            self._read_number(history)
        else:
            self._limit_to_records(history)
            self._read_stretches(history)
            self._group_stretches(history)
        return history

    def _read_moment(self, target: Target) -> History:
        """Return what a target was like at a moment."""
        moment = self._request.end
        history = History(
            target,
            Span(moment, moment + ONE_MOMENT),
            is_number=target.kind is Kind.NUMBER,
            is_recorded=self._is_recorded(target),
            info=self._infos.get(target.id),
        )
        samples: list[Sample] = []
        if (attribute := self._query.attribute) is not None:
            samples = read_attribute(self._hass, target.id, attribute, history.span)
        elif target.live is not None and target.live.last_changed <= moment:
            history.moment = known(target.live.state)
        else:
            samples, _ = read_states(
                self._hass, target.id, history.span, 1, keep_unknown=False
            )
        if samples:
            history.moment = samples[0].value
        if history.moment is None and history.info is not None and attribute is None:
            number = read_statistic_moment(self._hass, target.id, moment)
            if number is not None:
                history.moment = str(number)
                history.source = SOURCE_HOURLY
        return history

    def _is_recorded(self, target: Target) -> bool:
        """Return whether the recorder keeps the states of a target."""
        entity_filter = get_instance(self._hass).entity_filter
        return target.live is None or entity_filter is None or entity_filter(target.id)

    def _limit_to_records(self, history: History) -> None:
        """Leave out the time from which there are no records."""
        start = min(max(history.span.start, self._since), history.span.end)
        history.span = Span(start, history.span.end)

    def _read_stretches(self, history: History) -> bool:
        """Read the states and return whether they reach back to the start."""
        whole = history.span
        reach = self._reach if history.target.kind is Kind.STATE else timedelta()
        history.span = Span(
            max(min(self._since, whole.start), whole.start - reach),
            max(whole.end, min(self._now, whole.end + reach)),
        )
        is_complete = self._read_samples(history)
        if not is_complete and history.span.start > whole.start:
            history.span = whole
            is_complete = self._read_samples(history)
        history.known_until = history.span.end
        history.span = Span(max(whole.start, history.span.start), whole.end)
        history.stretches = clip(
            history.stretches,
            history.span.start.timestamp(),
            history.span.end.timestamp(),
        )
        return is_complete

    def _read_samples(self, history: History) -> bool:
        """Read the states and return whether they reach back to the start."""
        samples, is_cut = read_states(
            self._hass,
            history.target.id,
            history.span,
            self._limit,
            keep_unknown=self._query.keep_unknown,
        )
        live = history.target.live
        if live is not None:
            value = live.state if self._query.keep_unknown else known(live.state)
            samples = _add_live(
                samples, Sample(live.last_changed.timestamp(), value), history.span
            )
        if is_cut:
            history.span = replace(
                history.span,
                start=self._to_datetime(samples[0].start),
            )
        self._set_samples(history, self._mark_startup(samples, history.span))
        return not is_cut

    def _mark_startup(self, samples: list[Sample], span: Span) -> list[Sample]:
        """Add that nothing is known before a state that an entity got at a startup."""
        start = span.start.timestamp()
        if (
            samples
            and samples[0].start > start
            and any(
                0 <= samples[0].start - startup <= STARTUP.total_seconds()
                for startup in self._startups
            )
        ):
            return [Sample(start, None), *samples]
        return samples

    def _read_attribute(self, history: History, attribute: str) -> None:
        """Read the values of an attribute."""
        self._limit_to_records(history)
        earliest = history.span.end - MAX_ATTRIBUTE_SPAN
        history.span = replace(history.span, start=max(history.span.start, earliest))
        samples = read_attribute(self._hass, history.target.id, attribute, history.span)
        if (live := history.target.live) is not None:
            samples = _add_live(
                samples,
                Sample(live.last_updated.timestamp(), attribute_value(live, attribute)),
                history.span,
            )
        self._set_samples(history, self._mark_startup(samples, history.span))
        values = [one.value for one in history.stretches if one.value is not None]
        history.is_number = bool(values) and all(
            to_number(value) is not None for value in values
        )
        if history.is_number and self._query.has_limits:
            self._apply_limits(history)
        elif history.is_number:
            history.numbers = summarize_numbers(history.stretches)
        self._group_stretches(history)

    def _read_number(self, history: History) -> None:
        """Read the numbers from the states or from the long-term statistics."""
        if self._query.has_limits:
            self._read_limits(history)
            return
        if history.info is None:
            self._limit_to_records(history)
            self._read_stretches(history)
            history.numbers = summarize_numbers(history.stretches)
            self._group_stretches(history)
            return
        if self._query.group is None and self._can_read_states(history):
            whole = history.span
            if self._read_stretches(history) and history.stretches:
                history.numbers = summarize_numbers(history.stretches)
                return
            history.span = whole
        statistic_id = history.target.id
        history.numbers = read_statistic_summary(self._hass, statistic_id, history.span)
        history.source = SOURCE_HOURLY
        if self._query.group is not None:
            group, parts = fit_group(history.span, self._query.group)
            history.parts = [
                (part, numbers)
                for part, numbers in read_statistic_parts(
                    self._hass, statistic_id, parts, group
                )
            ]

    def _can_read_states(self, history: History) -> bool:
        """Return whether the states can give a better answer than statistics."""
        return (
            history.target.live is not None
            and history.info is not None
            and not history.info.is_meter
            and history.span.start >= self._since
        )

    def _read_limits(self, history: History) -> None:
        """Find out when a number was above or below another."""
        history.is_number = False
        whole = history.span
        self._limit_to_records(history)
        is_complete = False
        if history.target.live is not None and history.span.length > timedelta():
            is_complete = self._read_stretches(history)
            self._apply_limits(history)
        is_found = any(self._label == one.value for one in history.stretches)
        if history.info is not None and history.info.is_measured:
            if self._request.start is None and not is_found:
                earliest = self._now - MAX_STATISTICS_SEARCH
                self._read_limits_of_rows(history, replace(whole, start=earliest))
            elif not is_complete or whole.start < history.span.start:
                self._read_limits_of_rows(history, whole)
        self._group_stretches(history)

    def _read_limits_of_rows(self, history: History, span: Span) -> None:
        """Find out from the statistics when a number was above or below another."""
        if self._request.start is None:
            rows = read_hourly_rows(self._hass, history.target.id, span)
            period: RowPeriod = "hour"
        else:
            rows, period = read_statistic_rows(self._hass, history.target.id, span)
        if not rows:
            return
        history.source = SOURCE_SHORT if period == "5minute" else SOURCE_HOURLY
        history.span = Span(
            max(span.start, self._to_datetime(rows[0]["start"])), span.end
        )
        self._set_samples(history, _to_samples(rows, self._is_row_inside))

    def _is_row_inside(self, row: StatisticsRow) -> str | None:
        """Return whether a number got in the limits during a row."""
        lowest = row.get("min") if row.get("min") is not None else row.get("mean")
        highest = row.get("max") if row.get("max") is not None else row.get("mean")
        if lowest is None or highest is None:
            return None
        return self._label if self._query.is_inside(lowest, highest) else OUTSIDE

    def _apply_limits(self, history: History) -> None:
        """Replace the numbers by whether they are in the limits."""
        history.is_number = False
        samples = []
        for stretch in history.stretches:
            number = to_number(stretch.value)
            value = None
            if number is not None:
                is_inside = self._query.is_inside(number, number)
                value = self._label if is_inside else OUTSIDE
            samples.append(Sample(stretch.start, value))
        self._set_samples(history, samples)

    @property
    def _label(self) -> str:
        """Return the name of being in the limits."""
        return describe_limits(self._query)

    def _set_samples(self, history: History, samples: Sequence[Sample]) -> None:
        """Turn the samples to stretches."""
        history.stretches = to_stretches(
            samples, history.span.start.timestamp(), history.span.end.timestamp()
        )

    def _group_stretches(self, history: History) -> None:
        """Split the stretches at the boundaries of the wanted parts."""
        if self._query.group is None or history.span.length <= timedelta():
            return
        _, parts = fit_group(history.span, self._query.group)
        for part in parts:
            inside = clip(
                history.stretches, part.start.timestamp(), part.end.timestamp()
            )
            if history.is_number:
                history.parts.append((part, summarize_numbers(inside)))
            else:
                history.parts.append((part, inside))

    def _to_datetime(self, timestamp: float) -> datetime:
        """Return a time in UTC."""
        return datetime.fromtimestamp(timestamp, self._now.tzinfo)


OUTSIDE = "otherwise"


def describe_limits(query: Query) -> str:
    """Return the limits of a number as a text."""
    limits = []
    if query.above is not None:
        limits.append(f"above {query.above:g}")
    if query.below is not None:
        limits.append(f"below {query.below:g}")
    return " and ".join(limits)


def _add_live(samples: list[Sample], live: Sample, span: Span) -> list[Sample]:
    """Add the current value, which may not be in the database yet."""
    newest = samples[-1].start if samples else span.start.timestamp()
    if live.start > span.end.timestamp() or (samples and live.start <= newest):
        return samples
    return [*samples, replace(live, start=max(live.start, newest))]


def _to_samples(
    rows: Sequence[StatisticsRow], evaluate: Callable[[StatisticsRow], str | None]
) -> list[Sample]:
    """Return the rows as samples, also with the time in which there are none."""
    samples: list[Sample] = []
    end = rows[0]["start"]
    for row in rows:
        if row["start"] > end:
            samples.append(Sample(end, None))
        samples.append(Sample(row["start"], evaluate(row)))
        end = row["end"]
    samples.append(Sample(end, None))
    return samples
