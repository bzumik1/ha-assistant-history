"""Test the spans of time."""

from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.assistant_history.period import (
    GROUPS,
    PERIODS,
    Group,
    PeriodError,
    Span,
    describe_bucket,
    describe_duration,
    describe_time,
    parse_request,
    split,
)
from homeassistant.util import dt as dt_util

from . import NOW, TIME_ZONE, local


@pytest.fixture(autouse=True)
def time_zone() -> None:
    """Use the time zone of the tests."""
    dt_util.set_default_time_zone(TIME_ZONE)


@pytest.mark.parametrize(
    ("period", "start", "end"),
    [
        ("today", "2026-12-28", None),
        ("yesterday", "2026-12-27", "2026-12-28"),
        ("day_before_yesterday", "2026-12-26", "2026-12-27"),
        ("last_night", "2026-12-27T22:00", "2026-12-28T07:00"),
        ("monday", "2026-12-21", "2026-12-22"),
        ("sunday", "2026-12-27", "2026-12-28"),
        ("this_week", "2026-12-28", None),
        ("last_week", "2026-12-21", "2026-12-28"),
        ("last_weekend", "2026-12-26", "2026-12-28"),
        ("this_month", "2026-12-01", None),
        ("last_month", "2026-11-01", "2026-12-01"),
        ("this_year", "2026-01-01", None),
        ("last_year", "2025-01-01", "2026-01-01"),
    ],
)
def test_named_periods(period: str, start: str, end: str | None) -> None:
    """Test the periods that the user can name."""
    request = parse_request({"period": period}, NOW)
    assert request.start == datetime.fromisoformat(start).replace(tzinfo=TIME_ZONE)
    assert request.end == (
        datetime.fromisoformat(end).replace(tzinfo=TIME_ZONE) if end else NOW
    )


def test_all_periods_are_in_the_past() -> None:
    """Test that every period begins before now, also at the beginning of a year."""
    new_year = datetime(2027, 1, 1, 0, 30, tzinfo=TIME_ZONE)
    for now in (NOW, new_year):
        for period in PERIODS:
            request = parse_request({"period": period}, now)
            assert request.start is not None
            assert request.start < request.end <= now


@pytest.mark.parametrize(
    ("args", "start", "end"),
    [
        ({}, None, NOW),
        ({"hours_back": 0.5}, NOW - timedelta(minutes=30), NOW),
        ({"start": "2026-12-26"}, local("26 00:00"), NOW),
        (
            {"start": "2026-12-26", "end": "2026-12-26"},
            local("26 00:00"),
            local("27 00:00"),
        ),
        (
            {"start": "2026-12-26 10:00", "end": "2026-12-26 12:30"},
            local("26 10:00"),
            local("26 12:30"),
        ),
        ({"end": "2026-12-26 12:30"}, None, local("26 12:30")),
        (
            {"period": "yesterday", "start": "08:00", "end": "12:00"},
            local("27 08:00"),
            local("27 12:00"),
        ),
        (
            {"period": "saturday", "start": "22:00", "end": "06:00"},
            local("26 22:00"),
            local("27 06:00"),
        ),
        ({"start": "22:00", "end": "06:00"}, local("27 22:00"), local("28 06:00")),
        ({"start": "10:00"}, local("28 10:00"), NOW),
        ({"start": "2026-12-26T10:00:00Z"}, local("26 11:00"), NOW),
    ],
)
def test_own_spans(args: dict[str, Any], start: datetime | None, end: datetime) -> None:
    """Test the spans with a beginning and an end."""
    request = parse_request(args, NOW)
    assert (request.start, request.end, request.moment) == (start, end, None)


@pytest.mark.parametrize(
    ("args", "moment"),
    [
        ({"at": "2026-12-26 03:00"}, local("26 03:00")),
        ({"at": "03:00"}, local("28 03:00")),
        ({"at": "23:00"}, local("27 23:00")),
        ({"at": "03:00", "period": "saturday"}, local("26 03:00")),
    ],
)
def test_moments(args: dict[str, Any], moment: datetime) -> None:
    """Test a single moment."""
    assert parse_request(args, NOW).moment == moment


@pytest.mark.parametrize(
    "args",
    [
        {"at": "2026-12-28 13:00"},
        {"at": "at noon"},
        {"start": "2026-12-29"},
        {"start": "24:00"},
        {"start": "2026-12-27", "end": "2026-12-26"},
    ],
)
def test_wrong_times(args: dict[str, Any]) -> None:
    """Test the times that make no sense."""
    with pytest.raises(PeriodError):
        parse_request(args, NOW)


@pytest.mark.parametrize(
    ("group", "count", "first", "last"),
    [
        ("hour", 729 * 24 + 13, "Sun 2024-12-29 00:00", "today 12:00"),
        ("day", 730, "Sun 2024-12-29", "today"),
        ("week", 106, "week from 2024-12-29", "week from 2026-12-28"),
        ("month", 25, "2024-12", "2026-12"),
        ("year", 3, "2024", "2026"),
    ],
)
def test_split(group: Group, count: int, first: str, last: str) -> None:
    """Test splitting two years with changes to the summer time."""
    now = NOW + timedelta(minutes=10)
    span = Span(datetime(2024, 12, 29, tzinfo=TIME_ZONE), now)
    parts = split(span, group)
    assert len(parts) == count
    assert parts[0].start == span.start
    assert parts[-1].end == span.end
    assert all(one.end == other.start for one, other in pairwise(parts))
    assert describe_bucket(parts[0], group, now) == first
    assert describe_bucket(parts[-1], group, now) == last


def test_groups_get_longer() -> None:
    """Test that the groups are in the order of their length."""
    span = Span(NOW - timedelta(days=800), NOW)
    counts = [len(split(span, group)) for group in GROUPS]
    assert counts == sorted(counts, reverse=True)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (4.4, "4 s"),
        (60, "1 min"),
        (3 * 3600, "3 h"),
        (3 * 3600 + 300, "3 h 5 min"),
        (86400, "1 day"),
        (2 * 86400 + 3600, "2 days 1 h"),
    ],
)
def test_durations(seconds: float, text: str) -> None:
    """Test the descriptions of durations."""
    assert describe_duration(seconds) == text


def test_describe_time_in_another_time_zone() -> None:
    """Test that the days are those of the home."""
    dt_util.set_default_time_zone(ZoneInfo("Asia/Tokyo"))
    assert describe_time(local("27 17:30"), local("28 02:00")) == "today 01:30"
