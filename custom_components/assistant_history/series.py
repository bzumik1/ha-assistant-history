"""Calculations with the values that something had over time."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

SHORT_GAP = 5 * 60


@dataclass(frozen=True, slots=True)
class Sample:
    """A value that begins at a time, or nothing when it is not known."""

    start: float
    value: str | None


@dataclass(frozen=True, slots=True)
class Stretch:
    """A time during which a value did not change.

    The time during which the value was not known in between is a gap. A stretch that
    was cut keeps the original one.
    """

    value: str | None
    start: float
    end: float
    gap: float = 0
    began_before: bool = False
    original: Stretch | None = field(default=None, compare=False)

    @property
    def whole(self) -> Stretch:
        """Return the stretch as it was before it was cut."""
        return self.original or self

    @property
    def duration(self) -> float:
        """Return for how long the value is known to have lasted."""
        return self.end - self.start - self.gap


@dataclass(slots=True)
class ValueSummary:
    """How often and for how long something had one value."""

    value: str
    started: int = 0
    total: float = 0
    last: Stretch | None = None


@dataclass(frozen=True, slots=True)
class Extreme:
    """The lowest or the highest number and when it was reached."""

    value: float
    at: float


@dataclass(frozen=True, slots=True)
class NumberSummary:
    """The numbers of a span of time."""

    lowest: Extreme | None = None
    highest: Extreme | None = None
    average: float | None = None
    first: float | None = None
    last: float | None = None
    change: float | None = None


def to_stretches(samples: Sequence[Sample], start: float, end: float) -> list[Stretch]:
    """Join the samples to stretches, also over gaps in which nothing was known.

    A stretch before which nothing is known did not have to begin with its sample.
    """
    stretches: list[Stretch] = []
    for index, sample in enumerate(samples):
        until = samples[index + 1].start if index + 1 < len(samples) else end
        if until <= sample.start:
            continue
        new = Stretch(
            sample.value,
            sample.start,
            until,
            began_before=sample.start <= start
            or (bool(stretches) and all(one.value is None for one in stretches)),
        )
        if stretches and stretches[-1].value == new.value:
            stretches[-1] = _join(stretches[-1], new, 0)
        elif (
            len(stretches) > 1
            and stretches[-1].value is None
            and stretches[-2].value == new.value
        ):
            unknown = stretches.pop()
            gap = unknown.end - unknown.start
            stretches[-1] = _join(stretches[-1], new, gap if gap > SHORT_GAP else 0)
        else:
            stretches.append(new)
    return stretches


def clip(stretches: Iterable[Stretch], start: float, end: float) -> list[Stretch]:
    """Return the parts of the stretches in a span of time."""
    clipped = []
    for stretch in stretches:
        if stretch.end <= start or stretch.start >= end:
            continue
        begin, until = max(stretch.start, start), min(stretch.end, end)
        share = (until - begin) / (stretch.end - stretch.start)
        clipped.append(
            Stretch(
                stretch.value,
                begin,
                until,
                stretch.gap * share,
                stretch.began_before or stretch.start < start,
                stretch.whole,
            )
        )
    return clipped


def summarize_values(stretches: Iterable[Stretch]) -> list[ValueSummary]:
    """Return how often and for how long every value lasted, the latest one first."""
    summaries: dict[str, ValueSummary] = {}
    for stretch in stretches:
        if stretch.value is None:
            continue
        summary = summaries.pop(stretch.value, None) or ValueSummary(stretch.value)
        summary.started += not stretch.began_before
        summary.total += stretch.duration
        summary.last = stretch
        summaries[stretch.value] = summary
    return list(reversed(summaries.values()))


def summarize_numbers(stretches: Iterable[Stretch]) -> NumberSummary:
    """Return the extremes and the average of numbers over time."""
    lowest: Extreme | None = None
    highest: Extreme | None = None
    first: float | None = None
    last: float | None = None
    weighted = 0.0
    known = 0.0
    for stretch in stretches:
        if (number := to_number(stretch.value)) is None:
            continue
        if lowest is None or number < lowest.value:
            lowest = Extreme(number, stretch.start)
        if highest is None or number > highest.value:
            highest = Extreme(number, stretch.start)
        if first is None:
            first = number
        last = number
        weighted += number * stretch.duration
        known += stretch.duration
    if first is None or last is None:
        return NumberSummary()
    return NumberSummary(
        lowest, highest, weighted / known, first, last, change=last - first
    )


def to_number(value: str | None) -> float | None:
    """Return a value as a finite number."""
    try:
        number = float(value or "")
    except ValueError:
        return None
    return number if abs(number) < float("inf") else None


def _join(earlier: Stretch, later: Stretch, gap: float) -> Stretch:
    """Join two stretches with the same value."""
    return Stretch(
        earlier.value,
        earlier.start,
        later.end,
        earlier.gap + later.gap + gap,
        earlier.began_before,
    )
