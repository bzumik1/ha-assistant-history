"""Test the answers of the tool."""

from datetime import timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, MockUser
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.assistant_history.const import (
    CONF_CAUSES,
    CONF_STATISTICS,
    GET_HISTORY,
)
from custom_components.assistant_history.llm import HINT_CAUSES
from custom_components.assistant_history.report import (
    NO_ATTRIBUTE,
    NO_DATA,
    NOT_RECORDED,
    TOO_OLD,
)
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.components.recorder.db_schema import RecorderRuns
from homeassistant.components.recorder.models import StatisticData
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)
from homeassistant.helpers.llm import ToolInput
from homeassistant.helpers.recorder import session_scope
from homeassistant.helpers.translation import async_load_integrations
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from . import NOW, add_statistics, ask, get_api, local, only, play

LIGHT = {"friendly_name": "Kitchen light"}
OUTDOOR = {
    "friendly_name": "Outdoor temperature",
    "device_class": "temperature",
    "unit_of_measurement": "°C",
    "state_class": "measurement",
}
EVENING = [
    ("26 08:00", "light.kitchen", "off"),
    ("27 16:00", "light.kitchen", "on"),
    ("27 17:30", "light.kitchen", "off"),
    ("27 20:00", "light.kitchen", "on"),
    ("27 20:10", "light.kitchen", "unavailable"),
    ("27 20:11", "light.kitchen", "on"),
    ("27 22:00", "light.kitchen", "off"),
]
COLD_NIGHT = [
    ("25 08:00", "sensor.outdoor", "5"),
    ("27 03:00", "sensor.outdoor", "-3.5"),
    ("27 09:00", "sensor.outdoor", "2"),
    ("28 05:00", "sensor.outdoor", "-1"),
]

pytestmark = pytest.mark.usefixtures("history")


def hours(day: str, numbers: list[float]) -> list[StatisticData]:
    """Return hourly statistics from the midnight of a day in December."""
    return [
        {
            "start": local(f"{day} 00:00") + timedelta(hours=index),
            "mean": number,
            "min": number - 0.5,
            "max": number + 0.5,
        }
        for index, number in enumerate(numbers)
    ]


async def test_when_how_often_and_how_long(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test the history of a light."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    answer = await ask(hass, name="Kitchen light")
    assert answer["time"] == {
        "today": "Monday 2026-12-28",
        "from": "Fri 2026-12-18 12:00",
        "to": "now",
    }
    assert only(answer) == {
        "name": "Kitchen light",
        "type": "light",
        "states": {
            "off": {
                "began_times": 3,
                "total": "2 days",
                "last_from": "yesterday 22:00",
                "last_to": "still now",
            },
            "on": {
                "began_times": 2,
                "total": "3 h 30 min",
                "last_from": "yesterday 20:00",
                "last_to": "yesterday 22:00",
            },
        },
        "changes": [
            {"at": "Sat 2026-12-26 08:00", "to": "off", "lasted": "1 day 8 h"},
            {"at": "yesterday 16:00", "to": "on", "lasted": "1 h 30 min"},
            {"at": "yesterday 17:30", "to": "off", "lasted": "2 h 30 min"},
            {"at": "yesterday 20:00", "to": "on", "lasted": "2 h"},
            {"at": "yesterday 22:00", "to": "off", "lasted": "14 h so far"},
        ],
    }


async def test_beginning_that_is_not_known(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a state from a start of Home Assistant is not taken for a change."""
    with session_scope(hass=hass) as session:
        session.add(RecorderRuns(start=dt_util.as_utc(local("26 07:59"))))
    await play(hass, freezer, EVENING, attributes=LIGHT)
    entity = only(await ask(hass, name="Kitchen light"))
    assert entity["states"]["off"]["began_times"] == 2
    assert len(entity["changes"]) == 4

    entity = only(
        await ask(hass, name="Kitchen light", period="yesterday", end="12:00")
    )
    assert entity["states"] == {
        "off": {
            "began_times": 0,
            "total": "12 h",
            "last_from": "already before Sat 2026-12-26 08:00",
            "last_to": "yesterday 16:00",
        }
    }


async def test_end_that_is_not_known(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test a state that lasted long after the time that the user asks about."""
    await play(hass, freezer, [("19 10:00", "light.kitchen", "on")])
    entity = only(await ask(hass, name="kitchen", start="2026-12-19", end="2026-12-19"))
    assert entity["states"]["on"]["total"] == "14 h"
    assert entity["states"]["on"]["last_to"] == "still at yesterday 00:00"
    assert entity["changes"][0]["lasted"] == "7 days 14 h or more"


async def test_only_one_state(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test asking only about the time when a light was on."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    entity = only(await ask(hass, name="kitchen lights", state=["on"], end="18:00"))
    assert entity["states"] == {
        "on": {
            "began_times": 2,
            "total": "3 h 30 min",
            "last_from": "yesterday 20:00",
            "last_to": "yesterday 22:00",
        }
    }

    entity = only(
        await ask(hass, name="Kitchen light", state="on", at="", hours_back=2)
    )
    assert entity["states"] == {}
    assert entity["note"] == "Never in this time."

    entity = only(
        await ask(
            hass, name="Kitchen light", period="yesterday", start="19:00", end="21:00"
        )
    )
    assert entity["states"]["on"] == {
        "began_times": 1,
        "total": "1 h",
        "last_from": "yesterday 20:00",
        "last_to": "yesterday 22:00",
    }
    assert entity["states"]["off"]["last_from"] == "yesterday 17:30"
    assert entity["changes"][-1]["lasted"] == "2 h"

    entity = only(
        await ask(hass, name="Kitchen light", start="2026-12-19", end="2026-12-19")
    )
    assert entity["note"] == NO_DATA

    entity = only(await ask(hass, name="Kitchen light", state="unavailable"))
    assert entity["states"]["unavailable"]["total"] == "1 min"


async def test_states_in_the_language_of_the_home(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that a state can be named as in the language of the home."""
    hass.config.language = "cs"
    assert await async_setup_component(hass, "binary_sensor", {})
    await async_load_integrations(hass, {"binary_sensor"})
    await play(
        hass,
        freezer,
        [
            ("26 08:00", "binary_sensor.door", "off"),
            ("27 16:00", "binary_sensor.door", "on"),
            ("27 16:05", "binary_sensor.door", "off"),
        ],
        attributes={"friendly_name": "Hlavní dveře", "device_class": "door"},
    )
    for state in ("on", "open", "otevřeno", "Otevřeno, opening"):
        entity = only(await ask(hass, name="hlavni dvere", state=state))
        assert list(entity["states"]) == ["on (Otevřeno)"]
        assert entity["states"]["on (Otevřeno)"]["total"] == "5 min"

    entity = only(await ask(hass, name="hlavni dvere", state="unlocked"))
    assert entity["its_states"] == ["off (Zavřeno)", "on (Otevřeno)"]


async def test_groups_of_a_state(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test comparing how long a light was on every day."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    entity = only(
        await ask(
            hass, name="Kitchen light", state="on", start="2026-12-26", group_by="day"
        )
    )
    assert entity["parts"] == [
        {"when": "yesterday", "on": "3 h 30 min, began 2 times"},
    ]
    entity = only(
        await ask(hass, name="Kitchen light", period="last_year", group_by="day")
    )
    assert entity["note"] == TOO_OLD


async def test_numbers_from_states(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test the numbers of a sensor without statistics."""
    await play(hass, freezer, COLD_NIGHT, attributes=OUTDOOR)
    assert only(await ask(hass, name="Outdoor temperature", period="yesterday")) == {
        "name": "Outdoor temperature",
        "type": "temperature",
        "lowest": {"value": "-3.5 °C", "at": "yesterday 03:00"},
        "highest": {"value": "5 °C", "at": "yesterday 00:00"},
        "average": "1 °C",
        "at_the_beginning": "5 °C",
        "at_the_end": "2 °C",
    }
    entity = only(
        await ask(hass, name="Outdoor temperature", start="2026-12-26", group_by="day")
    )
    assert entity["parts"] == [
        {"when": "Sat 2026-12-26", "value": "5 °C"},
        {
            "when": "yesterday",
            "lowest": "-3.5 °C",
            "highest": "5 °C",
            "average": "1 °C",
        },
        {"when": "today", "lowest": "-1 °C", "highest": "2 °C", "average": "0.25 °C"},
    ]


async def test_limits(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Test when it froze."""
    await play(hass, freezer, COLD_NIGHT, attributes=OUTDOOR)
    entity = only(await ask(hass, name="Outdoor temperature", below=0))
    assert entity["states"] == {
        "below 0": {
            "began_times": 2,
            "total": "13 h",
            "last_from": "today 05:00",
            "last_to": "still now",
        }
    }
    entity = only(await ask(hass, name="Outdoor temperature", above=1, below=3))
    assert entity["states"]["above 1 and below 3"]["total"] == "20 h"
    entity = only(await ask(hass, name="Outdoor temperature", above=30))
    assert entity["note"] == "Never in this time."


async def test_limits_before_the_states(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the statistics know what the states no longer do."""
    await play(hass, freezer, COLD_NIGHT, attributes=OUTDOOR)
    rows = [*hours("12", [2, -9.8, -10.2, 3]), *hours("13", [4])]
    rows.append({"start": local("13 01:00")})
    add_statistics(hass, "sensor.outdoor", rows)
    await async_wait_recording_done(hass)

    entity = only(await ask(hass, name="Outdoor temperature", below=-10))
    assert entity["states"] == {
        "below -10": {
            "began_times": 1,
            "total": "2 h",
            "last_from": "Sat 2026-12-12 01:00",
            "last_to": "Sat 2026-12-12 03:00",
        }
    }
    assert entity["source"] == "hourly statistics"

    entity = only(
        await ask(
            hass,
            name="Outdoor temperature",
            below=-10,
            start="2026-12-12",
            end="2026-12-13",
        )
    )
    assert entity["states"]["below -10"]["total"] == "2 h"

    entity = only(
        await ask(hass, name="Outdoor temperature", below=-10, period="last_year")
    )
    assert entity["note"] == TOO_OLD


async def test_numbers_from_statistics(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test the numbers of a time that the states no longer reach."""
    await play(hass, freezer, COLD_NIGHT, attributes=OUTDOOR)
    add_statistics(hass, "sensor.outdoor", hours("12", [2, -9.8, -10.2, 3]))
    await async_wait_recording_done(hass)
    entity = only(
        await ask(
            hass,
            name="Outdoor temperature",
            start="2026-12-12",
            end="2026-12-12",
            group_by="hour",
        )
    )
    assert entity["lowest"] == {"value": "-10.7 °C", "at": "Sat 2026-12-12 02:00"}
    assert entity["highest"] == {"value": "3.5 °C", "at": "Sat 2026-12-12 03:00"}
    assert entity["average"] == "-3.75 °C"
    assert entity["parts"][1] == {
        "when": "Sat 2026-12-12 01:00",
        "lowest": "-10.3 °C",
        "highest": "-9.3 °C",
        "average": "-9.8 °C",
    }
    assert len(entity["parts"]) == 4

    entity = only(await ask(hass, name="Outdoor temperature", period="this_year"))
    assert entity["lowest"]["at"].startswith("Sat 2026-12-12")
    entity = only(await ask(hass, name="Outdoor temperature", period="yesterday"))
    assert entity["lowest"]["at"] == "yesterday 03:00"
    entity = only(await ask(hass, name="Outdoor temperature", period="last_year"))
    assert entity["note"] == NO_DATA


async def test_too_many_states(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that statistics replace states when there are too many of them."""
    await play(hass, freezer, COLD_NIGHT, attributes=OUTDOOR)
    five_minutes: list[StatisticData] = [
        {
            "start": local("27 03:00") + timedelta(minutes=5 * index),
            "mean": number,
            "min": number,
            "max": number,
        }
        for index, number in enumerate([-3.5, -4, 1])
    ]
    add_statistics(hass, "sensor.outdoor", five_minutes, short=True)
    await async_wait_recording_done(hass)
    with patch("custom_components.assistant_history.history.MAX_ROWS_PER_ENTITY", 1):
        entity = only(await ask(hass, name="Outdoor temperature", period="yesterday"))
        assert entity["lowest"] == {"value": "-4 °C", "at": "yesterday 03:05"}
        entity = only(
            await ask(hass, name="Outdoor temperature", period="yesterday", below=0)
        )
        assert entity["states"]["below 0"]["total"] == "10 min"
        assert entity["source"] == "5-minute statistics"

        await play(hass, freezer, EVENING, attributes=LIGHT)
        answer = await ask(hass, name="Kitchen light")
        assert answer["time"]["from"] == "yesterday 22:00"
        answer = await ask(hass, name="Kitchen light", period="yesterday", end="21:00")
        assert only(answer)["states"]["on"] == {
            "began_times": 0,
            "total": "49 min",
            "last_from": "already before yesterday 20:11",
            "last_to": "still at yesterday 21:00",
        }


async def test_meters(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Test how much energy was used."""
    attributes = {
        "friendly_name": "Energy",
        "device_class": "energy",
        "unit_of_measurement": "kWh",
        "state_class": "total_increasing",
    }
    await play(
        hass, freezer, [("27 10:00", "sensor.energy", "130")], attributes=attributes
    )
    add_statistics(
        hass,
        "sensor.energy",
        [
            {"start": local("12 10:00"), "state": 100, "sum": 0},
            {"start": local("12 20:00"), "state": 104, "sum": 4},
            {"start": local("13 10:00"), "state": 130, "sum": 30},
        ],
        unit="kWh",
        unit_class="energy",
        is_meter=True,
    )
    await async_wait_recording_done(hass)
    entity = only(await ask(hass, name="Energy", period="this_month", group_by="day"))
    assert entity == {
        "name": "Energy",
        "type": "energy",
        "used_in_total": "30 kWh",
        "parts": [
            {"when": "Sat 2026-12-12", "used_in_total": "4 kWh"},
            {"when": "Sun 2026-12-13", "used_in_total": "26 kWh"},
        ],
        "source": "hourly statistics",
    }
    entity = only(await ask(hass, name="Energy", at="2026-12-12 20:15"))
    assert entity["value"] == "104 kWh"


async def test_statistics_without_an_entity(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test the statistics that the user chose in the options."""
    add_statistics(
        hass,
        "supplier:gas",
        hours("12", [100_000, 0.12345]),
        unit="m³",
        unit_class="volume",
    )
    await async_wait_recording_done(hass)
    assert "error" in await ask(hass, name="Supplier")
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_STATISTICS: ["supplier:gas"]}
    )
    await hass.config_entries.async_reload(mock_config_entry.entry_id)
    entity = only(
        await ask(hass, name="supplier", start="2026-12-12", end="2026-12-12")
    )
    assert entity["type"] == "statistic"
    assert entity["highest"]["value"] == "100000 m³"
    assert entity["at_the_end"] == "0.1235 m³"
    assert "error" not in await ask(hass, name="supplier", state="on")
    entity = only(await ask(hass, name="supplier", above=5))
    assert entity["states"]["above 5"]["total"] == "1 h"
    entity = only(await ask(hass, name="supplier", at="2026-12-12 00:30"))
    assert entity["note"] == "Average of that hour."


async def test_moments(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Test what it was like at some time."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    await play(hass, freezer, COLD_NIGHT, attributes=OUTDOOR)
    add_statistics(hass, "sensor.outdoor", hours("12", [2, -9.8]))
    await async_wait_recording_done(hass)

    async def state(at: str, name: str = "Kitchen light") -> dict[str, Any]:
        entity = only(await ask(hass, name=name, at=at))
        return {key: entity[key] for key in entity if key not in ("name", "type")}

    assert await state("2026-12-27 16:30") == {"state": "on"}
    assert await state("11:00") == {"state": "off"}
    assert await state("2026-12-20 11:00") == {"note": NO_DATA}
    assert await state("2026-12-27 05:00", "Outdoor temperature") == {
        "value": "-3.5 °C"
    }
    assert await state("2026-12-12 01:20", "Outdoor temperature") == {
        "value": "-9.8 °C",
        "note": "Average of that hour.",
    }
    assert await state("2026-12-12 05:20", "Outdoor temperature") == {"note": NO_DATA}


async def test_attributes(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Test the history of attributes."""
    name = {"friendly_name": "Heating"}
    for time, attributes in (
        ("27 06:00", {"temperature": 20, "hvac_action": "idle"}),
        ("27 08:00", {"temperature": 22, "hvac_action": "heating"}),
        ("27 10:00", {"temperature": 22, "hvac_action": "idle"}),
    ):
        await play(
            hass,
            freezer,
            [(time, "climate.heating", "heat")],
            attributes=name | attributes,
        )
    entity = only(await ask(hass, name="Heating", attribute="temperature"))
    assert entity["highest"] == {"value": "22 °C", "at": "yesterday 08:00"}
    entity = only(await ask(hass, name="Heating", attribute="temperature", above=21))
    assert entity["states"]["above 21"]["began_times"] == 1
    entity = only(
        await ask(hass, name="Heating", attribute="hvac_action", state="heating")
    )
    assert entity["states"]["heating"]["total"] == "2 h"
    entity = only(
        await ask(hass, name="Heating", attribute="temperature", at="2026-12-27 07:00")
    )
    assert entity["value"] == "20 °C"
    entity = only(await ask(hass, name="Heating", attribute="percentage"))
    assert entity["note"] == NO_ATTRIBUTE


async def test_brightness_and_titles(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that attributes are described as a person would do it."""
    await play(
        hass,
        freezer,
        [("27 06:00", "light.kitchen", "on")],
        attributes=LIGHT | {"brightness": 128},
    )
    entity = only(await ask(hass, name="Kitchen light", attribute="brightness"))
    assert entity["highest"]["value"] == "50 %"
    await play(
        hass,
        freezer,
        [("27 06:00", "media_player.radio", "playing")],
        attributes={"friendly_name": "Radio", "media_title": "News"},
    )
    entity = only(await ask(hass, name="Radio", attribute="media_title"))
    assert list(entity["states"]) == ["News"]


async def test_things_that_happen(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test a doorbell, whose state is the time of the last ring."""
    for time in ("26 08:00", "27 16:00"):
        await play(
            hass,
            freezer,
            [(time, "event.doorbell", local(time).isoformat())],
            attributes={"friendly_name": "Doorbell", "event_type": "ring"},
        )
    await play(
        hass,
        freezer,
        [("27 18:00", "event.doorbell", "unavailable")],
        attributes={"friendly_name": "Doorbell"},
    )
    entity = only(await ask(hass, name="Doorbell"))
    assert entity["times"] == 2
    assert entity["last_times"] == [
        {"at": "yesterday 16:00", "what": "ring"},
        {"at": "Sat 2026-12-26 08:00", "what": "ring"},
    ]
    entity = only(await ask(hass, name="Doorbell", period="today"))
    assert (entity["times"], entity["note"]) == (0, "Never.")

    await play(
        hass,
        freezer,
        [("27 18:00", "button.siren", "unknown")],
        attributes={"friendly_name": "Siren"},
    )
    assert only(await ask(hass, name="Siren"))["last_times"] == []


async def test_pictures(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Test a map and a snapshot, whose states are the times of their pictures."""
    await play(
        hass,
        freezer,
        [
            ("27 07:31", "camera.map", "2026-12-27 07:31:00"),
            ("28 09:25", "camera.map", "2026-12-28 09:25:05"),
        ],
        attributes={"friendly_name": "Robot map"},
    )
    await play(
        hass,
        freezer,
        [("28 08:00", "image.visitor", "2026-12-28T07:00:00+00:00")],
        attributes={"friendly_name": "Visitor"},
    )
    await play(
        hass,
        freezer,
        [
            ("26 08:00", "camera.door", "idle"),
            ("28 10:00", "camera.door", "recording"),
        ],
        attributes={"friendly_name": "Door"},
    )
    entity = only(await ask(hass, name="Robot map"))
    assert entity["times"] == 2
    assert entity["last_times"] == [
        {"at": "today 09:25"},
        {"at": "yesterday 07:31"},
    ]
    assert entity["note"].startswith("Only the times when its picture changed.")
    entity = only(await ask(hass, name="Visitor", period="yesterday"))
    assert (entity["times"], entity["note"]) == (0, "Never.")

    assert only(await ask(hass))["name"] == "Door"

    await play(
        hass,
        freezer,
        [("27 08:00", "sensor.robot_error", "none")],
        attributes={"friendly_name": "Robot error"},
    )
    assert only(await ask(hass, name="Robot"))["name"] == "Robot error"
    assert only(await ask(hass, name="Robot map"))["name"] == "Robot map"


async def test_times_as_states(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test a sensor whose state is a time."""
    await play(
        hass,
        freezer,
        [("27 18:00", "sensor.finished", "2026-12-27T16:30:00+00:00")],
        attributes={"friendly_name": "Finished", "device_class": "timestamp"},
    )
    entity = only(await ask(hass, name="Finished"))
    assert list(entity["states"]) == ["yesterday 17:30"]


async def test_numbers_that_are_only_labels(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test a sensor whose numbers do not measure anything."""
    await play(
        hass,
        freezer,
        [("27 08:00", "sensor.program", "3"), ("27 09:00", "sensor.program", "12")],
    )
    entity = only(await ask(hass, name="program"))
    assert [change["to"] for change in entity["changes"]] == ["3", "12"]


async def test_whole_home(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Test what happened in the home."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    await play(hass, freezer, COLD_NIGHT, attributes=OUTDOOR)
    await play(
        hass,
        freezer,
        [
            ("26 08:00", "light.hall", "off"),
            ("26 08:00", "light.bedroom", "off"),
            ("26 08:00", "light.attic", "unavailable"),
            ("26 08:00", "cover.blind", "closed"),
            ("27 13:00", "cover.blind", "open"),
        ],
    )
    await play(
        hass,
        freezer,
        [("27 23:00", "event.doorbell", local("27 23:00").isoformat())],
        attributes={"friendly_name": "Doorbell"},
    )
    answer = await ask(hass)
    assert answer["time"]["from"] == "yesterday 12:00"
    assert [entity["name"] for entity in answer["entities"]] == [
        "Doorbell",
        "Kitchen light",
        "blind",
    ]
    assert [change["at"] for change in answer["changes"]] == [
        "yesterday 13:00",
        "yesterday 16:00",
        "yesterday 17:30",
        "yesterday 20:00",
        "yesterday 22:00",
    ]
    assert answer["unchanged"] == {"all the time off": ["bedroom", "hall"]}
    assert answer["nothing_happened_or_no_records"] == ["attic"]

    answer = await ask(hass, domain="light", state="on", period="yesterday")
    assert only(answer)["name"] == "Kitchen light"
    assert answer["unchanged"] == {"never": ["bedroom", "hall"]}

    with (
        patch("custom_components.assistant_history.report.MAX_HOME_CHANGES", 1),
        patch("custom_components.assistant_history.report.MAX_LISTED_ENTITIES", 1),
        patch("custom_components.assistant_history.llm.MAX_ENTITIES", 5),
    ):
        answer = await ask(hass)
        assert len(answer["changes"]) == 1
        assert answer["earlier_changes_left_out"] == 4
        assert answer["entities_not_searched"] == 1


async def test_many_numbers(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test finding the coldest room."""
    for index in range(5):
        await play(
            hass,
            freezer,
            [("27 08:00", f"sensor.room_{index}", str(index))]
            if index
            else [("27 08:00", "sensor.room_0", "unknown")],
            attributes=OUTDOOR | {"friendly_name": f"Room {index}"},
        )
    answer = await ask(hass, device_class=["temperature"])
    assert [entity["lowest"]["value"] for entity in answer["entities"]] == [
        "1 °C",
        "2 °C",
        "3 °C",
        "4 °C",
    ]
    assert answer["nothing_happened_or_no_records"] == ["Room 0"]
    assert "changes" not in answer


async def test_shortened_lists(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the answer says when it leaves something out."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    with (
        patch("custom_components.assistant_history.report.MAX_CHANGES", 2),
        patch("custom_components.assistant_history.report.MAX_LISTED_STATES", 1),
    ):
        entity = only(await ask(hass, name="Kitchen light"))
    assert [change["at"] for change in entity["changes"]] == [
        "yesterday 20:00",
        "yesterday 22:00",
    ]
    assert entity["earlier_changes_left_out"] == 3
    assert list(entity["states"]) == ["off"]
    assert entity["states_left_out"] == 1


async def test_areas_and_floors(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test looking for entities by their place."""
    floor = fr.async_get(hass).async_create("Upstairs", aliases={"Attic"})
    areas = ar.async_get(hass)
    bedroom = areas.async_create("Bedroom", floor_id=floor.floor_id)
    areas.async_create("Obývák")
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        "light", "test", "1", suggested_object_id="bed"
    )
    registry.async_update_entity(entry.entity_id, area_id=bedroom.id)
    devices = dr.async_get(hass)
    for name, area in (("Freezer", areas.async_create("Garage").id), ("Fan", None)):
        device = devices.async_get_or_create(
            config_entry_id=mock_config_entry.entry_id,
            identifiers={("test", name)},
            name=name,
        )
        devices.async_update_device(device.id, area_id=area)
        entry = registry.async_get_or_create(
            "switch",
            "test",
            name,
            suggested_object_id=name,
            device_id=device.id,
        )
        await play(hass, freezer, [("27 08:00", entry.entity_id, "on")])
    registry.async_get_or_create("light", "test", "2", suggested_object_id="kitchen")
    await play(hass, freezer, [("27 08:00", "light.bed", "on")])
    await play(hass, freezer, EVENING, attributes=LIGHT)

    for area in ("bedroom", "attic", "Bedrooms", "droom"):
        entity = only(await ask(hass, area=area))
        assert (entity["name"], entity["area"]) == ("bed", "Bedroom")
    assert only(await ask(hass, area="Garage"))["name"] == "Freezer"
    assert (await ask(hass, area="Garden"))["names"] == [
        "Bedroom",
        "Garage",
        "Obývák",
    ]
    assert (await ask(hass, area="obýváku"))["error"].startswith("Nothing exposed")
    entity = only(await ask(hass, area="Bedroom", name="Kitchen light"))
    assert entity["name"] == "Kitchen light"


async def test_only_exposed_entities(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the assistant does not see what is not exposed to it."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    async_expose_entity(hass, "conversation", "light.kitchen", False)
    for args in ({"name": "Kitchen light"}, {"name": "light.kitchen"}, {}):
        answer = await ask(hass, **args)
        assert "error" in answer
        assert "Kitchen light" not in answer["names"]


@pytest.mark.parametrize(
    "args",
    [
        {"period": "someday"},
        {"start": "2026-12-29"},
        {"domain": "vacuum"},
        {"name": "??"},
        {"name": "Garage"},
    ],
)
async def test_errors(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, args: dict[str, Any]
) -> None:
    """Test that the model learns what is wrong."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    answer = await ask(hass, **args)
    assert answer["error"]
    assert answer.get("names", ["Kitchen light"]) == ["Kitchen light"]


async def test_reload_during_a_conversation(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that the tool of an unloaded integration fails clearly."""
    api = await get_api(hass)
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    with pytest.raises(HomeAssistantError) as error:
        await api.async_call_tool(ToolInput(GET_HISTORY, {}))
    assert error.value.translation_key == "not_loaded"


async def test_who_did_it(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the answer names people and automations."""
    user = MockUser(id="a" * 32, name="Jane").add_to_hass(hass)
    system = MockUser(id="b" * 32, name="System", system_generated=True)
    system.add_to_hass(hass)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "Lights out",
                "triggers": {"trigger": "event", "event_type": "bedtime"},
                "actions": {"event": "nothing"},
            }
        },
    )
    await hass.async_block_till_done()
    await play(hass, freezer, EVENING[:1], attributes=LIGHT)
    for time, state, context in (
        ("27 16:00", "on", Context(user_id=user.id)),
        ("27 17:00", "off", Context(user_id=system.id)),
        ("27 18:00", "on", Context()),
    ):
        await play(
            hass,
            freezer,
            [(time, "light.kitchen", state)],
            attributes=LIGHT,
            context=context,
        )
    freezer.move_to(local("27 18:59"))
    context = Context()
    hass.bus.async_fire(
        "automation_triggered",
        {"name": "Lights out", "entity_id": "automation.lights_out"},
        context=context,
    )
    await play(
        hass,
        freezer,
        [("27 19:00", "light.kitchen", "off")],
        attributes=LIGHT,
        context=context,
    )
    for source in ("binary_sensor.motion", "binary_sensor.hidden"):
        time = "27 20:00" if source.endswith("motion") else "27 21:00"
        context = Context()
        await play(hass, freezer, [("26 08:00", source, "off")])
        await play(hass, freezer, [(time, source, "on")], context=context)
        await play(
            hass,
            freezer,
            [(f"{time[:-1]}1", "light.kitchen", "on" if "motion" in source else "off")],
            attributes=LIGHT,
            context=context,
        )
    async_expose_entity(hass, "conversation", "binary_sensor.hidden", False)

    answer = await ask(hass, name="Kitchen light")
    assert [change.get("caused_by") for change in only(answer)["changes"]] == [
        None,
        "Jane",
        None,
        None,
        "automation Lights out",
        "motion",
        None,
    ]
    assert HINT_CAUSES in answer["how_to_answer"]

    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_CAUSES: False}
    )
    await hass.config_entries.async_reload(mock_config_entry.entry_id)
    answer = await ask(hass, name="Kitchen light")
    assert "caused_by" not in str(only(answer))
    assert HINT_CAUSES not in answer["how_to_answer"]


async def test_home_without_the_logbook(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the causes are left out when there is no logbook."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    hass.data.pop("logbook")
    entity = only(await ask(hass, name="Kitchen light"))
    assert len(entity["changes"]) == 5


async def test_change_that_is_not_saved_yet(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the current state counts before the recorder saves it."""
    await play(hass, freezer, EVENING, attributes=LIGHT)
    freezer.move_to(NOW - timedelta(seconds=30))
    with patch("homeassistant.components.recorder.core.Recorder.queue_task"):
        hass.states.async_set("light.kitchen", "on", LIGHT)
        await hass.async_block_till_done()
        freezer.move_to(NOW)
        entity = only(await ask(hass, name="Kitchen light"))
    assert entity["changes"][-1] == {
        "at": "today 11:59",
        "to": "on",
        "lasted": "30 s so far",
    }


@pytest.mark.parametrize(
    "recorder_config", [{"commit_interval": 0, "exclude": {"domains": ["light"]}}]
)
async def test_entity_without_records(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test an entity that the recorder leaves out."""
    hass.states.async_set("light.kitchen", "unavailable", LIGHT)
    await play(hass, freezer, [])
    assert only(await ask(hass, name="Kitchen light"))["note"] == NOT_RECORDED
    entity = only(await ask(hass, name="Kitchen light", at="10:00"))
    assert entity["note"] == NOT_RECORDED


@pytest.mark.parametrize("recorder_config", [{"auto_purge": False}])
async def test_records_that_are_never_deleted(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the whole history is searched when nothing is deleted."""
    await play(hass, freezer, [("11 08:00", "light.kitchen", "on")], attributes=LIGHT)
    answer = await ask(hass, name="Kitchen light")
    assert answer["time"]["from"].startswith("Thu 2026-12-10")
