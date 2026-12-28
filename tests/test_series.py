"""Test the calculations with values over time."""

import pytest

from custom_components.assistant_history.series import (
    Extreme,
    NumberSummary,
    Sample,
    Stretch,
    clip,
    summarize_numbers,
    summarize_values,
    to_number,
    to_stretches,
)

HOUR = 3600


def test_short_gaps_are_ignored() -> None:
    """Test that a lost connection does not turn a light off."""
    samples = [
        Sample(0, "off"),
        Sample(HOUR, "on"),
        Sample(2 * HOUR, None),
        Sample(2 * HOUR + 60, "on"),
        Sample(3 * HOUR, "off"),
    ]
    stretches = to_stretches(samples, 0, 4 * HOUR)
    assert stretches == [
        Stretch("off", 0, HOUR, began_before=True),
        Stretch("on", HOUR, 3 * HOUR),
        Stretch("off", 3 * HOUR, 4 * HOUR),
    ]


def test_long_gaps_do_not_count() -> None:
    """Test that the time in which nothing is known is left out."""
    samples = [Sample(0, "on"), Sample(HOUR, None), Sample(3 * HOUR, "on")]
    (stretch,) = to_stretches(samples, 0, 4 * HOUR)
    assert stretch.duration == 2 * HOUR
    (summary,) = summarize_values([stretch])
    assert (summary.started, summary.total) == (0, 2 * HOUR)


def test_value_after_an_unknown_one_did_not_begin() -> None:
    """Test that a value before which nothing is known is not taken for a change."""
    samples = [Sample(HOUR, None), Sample(2 * HOUR, "on"), Sample(3 * HOUR, "off")]
    stretches = to_stretches(samples, 0, 4 * HOUR)
    assert [one.began_before for one in stretches[1:]] == [True, False]


def test_first_value_after_the_start_began() -> None:
    """Test a value whose predecessor was deleted from the database."""
    (stretch,) = to_stretches([Sample(HOUR, "on")], 0, 2 * HOUR)
    assert not stretch.began_before


def test_change_during_a_gap_counts() -> None:
    """Test that a value that is different after a gap began."""
    samples = [
        Sample(0, "off"),
        Sample(HOUR, None),
        Sample(2 * HOUR, "on"),
        Sample(2 * HOUR, "off"),
    ]
    stretches = to_stretches(samples, 0, 4 * HOUR)
    assert len(stretches) == 1
    samples[-1] = Sample(3 * HOUR, "off")
    assert [one.value for one in to_stretches(samples, 0, 4 * HOUR)] == [
        "off",
        None,
        "on",
        "off",
    ]


def test_clip() -> None:
    """Test cutting stretches at the boundaries of a day."""
    stretches = [
        Stretch("on", 0, 10, gap=5),
        Stretch("off", 10, 20),
        Stretch("on", 20, 30),
    ]
    clipped = clip(clip(stretches, 5, 20), 6, 20)
    assert clipped == [
        Stretch("on", 6, 10, gap=2, began_before=True),
        Stretch("off", 10, 20),
    ]
    assert clipped[0].whole == stretches[0]


def test_latest_value_is_first() -> None:
    """Test the summary of values."""
    summaries = summarize_values(
        [
            Stretch("on", 0, 10, began_before=True),
            Stretch("off", 10, 20),
            Stretch(None, 20, 25),
            Stretch("on", 25, 40),
        ]
    )
    assert [(one.value, one.started, one.total) for one in summaries] == [
        ("on", 1, 25),
        ("off", 1, 10),
    ]


def test_numbers() -> None:
    """Test that the average depends on how long the numbers lasted."""
    assert summarize_numbers(
        [
            Stretch("10", 0, 30),
            Stretch("broken", 30, 40),
            Stretch("-2", 40, 50),
            Stretch("4", 50, 60),
        ]
    ) == NumberSummary(
        lowest=Extreme(-2, 40),
        highest=Extreme(10, 0),
        average=pytest.approx(6.4),
        first=10,
        last=4,
        change=-6,
    )
    assert summarize_numbers([Stretch(None, 0, 10)]) == NumberSummary()


@pytest.mark.parametrize(
    ("text", "number"),
    [("1.5", 1.5), (None, None), ("on", None), ("nan", None), ("inf", None)],
)
def test_to_number(text: str | None, number: float | None) -> None:
    """Test reading numbers."""
    assert to_number(text) == number
