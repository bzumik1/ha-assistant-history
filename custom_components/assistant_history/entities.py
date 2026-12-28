"""The entities that the assistant may look at."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import Enum, auto
import re
import unicodedata

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.const import EntityStateAttribute
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
    intent,
)
from homeassistant.util import dt as dt_util

from .const import MAX_SUGGESTIONS

OCCURRENCE_DOMAINS = {"button", "event", "image", "input_button", "scene"}
PICTURE_DOMAINS = {"camera", "image"}
NUMBER_DOMAINS = {"counter", "input_number", "number"}
STATISTIC_DOMAIN = "statistic"
WORD = re.compile(r"\w+")
MIN_COMMON_BEGINNING = 3
MAX_DIFFERENT_ENDING = 3
MIN_PART_LENGTH = 3


class NotFoundError(Exception):
    """Nothing that the assistant may look at fits what the user asks about."""

    def __init__(self, message: str, suggestions: list[str]) -> None:
        """Initialize the error."""
        super().__init__(message)
        self.suggestions = suggestions


class Kind(Enum):
    """What the state of an entity means."""

    STATE = auto()
    NUMBER = auto()
    OCCURRENCE = auto()


@dataclass(frozen=True, slots=True)
class Target:
    """Something whose history can be read."""

    id: str
    name: str
    names: tuple[str, ...]
    kind: Kind
    domain: str
    area: str | None = None
    device_class: str | None = None
    platform: str | None = None
    translation_key: str | None = None
    unit: str | None = None
    live: State | None = None

    @property
    def is_picture(self) -> bool:
        """Return whether the state is only the time of the last picture."""
        return self.kind is Kind.OCCURRENCE and self.domain in PICTURE_DOMAINS


@dataclass(frozen=True, slots=True)
class Filter:
    """Which entities the user asks about."""

    name: str | None = None
    area: str | None = None
    domains: tuple[str, ...] = ()
    device_classes: tuple[str, ...] = ()

    @property
    def is_general(self) -> bool:
        """Return whether the user asks about the home and not about a thing."""
        return not (self.name or self.domains or self.device_classes)


@callback
def async_get_targets(
    hass: HomeAssistant, assistant: str, statistics: Iterable[Target]
) -> list[Target]:
    """Return everything that is exposed to the assistant."""
    targets = [
        _create_target(hass, state)
        for state in hass.states.async_all()
        if async_should_expose(hass, assistant, state.entity_id)
    ]
    return [*sorted(targets, key=lambda target: target.name), *statistics]


@callback
def async_find_targets(
    hass: HomeAssistant, targets: Sequence[Target], wanted: Filter
) -> list[Target]:
    """Return the targets that the user asks about."""
    in_place = targets
    if wanted.area is not None:
        areas = _find_areas(hass, wanted.area)
        in_place = [target for target in targets if target.area in areas]
        if not areas and wanted.name is None:
            raise NotFoundError(
                f"There is no area {wanted.area}.",
                sorted(area.name for area in ar.async_get(hass).async_list_areas()),
            )
    allowed = [
        target
        for target in in_place
        if (not wanted.domains or target.domain in wanted.domains)
        and (not wanted.device_classes or target.device_class in wanted.device_classes)
    ]
    if wanted.name is not None:
        for candidates in (allowed, in_place, targets):
            if found := _find_name(candidates, wanted.name):
                return [one for one in found if not one.is_picture] or found
        raise NotFoundError(
            f"Nothing exposed to you is called {wanted.name}.",
            _suggest_names(allowed or targets, wanted.name),
        )
    if wanted.is_general:
        allowed = [
            target
            for target in allowed
            if target.kind is not Kind.NUMBER and not target.is_picture
        ]
    if not allowed:
        raise NotFoundError(
            "Nothing exposed to you fits. Try other or fewer filters.",
            _suggest_names(in_place or targets, None),
        )
    return allowed


def _suggest_names(targets: Iterable[Target], name: str | None) -> list[str]:
    """Return the names that are the most similar to one that was not found."""
    names = sorted({target.name for target in targets})
    if name is not None:
        wanted = simplify(name)
        names.sort(
            key=lambda other: SequenceMatcher(None, wanted, simplify(other)).ratio(),
            reverse=True,
        )
    return names[:MAX_SUGGESTIONS]


def simplify(text: str) -> str:
    """Return a text without case and diacritics."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


@callback
def _create_target(hass: HomeAssistant, state: State) -> Target:
    """Describe an entity."""
    entry = er.async_get(hass).async_get(state.entity_id)
    aliases = intent.async_get_entity_aliases(hass, entry, state=state)
    names = [alias for alias in aliases if alias]
    return Target(
        id=state.entity_id,
        name=names[0] if names else state.name,
        names=(*names, state.name, state.entity_id),
        kind=_kind_of(state),
        domain=state.domain,
        area=_area_of(hass, entry),
        device_class=state.attributes.get(EntityStateAttribute.DEVICE_CLASS),
        platform=entry.platform if entry else None,
        translation_key=entry.translation_key if entry else None,
        unit=state.attributes.get(EntityStateAttribute.UNIT_OF_MEASUREMENT),
        live=state,
    )


def _kind_of(state: State) -> Kind:
    """Return what the state of an entity means."""
    if state.domain in OCCURRENCE_DOMAINS or (
        state.domain in PICTURE_DOMAINS and dt_util.parse_datetime(state.state)
    ):
        return Kind.OCCURRENCE
    if state.domain in NUMBER_DOMAINS or (
        state.domain == "sensor"
        and (
            EntityStateAttribute.UNIT_OF_MEASUREMENT in state.attributes
            or "state_class" in state.attributes
        )
    ):
        return Kind.NUMBER
    return Kind.STATE


@callback
def _area_of(hass: HomeAssistant, entry: er.RegistryEntry | None) -> str | None:
    """Return the ID of the area of an entity or of its device."""
    if entry is None:
        return None
    if entry.area_id is not None:
        return entry.area_id
    if entry.device_id is None:
        return None
    device = dr.async_get(hass).async_get(entry.device_id)
    return dr.async_get_effective_area_id(hass, device) if device else None


@callback
def _find_areas(hass: HomeAssistant, name: str) -> set[str]:
    """Return the IDs of the areas with a name or on a floor with it."""
    areas = ar.async_get(hass).async_list_areas()
    places = [(area.id, (area.id, area.name, *area.aliases)) for area in areas]
    for floor in fr.async_get(hass).async_list_floors():
        names = (floor.floor_id, floor.name, *floor.aliases)
        places += [
            (area.id, names) for area in areas if area.floor_id == floor.floor_id
        ]
    wanted = simplify(name).strip()
    words = WORD.findall(wanted)
    return {
        area_id
        for area_id, names in places
        if any(simplify(other).strip() == wanted for other in names)
    } or {
        area_id
        for area_id, names in places
        if any(_contains(simplify(other), wanted, words) for other in names)
    }


def _find_name(targets: Sequence[Target], name: str) -> list[Target]:
    """Return the targets with a name, or else those with similar words in it."""
    wanted = simplify(name).strip()
    exact = [
        target
        for target in targets
        if any(simplify(other).strip() == wanted for other in target.names)
    ]
    if exact:
        return exact
    words = WORD.findall(wanted)
    return [
        target
        for target in targets
        if any(_contains(simplify(other), wanted, words) for other in target.names)
    ]


def _contains(text: str, wanted: str, words: list[str]) -> bool:
    """Return whether a text contains the wanted one or all its words."""
    if wanted in text and (len(wanted) >= MIN_PART_LENGTH or not wanted.isascii()):
        return True
    others = WORD.findall(text)
    return bool(words) and all(
        any(_is_similar(word, other) for other in others) for word in words
    )


def _is_similar(word: str, other: str) -> bool:
    """Return whether two words differ only in their endings."""
    if word == other:
        return True
    common = 0
    for first, second in zip(word, other, strict=False):
        if first != second:
            break
        common += 1
    longest = max(len(word), len(other))
    ending = longest - common
    return common >= MIN_COMMON_BEGINNING and ending <= min(
        MAX_DIFFERENT_ENDING, common - 1
    )
