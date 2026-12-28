"""Spans of time that the assistant asks about."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from homeassistant.util import dt as dt_util

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
RECENT_DAYS = ("today", "yesterday", "day_before_yesterday")
LAST_NIGHT = "last_night"
PERIODS = (
    *RECENT_DAYS,
    LAST_NIGHT,
    *WEEKDAYS,
    "this_week",
    "last_week",
    "last_weekend",
    "this_month",
    "last_month",
    "this_year",
    "last_year",
)
NIGHT_START = time(22)
NIGHT_END = time(7)
ONE_DAY = timedelta(days=1)

type Group = Literal["hour", "day", "week", "month", "year"]

HOUR: Literal["hour"] = "hour"
DAY: Literal["day"] = "day"
WEEK: Literal["week"] = "week"
MONTH: Literal["month"] = "month"
YEAR: Literal["year"] = "year"
GROUPS: tuple[Group, ...] = (HOUR, DAY, WEEK, MONTH, YEAR)


class PeriodError(Exception):
    """The span of time makes no sense."""


@dataclass(frozen=True, slots=True)
class Span:
    """A span of time in the past."""

    start: datetime
    end: datetime

    @property
    def length(self) -> timedelta:
        """Return how long the span is."""
        return self.end - self.start


@dataclass(frozen=True, slots=True)
class Request:
    """The time that the user asks about."""

    start: datetime | None
    end: datetime
    moment: datetime | None = None


def parse_request(args: Mapping[str, Any], now: datetime) -> Request:
    """Return the time that the arguments of the tool describe."""
    today = dt_util.as_local(now).date()
    days = _period_to_days(args["period"], today) if "period" in args else None

    if "at" in args:
        moment = _parse_moment(args["at"], days[0] if days else None, now)
        if moment > now:
            raise PeriodError("The time in at is in the future.")
        return Request(moment, moment, moment)

    start, end = _span_of_period(args.get("period"), days, today)
    if "hours_back" in args:
        start, end = now - timedelta(hours=args["hours_back"]), None
    if "start" in args:
        start = _parse_boundary(args["start"], days[0] if days else today, last=False)
        if start > now and days is None and _is_time(args["start"]):
            start = _local(today - ONE_DAY, _to_time(args["start"]))
    if "end" in args:
        end = _parse_boundary(args["end"], days[-1] if days else today, last=True)
        if start is not None and end <= start and _is_time(args["end"]):
            end = _local(dt_util.as_local(end).date() + ONE_DAY, _to_time(args["end"]))

    end = min(end or now, now)
    if start is not None and start >= now:
        raise PeriodError("That time is in the future.")
    if start is not None and start >= end:
        raise PeriodError("start must be before end.")
    return Request(start, end)


def split(span: Span, group: Group) -> list[Span]:
    """Split a span at the boundaries of local hours, days, weeks, months or years."""
    parts = []
    start = span.start
    while start < span.end:
        end = min(_next_boundary(start, group), span.end)
        parts.append(Span(start, end))
        start = end
    return parts


def describe_time(moment: datetime, now: datetime) -> str:
    """Return a local time, with the day as a person would say it."""
    local = dt_util.as_local(moment)
    return f"{describe_day(local.date(), now)} {local:%H:%M}"


def describe_day(day: date, now: datetime) -> str:
    """Return a day as a person would say it."""
    days_ago = (dt_util.as_local(now).date() - day).days
    if 0 <= days_ago <= 1:
        return RECENT_DAYS[days_ago]
    return f"{day:%a} {day.isoformat()}"


def describe_bucket(span: Span, group: Group, now: datetime) -> str:
    """Return the name of a part of a split span."""
    local = dt_util.as_local(span.start)
    if group == HOUR:
        return describe_time(span.start, now)
    if group == DAY:
        return describe_day(local.date(), now)
    if group == WEEK:
        return f"week from {local.date().isoformat()}"
    return f"{local:%Y-%m}" if group == MONTH else f"{local:%Y}"


def describe_duration(seconds: float) -> str:
    """Return a duration in at most two units."""
    if seconds < 60:
        return f"{round(seconds)} s"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    days, hours = divmod(round(seconds / 3600), 24)
    unit = "day" if days == 1 else "days"
    return f"{days} {unit} {hours} h" if hours else f"{days} {unit}"


def _period_to_days(period: str, today: date) -> tuple[date, date]:
    """Return the first and the last day of a named period."""
    monday = today - timedelta(days=today.weekday())
    if period in RECENT_DAYS:
        first = last = today - timedelta(days=RECENT_DAYS.index(period))
    elif period in WEEKDAYS:
        days_ago = (today.weekday() - WEEKDAYS.index(period)) % 7 or 7
        first = last = today - timedelta(days=days_ago)
    elif period == LAST_NIGHT:
        first, last = today - ONE_DAY, today
    elif period == "this_week":
        first, last = monday, today
    elif period == "last_week":
        first, last = monday - timedelta(days=7), monday - ONE_DAY
    elif period == "last_weekend":
        first, last = monday - timedelta(days=2), monday - ONE_DAY
    elif period == "this_month":
        first, last = today.replace(day=1), today
    elif period == "last_month":
        last = today.replace(day=1) - ONE_DAY
        first = last.replace(day=1)
    elif period == "this_year":
        first, last = today.replace(month=1, day=1), today
    else:
        last = today.replace(month=1, day=1) - ONE_DAY
        first = last.replace(month=1, day=1)
    return first, last


def _span_of_period(
    period: str | None, days: tuple[date, date] | None, today: date
) -> tuple[datetime | None, datetime | None]:
    """Return the boundaries of a named period."""
    if days is None:
        return None, None
    if period == LAST_NIGHT:
        return _local(days[0], NIGHT_START), _local(days[1], NIGHT_END)
    return _local(days[0], time.min), _local(days[1] + ONE_DAY, time.min)


def _local(day: date, at: time | None) -> datetime:
    """Return a local time of a day in UTC, by default its beginning."""
    return dt_util.as_utc(
        datetime.combine(day, at or time.min, tzinfo=dt_util.get_default_time_zone())
    )


def _to_time(text: str) -> time | None:
    """Return a time of a day, or nothing when the text is something else."""
    return dt_util.parse_time(text.strip())


def _is_time(text: str) -> bool:
    """Return whether a text is only a time of a day."""
    return _to_time(text) is not None


def _parse_boundary(text: str, day: date, *, last: bool) -> datetime:
    """Return the beginning or the end of a span."""
    if (at := _to_time(text)) is not None:
        return _local(day, at)
    if (whole_day := dt_util.parse_date(text.strip())) is not None:
        return _local(whole_day + ONE_DAY if last else whole_day, time.min)
    return _parse_date_and_time(text)


def _parse_moment(text: str, day: date | None, now: datetime) -> datetime:
    """Return a single moment, the last one when only its time is known."""
    if (at := _to_time(text)) is None:
        return _parse_date_and_time(text)
    if day is not None:
        return _local(day, at)
    today = dt_util.as_local(now).date()
    moment = _local(today, at)
    return moment if moment <= now else _local(today - ONE_DAY, at)


def _parse_date_and_time(text: str) -> datetime:
    """Return a date with a time, which is local unless it has an offset."""
    if (parsed := dt_util.parse_datetime(text.strip())) is None:
        raise PeriodError(f"{text} is not a time. Write it as YYYY-MM-DD HH:MM.")
    return dt_util.as_utc(parsed)


def _next_boundary(start: datetime, group: Group) -> datetime:
    """Return the end of the local hour, day, week, month or year."""
    if group == HOUR:
        whole = start.replace(minute=0, second=0, microsecond=0)
        return whole + timedelta(hours=1)
    day = dt_util.as_local(start).date()
    if group == DAY:
        following = day + ONE_DAY
    elif group == WEEK:
        following = day + timedelta(days=7 - day.weekday())
    elif group == MONTH:
        following = (day.replace(day=1) + timedelta(days=32)).replace(day=1)
    else:
        following = date(day.year + 1, 1, 1)
    return _local(following, time.min)
