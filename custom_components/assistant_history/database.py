"""Reading of the database of the recorder. Everything here runs in its executor."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import RecorderRuns
from homeassistant.components.recorder.history import (
    get_significant_states,
    state_changes_during_period,
)
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    StatisticsRow,
    get_metadata,
    statistic_during_period,
    statistics_during_period,
)
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.recorder import session_scope
from homeassistant.util import dt as dt_util

from .period import Span
from .series import Extreme, NumberSummary, Sample

type RowPeriod = Literal["5minute", "hour", "day", "week", "month", "year"]

ONE_MOMENT = timedelta(milliseconds=1)
STARTUP = timedelta(minutes=5)
ONE_HOUR = timedelta(hours=1)
MAX_SPAN_OF_SHORT_ROWS = timedelta(days=2)
MAX_SPAN_OF_HOURLY_ROWS = timedelta(days=100)
UNKNOWN_STATES = (STATE_UNAVAILABLE, STATE_UNKNOWN, "")
FULL_BRIGHTNESS = 255
PERCENT_ATTRIBUTES = {"brightness": FULL_BRIGHTNESS, "volume_level": 1}


@dataclass(frozen=True, slots=True)
class StatisticInfo:
    """What the long-term statistics know about something."""

    is_meter: bool
    is_measured: bool


@dataclass(frozen=True, slots=True)
class Occurrence:
    """A press of a button, a ring of a doorbell or something else that has no state."""

    at: float
    kind: str | None


def recorded_since(hass: HomeAssistant) -> datetime:
    """Return the time since which the states are complete."""
    instance = get_instance(hass)
    now = dt_util.utcnow()
    oldest = instance.states_manager.oldest_ts
    since = now if oldest is None else dt_util.utc_from_timestamp(oldest)
    if instance.auto_purge:
        since = max(since, now - timedelta(days=instance.keep_days))
    return since


def read_startups(hass: HomeAssistant, since: datetime) -> list[float]:
    """Return when the recorder started, after which entities get their first states."""
    with session_scope(hass=hass, read_only=True) as session:
        runs = session.scalars(select(RecorderRuns.start)).all()
    starts = [dt_util.as_utc(run.replace(tzinfo=run.tzinfo or UTC)) for run in runs]
    return [start.timestamp() for start in starts if start >= since - STARTUP]


def read_statistic_infos(
    hass: HomeAssistant, statistic_ids: Iterable[str]
) -> dict[str, StatisticInfo]:
    """Return which things have long-term statistics and what they contain."""
    return {
        statistic_id: StatisticInfo(
            is_meter=metadata["has_sum"],
            is_measured=metadata["mean_type"] is not StatisticMeanType.NONE,
        )
        for statistic_id, (_, metadata) in get_metadata(
            hass, statistic_ids=set(statistic_ids)
        ).items()
    }


def read_states(
    hass: HomeAssistant, entity_id: str, span: Span, limit: int, *, keep_unknown: bool
) -> tuple[list[Sample], bool]:
    """Return the states of an entity and whether there are more of them."""
    states = state_changes_during_period(
        hass,
        span.start - ONE_MOMENT,
        span.end,
        entity_id,
        no_attributes=True,
        descending=True,
        limit=limit,
    ).get(entity_id, [])
    start = span.start.timestamp()
    samples = sorted(
        (
            Sample(
                max(state.last_updated_timestamp, start),
                state.state if keep_unknown else known(state.state),
            )
            for state in states
        ),
        key=lambda sample: sample.start,
    )
    changes = [sample for sample in samples if sample.start > start]
    if len(changes) < limit:
        return samples, False
    return changes, True


def read_attribute(
    hass: HomeAssistant, entity_id: str, attribute: str, span: Span
) -> list[Sample]:
    """Return the values of an attribute."""
    return [
        Sample(
            max(state.last_updated_timestamp, span.start.timestamp()),
            attribute_value(state, attribute),
        )
        for state in _read_whole_states(hass, entity_id, span)
    ]


def read_occurrences(
    hass: HomeAssistant, entity_id: str, span: Span, live: State | None
) -> list[Occurrence]:
    """Return when something happened to an entity whose state is a time."""
    states = _read_whole_states(hass, entity_id, span)
    if live is not None:
        states.append(live)
    found: dict[str, Occurrence] = {}
    for state in states:
        if (moment := dt_util.parse_datetime(state.state)) is None:
            continue
        at = dt_util.as_utc(moment)
        if span.start <= at <= span.end:
            kind = state.attributes.get("event_type")
            found[state.state] = Occurrence(at.timestamp(), kind)
    return sorted(found.values(), key=lambda occurrence: occurrence.at)


def read_statistic_summary(
    hass: HomeAssistant, statistic_id: str, span: Span
) -> NumberSummary:
    """Return the numbers of a whole span from the statistics."""
    totals = statistic_during_period(
        hass, span.start, span.end, statistic_id, None, None
    )
    rows, _ = read_statistic_rows(hass, statistic_id, span)
    lowest = min(_extremes(rows, "min"), key=lambda one: one.value, default=None)
    highest = max(_extremes(rows, "max"), key=lambda one: one.value, default=None)
    means = [mean for row in rows if (mean := row.get("mean")) is not None]
    return NumberSummary(
        lowest=lowest,
        highest=highest,
        average=totals.get("mean"),
        first=means[0] if means else None,
        last=means[-1] if means else None,
        change=totals.get("change"),
    )


def read_statistic_rows(
    hass: HomeAssistant, statistic_id: str, span: Span
) -> tuple[list[StatisticsRow], RowPeriod]:
    """Return the rows with the shortest periods that make sense for a span."""
    if span.length <= MAX_SPAN_OF_SHORT_ROWS and span.start >= recorded_since(hass):
        rows = _read_rows(hass, statistic_id, span, "5minute")
        if rows:
            return rows, "5minute"
    period: RowPeriod = "hour" if span.length <= MAX_SPAN_OF_HOURLY_ROWS else "day"
    return _read_rows(hass, statistic_id, span, period), period


def read_hourly_rows(
    hass: HomeAssistant, statistic_id: str, span: Span
) -> list[StatisticsRow]:
    """Return the hourly rows of a span of any length."""
    return _read_rows(hass, statistic_id, span, "hour")


def read_statistic_parts(
    hass: HomeAssistant, statistic_id: str, parts: list[Span], group: RowPeriod
) -> list[tuple[Span, NumberSummary]]:
    """Return the numbers of every hour, day, week, month or year of a span."""
    rows = {
        row["start"]: row
        for row in _read_rows(
            hass, statistic_id, Span(parts[0].start, parts[-1].end), group
        )
    }
    summaries = []
    for part in parts:
        inside = [
            row
            for start, row in rows.items()
            if start < part.end.timestamp() and row["end"] > part.start.timestamp()
        ]
        if inside:
            summaries.append((part, _summarize_row(inside[0])))
    return summaries


def read_statistic_moment(
    hass: HomeAssistant, statistic_id: str, moment: datetime
) -> float | None:
    """Return the number of the hour of a moment that the states no longer reach."""
    start = moment.replace(minute=0, second=0, microsecond=0)
    rows = statistics_during_period(
        hass,
        start,
        start + ONE_HOUR,
        {statistic_id},
        "hour",
        None,
        {"mean", "state"},
    ).get(statistic_id)
    if not rows:
        return None
    mean = rows[0].get("mean")
    return rows[0].get("state") if mean is None else mean


def known(state: str) -> str | None:
    """Return a state, or nothing when it is not known."""
    return None if state in UNKNOWN_STATES else state


def attribute_value(state: State, attribute: str) -> str | None:
    """Return the value of an attribute as a text."""
    value: Any = state.attributes.get(attribute)
    if value is None or known(state.state) is None:
        return None
    if (whole := PERCENT_ATTRIBUTES.get(attribute)) is not None:
        value = round(value / whole * 100)
    return str(value)


def _read_whole_states(hass: HomeAssistant, entity_id: str, span: Span) -> list[State]:
    """Return all states of an entity with their attributes."""
    found = get_significant_states(
        hass,
        span.start - ONE_MOMENT,
        span.end,
        [entity_id],
        significant_changes_only=False,
    )
    return [state for state in found.get(entity_id, []) if isinstance(state, State)]


def _read_rows(
    hass: HomeAssistant, statistic_id: str, span: Span, period: RowPeriod
) -> list[StatisticsRow]:
    """Return the rows of the statistics that begin in a span."""
    return statistics_during_period(
        hass,
        span.start,
        span.end - ONE_MOMENT,
        {statistic_id},
        period,
        None,
        {"min", "max", "mean", "change"},
    ).get(statistic_id, [])


def _extremes(
    rows: Iterable[StatisticsRow], key: Literal["min", "max"]
) -> Iterable[Extreme]:
    """Return the lowest or the highest numbers of the rows."""
    for row in rows:
        if (value := row.get(key)) is not None:
            yield Extreme(value, row["start"])


def _summarize_row(row: StatisticsRow) -> NumberSummary:
    """Return the numbers of one row."""
    lowest, highest = row.get("min"), row.get("max")
    return NumberSummary(
        lowest=None if lowest is None else Extreme(lowest, row["start"]),
        highest=None if highest is None else Extreme(highest, row["start"]),
        average=row.get("mean"),
        change=row.get("change"),
    )
