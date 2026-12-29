"""Turn kept MusicBrainz answers into links: who plays what, who wrote what, who was in which band.

Nothing here asks the network. The functions read an answer as MusicBrainz gave it
and add entities and relationships to a `GraphData`.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from typing import Any

from ..text import is_latin, text_or_none, turned_sort_name
from .graph_db import GraphData, NameRank, entity_id, make_relationship
from .models import (
    BaseEntity,
    EntityFactory,
    EntityType,
    Genre,
    RelationshipType,
)
from .wikidata import is_mbid

ORIGIN = "musicbrainz"
VARIOUS_ARTISTS = "89ad4ac3-39f7-470e-963a-56509c546377"

_RELEASE_INC = (
    "artist-credits+recordings+release-groups+genres+artist-rels+work-rels"
    "+recording-level-rels+work-level-rels"
)
_ARTIST_INC = "artist-rels+url-rels+genres"

# Words MusicBrainz puts beside a credit, which say how and not what.
_QUALIFIERS = frozenset(
    {
        "additional",
        "assistant",
        "associate",
        "co",
        "executive",
        "guest",
        "minor",
        "solo",
    }
)
# Credits that say what somebody played or sang.
_PERFORMANCE = frozenset({"instrument", "vocal", "performer", "performing orchestra"})
_ROLE_NAMES = {"recording": "recording engineer", "mix": "mixing"}
_ARTIST_LINKS = {
    "member of band": RelationshipType.MEMBER_OF,
    "teacher": RelationshipType.TAUGHT_BY,
    "collaboration": RelationshipType.COLLABORATED_WITH,
}


def release_path(mbid: str) -> str:
    return f"/ws/2/release/{mbid}?inc={_RELEASE_INC}&fmt=json"


def artist_path(mbid: str) -> str:
    return f"/ws/2/artist/{mbid}?inc={_ARTIST_INC}&fmt=json"


def parse_date(value: str | None) -> datetime | None:
    """Read a MusicBrainz date, which may be only a year or a month."""
    return _date(value or "")


@lru_cache(maxsize=1 << 14)
def _date(value: str) -> datetime | None:
    for pattern in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            return datetime.strptime(value, pattern)
        except ValueError:
            continue
    return None


def credited_artists(answer: dict[str, Any]) -> list[tuple[str, set[str]]]:
    """The artists a release is credited to, each with the names used for them."""
    found = []
    for credit in answer.get("artist-credit") or []:
        artist = credit.get("artist") or {}
        if artist.get("id"):
            names = {n for n in (artist.get("name"), credit.get("name")) if n}
            found.append((artist["id"], names))
    return found


def has_credits(answer: dict[str, Any]) -> bool:
    """Whether MusicBrainz names anybody beyond the artist on the cover."""
    return any(
        relation.get("artist") and not _nobody(relation["artist"])
        for relations in _all_relations(answer)
        for relation in relations
    )


def _all_relations(answer: dict[str, Any]) -> list[list[dict[str, Any]]]:
    found = [answer.get("relations") or []]
    for _, recording in tracks_of(answer):
        relations = recording.get("relations") or []
        found.append(relations)
        found += [(r.get("work") or {}).get("relations") or [] for r in relations]
    return found


def tracks_of(answer: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every track as (`disc.track`, recording), in playing order.

    A hidden track before the first one and the data tracks after the last count too.
    """
    found = []
    for medium in answer.get("media") or []:
        listed = [
            medium.get("pregap"),
            *(medium.get("tracks") or []),
            *(medium.get("data-tracks") or []),
        ]
        found += [
            (
                f"{medium.get('position', 1)}.{track.get('position', 0)}",
                track.get("recording") or {},
            )
            for track in listed
            if track
        ]
    return found


def _roles(relation: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """The roles a credit gives, its qualifiers, and what else it says."""
    kind, attributes = relation.get("type") or "", relation.get("attributes") or []
    qualifiers = sorted(a for a in attributes if a in _QUALIFIERS)
    named = sorted(a for a in attributes if a not in _QUALIFIERS)
    if kind == "instrument":
        return named or ["instrument"], qualifiers, []
    if kind == "vocal":
        return named or ["vocals"], qualifiers, []
    return [_ROLE_NAMES.get(kind, kind)], qualifiers, named


def _nobody(found: dict[str, Any]) -> bool:
    """Whether MusicBrainz means nobody in particular: Various Artists, [unknown]…

    Real bands have names in brackets too, so the name alone does not tell.
    """
    name = found.get("name") or ""
    return found.get("id") == VARIOUS_ARTISTS or (
        found.get("type") == "Other" and name.startswith("[") and name.endswith("]")
    )


def _artist(
    found: dict[str, Any] | None, data: GraphData, known_as: str | None = None
) -> str | None:
    """Add the artist of a credit and return its identity, except for nobody in particular.

    `known_as` is the ID the artist was asked under, when MusicBrainz answers with another.
    """
    found = found or {}
    mbid, name = known_as or found.get("id"), found.get("name")
    if not mbid or not name or _nobody(found):
        return None
    identity = entity_id(EntityType.ARTIST, name, mbid)
    if identity not in data.entities:
        data.add_entity(
            EntityFactory.create_artist(
                name,
                id=identity,
                mbid=mbid,
                sort_name=found.get("sort-name") or "",
                disambiguation=found.get("disambiguation") or "",
                artist_type=found.get("type") or "Person",
            )
        )
    if is_latin(name):
        data.name(identity, name, NameRank.REFERENCE)
    else:
        # A name the owner may not read: the sort name is its Latin form.
        data.name(identity, name, NameRank.ALSO)
        said = turned_sort_name(found.get("sort-name") or "")
        if said and is_latin(said):
            data.name(identity, said, NameRank.DERIVED)
    return identity


def _genres(
    answer: dict[str, Any], source: str, reference: str, data: GraphData
) -> None:
    genres = answer.get("genres")
    for genre in genres if isinstance(genres, list) else ():
        # What is not what it should be is passed over: the rest of the answer counts.
        name = text_or_none(genre.get("name")) if isinstance(genre, dict) else None
        count = genre.get("count") if name else 0
        if name and not (isinstance(count, int) and count <= 0):
            target = entity_id(EntityType.GENRE, name)
            if target not in data.entities:
                data.add_entity(
                    Genre(id=target, entity_type=EntityType.GENRE, name=name)
                )
            data.link(
                make_relationship(
                    source, target, RelationshipType.HAS_GENRE, ORIGIN, reference
                )
            )


class _Credits:
    """Tracks, qualifiers and details gathered for each (person or work, role)."""

    def __init__(self) -> None:
        self.tracks: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.qualifiers: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(
            lambda: defaultdict(set)
        )
        self.details: dict[tuple[str, str], set[str]] = defaultdict(set)

    def add(
        self,
        target: str,
        role: str,
        tracks: list[str],
        qualifiers: list[str],
        details: list[str] | None = None,
    ) -> None:
        key = (target, role)
        self.tracks[key].update(tracks)
        for qualifier in qualifiers:
            self.qualifiers[key][qualifier].update(tracks)
        self.details[key].update(details or [])

    def attributes(self, key: tuple[str, str]) -> dict[str, Any]:
        found: dict[str, Any] = {"tracks": sorted(self.tracks[key], key=_position)}
        if self.details.get(key):
            found["details"] = sorted(self.details[key])
        if self.qualifiers.get(key):
            # A qualifier names its tracks: "guest" on one track is not "guest" on all.
            found["qualifiers"] = {
                name: sorted(tracks, key=_position)
                for name, tracks in sorted(self.qualifiers[key].items())
            }
        return found


@lru_cache(maxsize=1 << 12)
def _position(track: str) -> tuple[int, ...]:
    return tuple(int(part) if part.isdigit() else 0 for part in track.split("."))


def release_graph(asked: str, answer: dict[str, Any], data: GraphData) -> None:
    """Add what MusicBrainz says about a release to the album known under the ID `asked`.

    MusicBrainz may answer with another ID when it merged two releases: the links
    stay on the album the owner has.
    """
    reference = answer.get("id") or asked
    title = answer.get("title") or asked
    credit = answer.get("artist-credit") or []
    album = data.add_entity(
        EntityFactory.create_album(
            title,
            id=entity_id(EntityType.ALBUM, title, asked),
            mbid=asked,
            artist_credit="".join(
                f"{c.get('name') or ''}{c.get('joinphrase') or ''}" for c in credit
            ),
            release_date=parse_date(answer.get("date")),
        )
    )
    tracks = tracks_of(answer)
    for found in credit:
        artist = _artist(found.get("artist"), data)
        if artist:
            link = make_relationship(
                album, artist, RelationshipType.PERFORMED_BY, ORIGIN, reference
            )
            # Every track of the release: a credit can then be told from a whole album.
            link.attributes = {"tracks": [position for position, _ in tracks]}
            data.link(link)
    group = answer.get("release-group")
    if isinstance(group, dict):
        _genres(group, album, reference, data)
        _edition(group, album, reference, data)
    _genres(answer, album, reference, data)

    people, works = _Credits(), _Credits()
    performed: dict[tuple[str, str], set[str]] = defaultdict(set)
    for position, recording in tracks:
        for relation in recording.get("relations") or []:
            if relation.get("work") and relation.get("type") == "performance":
                work = _work(relation["work"], data)
                if work:
                    qualifiers = sorted(relation.get("attributes") or [])
                    works.add(work, "", [position], qualifiers)
                continue
            person = _artist(relation.get("artist"), data)
            if person:
                performed[person, relation.get("type") or ""].add(position)
                roles, qualifiers, details = _roles(relation)
                for role in roles:
                    people.add(person, role, [position], qualifiers, details)
    everything = [position for position, _ in tracks]
    for relation in answer.get("relations") or []:
        person = _artist(relation.get("artist"), data)
        kind = relation.get("type") or ""
        # "membranophone" on the release says less than "drums" on each track, but only
        # when every track carries a credit of the same kind for that person.
        if person and not (
            kind in _PERFORMANCE
            and everything
            and performed[person, kind].issuperset(everything)
        ):
            roles, qualifiers, details = _roles(relation)
            for role in roles:
                people.add(person, role, everything, qualifiers, details)

    for credits, kind in (
        (people, RelationshipType.CONTRIBUTOR),
        (works, RelationshipType.INCLUDES_WORK),
    ):
        for target, role in credits.tracks:
            link = make_relationship(album, target, kind, ORIGIN, reference, role)
            link.attributes = credits.attributes((target, role))
            data.link(link)


def _edition(
    group: dict[str, Any], album: str, reference: str, data: GraphData
) -> None:
    """Link an album to its release group, unless the group has no usable ID or title."""
    mbid, title = group.get("id"), text_or_none(group.get("title"))
    if not title or not isinstance(mbid, str) or not is_mbid(mbid):
        return
    said = {
        "first_release_date": text_or_none(group.get("first-release-date")),
        "primary_type": text_or_none(group.get("primary-type")),
    }
    types = group.get("secondary-types")
    if not isinstance(types, list) or not all(map(text_or_none, types)):
        types = []
    target = data.add_entity(
        BaseEntity(
            id=entity_id(EntityType.RELEASE_GROUP, title, mbid),
            entity_type=EntityType.RELEASE_GROUP,
            name=title,
            mbid=mbid,
            metadata={
                **{key: value for key, value in said.items() if value},
                "secondary_types": types,
            },
        )
    )
    data.link(
        make_relationship(album, target, RelationshipType.EDITION_OF, ORIGIN, reference)
    )


def _work(found: dict[str, Any], data: GraphData) -> str | None:
    """Add a tune and its writers, once for all the albums that play it."""
    mbid, title = found.get("id"), found.get("title")
    if not mbid or not title:
        return None
    work = entity_id(EntityType.WORK, title, mbid)
    if work not in data.entities:
        data.add_entity(
            BaseEntity(id=work, entity_type=EntityType.WORK, name=title, mbid=mbid)
        )
    for relation in found.get("relations") or []:
        writer = _artist(relation.get("artist"), data)
        if writer:
            roles, qualifiers, details = _roles(relation)
            for role in roles:
                link = make_relationship(
                    work, writer, RelationshipType.CONTRIBUTOR, ORIGIN, mbid, role
                )
                # A tune has no tracks to hang a qualifier on.
                if qualifiers or details:
                    link.attributes = {"details": sorted({*qualifiers, *details})}
                data.link(link)
    return work


def artist_graph(asked: str, answer: dict[str, Any], data: GraphData) -> None:
    """Add what MusicBrainz says about the artist known under the ID `asked`.

    Bands, teachers, relatives, genres. MusicBrainz may answer with another ID when it
    merged two artists: the links stay on the artist the owner has.
    """
    me = _artist(answer, data, asked)
    if not me:
        return
    reference = answer.get("id") or asked
    life = answer.get("life-span") or {}
    wikidata = next(
        (
            (r.get("url") or {}).get("resource", "").rsplit("/", 1)[-1]
            for r in answer.get("relations") or []
            if r.get("type") == "wikidata"
        ),
        None,
    )
    known = data.entities[me]
    # What was asked about the artist replaces what a credit said in passing.
    data.described.add(me)
    data.entities[me] = EntityFactory.create_artist(
        known.name,
        id=me,
        mbid=known.mbid,
        sort_name=answer.get("sort-name") or "",
        disambiguation=answer.get("disambiguation") or "",
        artist_type=answer.get("type") or "Person",
        gender=answer.get("gender"),
        country=answer.get("country"),
        begin_date=parse_date(life.get("begin")),
        end_date=parse_date(life.get("end")),
        ended=bool(life.get("ended")),
        metadata={
            key: value
            for key, value in (
                ("wikidata", wikidata),
                ("begin_area", (answer.get("begin-area") or {}).get("name")),
            )
            if value
        },
    )
    _genres(answer, me, reference, data)

    periods: dict[tuple[str, str, str], set[tuple[str | None, str | None]]] = (
        defaultdict(set)
    )
    details: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    ids: dict[str, str] = {me: reference}
    for relation in answer.get("relations") or []:
        other = _artist(relation.get("artist"), data)
        kind = relation.get("type")
        if not other or not kind:
            continue
        ids[other] = relation["artist"]["id"]
        # MusicBrainz orders the two ends; the answer may show the link from either one.
        first, second = (
            (me, other) if relation.get("direction") != "backward" else (other, me)
        )
        key = (kind, first, second)
        details[key].update(relation.get("attributes") or [])
        spans = periods[key]  # the link exists even when no date is known
        if relation.get("begin") or relation.get("end"):
            spans.add((relation.get("begin"), relation.get("end")))

    for (kind, first, second), spans in periods.items():
        relationship = _ARTIST_LINKS.get(kind, RelationshipType.RELATED_TO)
        source, target = first, second
        if relationship is RelationshipType.TAUGHT_BY:
            source, target = second, first
        role = kind if relationship is RelationshipType.RELATED_TO else ""
        link = make_relationship(source, target, relationship, ORIGIN, ids[first], role)
        dated = sorted(spans, key=lambda s: (s[0] or "", s[1] or ""))
        if dated:
            link.attributes["periods"] = [list(span) for span in dated]
            begins = [d for d in (parse_date(b) for b, _ in dated) if d]
            ends = [parse_date(e) for _, e in dated]
            link.begin_date = min(begins) if begins else None
            link.end_date = max(e for e in ends if e) if all(ends) else None
        if details[kind, first, second]:
            link.attributes["details"] = sorted(details[kind, first, second])
        data.link(link)
