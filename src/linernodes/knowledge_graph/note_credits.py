"""Who is on each record, written into its album note from what MusicBrainz says.

One block per note, made the same way at every run. A name is a link only where
a link leads somewhere: to a note, or to another album.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..backend.database.database import LinerDatabase
from ..text import normalize_name
from .graph_db import NameRank, in_collection
from .note_writing import (
    CANNOT_BE_WRITTEN,
    EDITED,
    UNREADABLE,
    can_be_shown,
    file_name,
    known_block,
    link_to,
    updated_note,
    write_notes,
)
from .notes import (
    CONTRIBUTORS,
    Note,
    NoteError,
    ObsidianNotes,
    album_identity,
    is_utf8,
)

BLOCK = "credits"
SOURCES = "musicbrainz"
ORIGIN = "musicbrainz"
HEADING = "# notes"  # the owner's own words come after the credits
NO_CREDITS = "no credits any more, block left as it is"

# Roles as MusicBrainz words them. Whatever is in neither list is music: instruments,
# voices, conducting, arranging.
PRODUCTION = (
    "producer",
    "engineer",
    "recording engineer",
    "mixing",
    "mastering",
    "remixer",
    "editor",
    "programming",
    "sound",
    "balance",
    "audio",
    "compiler",
    "mix-DJ",
    "transfer",
    "lacquer cut",
    "instrument technician",
    "production coordinator",
)
LEFT_OUT = frozenset(
    {
        "art direction",
        "artwork",
        "booking",
        "booklet editor",
        "copyright",
        "creative direction",
        "design",
        "design/illustration",
        "graphic design",
        "illustration",
        "legal representation",
        "liner notes",
        "misc",
        "phonographic copyright",
        "photography",
        "publishing",
        "samples from artist",
        "translator",
        "travel",
        "video director",
    }
)
TIES = ("member_of", "taught_by", "influenced_by")  # whatever says so
WRITERS = frozenset({"composer", "writer", "lyricist", "librettist"})
_LINK = re.compile(r"\[\[([^\]|#]+)")


@dataclass(frozen=True)
class Change:
    note: Note
    place: str  # the note, from the notes folder
    block: str
    text: str  # the whole note once written
    new: bool


@dataclass
class CreditsPlan:
    changes: list[Change] = field(default_factory=list)
    same: int = 0
    skipped: dict[str, list[str]] = field(default_factory=dict)
    blocks: dict[str, str] = field(default_factory=dict)  # every note with credits


@dataclass(frozen=True)
class Credit:
    person: str
    role: str
    tracks: tuple[str, ...]
    qualifiers: tuple[str, ...]  # those that hold for every track of the role


class CreditsGraph:
    """What the graph says about the credits, read once.

    What is only heard is left out, unless `heard` asks for everything.
    """

    def __init__(self, library: LinerDatabase, heard: bool = False) -> None:
        self.names: dict[str, str] = {}
        self.known: dict[str, set[str]] = defaultdict(set)
        self.listing: dict[str, set[str]] = defaultdict(set)  # album -> all its tracks
        self.credits: dict[str, list[Credit]] = defaultdict(list)
        self.tunes: dict[str, dict[str, tuple[str, ...]]] = defaultdict(dict)
        self.writers: dict[str, set[str]] = defaultdict(set)
        self.artists: dict[str, set[str]] = defaultdict(set)
        self.owned_artists: set[str] = set()
        self.people: set[str] = set()  # every artist, bands included
        self.mbids: dict[str, str] = {}
        # (kind, read backwards) -> artist -> artists
        self.ties: dict[tuple[str, bool], dict[str, set[str]]] = {
            (kind, back): defaultdict(set) for kind in TIES for back in (False, True)
        }
        with library.connection() as conn:
            collection = in_collection(conn)
            for row in conn.execute("SELECT id, entity_type, name, mbid FROM entities"):
                if not heard and row["id"] not in collection:
                    continue
                self.names[row["id"]] = plain(row["name"])
                self.known[row["id"]].add(row["name"])
                if row["entity_type"] in ("artist", "person"):
                    self.people.add(row["id"])
                    if row["mbid"]:
                        self.mbids[row["id"]] = row["mbid"].lower()
            # Usual names only: how one record credited somebody may be a wrong tag.
            for row in conn.execute(
                "SELECT entity_id, name, origin FROM entity_names WHERE rank < ?",
                (int(NameRank.ALSO),),
            ):
                if heard or (
                    row["entity_id"] in collection
                    and tuple(row) not in collection.heard_names
                ):
                    self.known[row["entity_id"]].add(row["name"])
            rows = conn.execute(
                "SELECT source_id, target_id, relationship_type, role, origin, attributes, id "
                "FROM relationships WHERE relationship_type IN "
                "('contributor', 'includes_work', 'performed_by', "
                "'member_of', 'taught_by', 'influenced_by')"
            ).fetchall()
        for row in rows:
            if not heard and row["id"] in collection.heard_links:
                continue
            source, target, kind = row["source_id"], row["target_id"], row[2]
            if kind == "performed_by":
                self.artists[source].add(target)
                if row["origin"] == "beets":
                    self.owned_artists.add(target)
                elif row["origin"] == ORIGIN:
                    self.listing[source].update(_tracks(row["attributes"]))
            elif kind in TIES:
                self.ties[kind, False][source].add(target)
                self.ties[kind, True][target].add(source)
            elif row["origin"] != ORIGIN:
                continue
            elif kind == "includes_work":
                self.tunes[source][target] = _tracks(row["attributes"])
            elif source.startswith("work:"):
                if row["role"] in WRITERS:
                    self.writers[source].add(target)
            else:
                self.credits[source].append(_credit(target, row))

    def played(self, album: str) -> list[Credit]:
        return [c for c in self.credits.get(album, ()) if _is_music(c.role)]

    def written_by(self, album: str) -> Counter[str]:
        """Who wrote the tunes of an album, with how many of them."""
        found: Counter[str] = Counter()
        for tune in self.tunes.get(album, ()):
            found.update(self.writers.get(tune, ()))
        # A writer credited on the record itself, without saying for which tune.
        for credit in self.credits.get(album, ()):
            if credit.role in WRITERS and credit.person not in found:
                found[credit.person] = 0
        return found


def _tracks(attributes: str) -> tuple[str, ...]:
    return _tracks_and_qualifiers(attributes)[0]


# Most links of a record say one of a few things: "on every track", for instance.
@lru_cache(maxsize=1 << 14)
def _tracks_and_qualifiers(stored: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The tracks of a link, and the qualifiers that hold for every one of them."""
    attributes = json.loads(stored)
    tracks = tuple(str(track) for track in attributes.get("tracks") or [])
    qualifiers = attributes.get("qualifiers") or {}
    whole = tuple(
        name for name in sorted(qualifiers) if set(qualifiers[name]) >= set(tracks)
    )
    return tracks, whole


def _credit(person: str, row: Any) -> Credit:
    return Credit(
        person, plain(row["role"]), *_tracks_and_qualifiers(row["attributes"])
    )


@lru_cache(maxsize=1 << 16)
def plain(text: str) -> str:
    """Text from outside, safe on one line of a note: no line break, no comment or link mark."""
    text = " ".join(text.split())
    for mark, harmless in (("%%", "% %"), ("[[", "[ ["), ("]]", "] ]")):
        while mark in text:
            text = text.replace(mark, harmless)
    return text


def _is_music(role: str) -> bool:
    return role not in PRODUCTION and role not in LEFT_OUT and role not in WRITERS


@lru_cache(maxsize=1 << 12)
def _position(track: str) -> tuple[int, ...]:
    return tuple(int(part) if part.isdigit() else 0 for part in track.split("."))


class Links:
    """Which names are links, and where each one goes."""

    def __init__(
        self,
        graph: CreditsGraph,
        albums: set[str],
        notes: list[Note],
        reserved: set[str],
    ) -> None:
        self.graph = graph
        self.on: dict[str, set[str]] = defaultdict(set)  # person -> noted albums
        self.shared: dict[str, set[str]] = defaultdict(set)  # tune -> noted albums
        for album in albums:
            people = {c.person for c in graph.played(album)}
            people |= set(graph.written_by(album)) | graph.artists.get(album, set())
            for person in people:
                self.on[person].add(album)
            for tune in graph.tunes.get(album, ()):
                self.shared[tune].add(album)
        stems = {n.path.stem.casefold() for n in notes if n.kind != "person"}
        self.targets, self.refused = self._people(notes, reserved | stems)
        # A tune must not be mistaken for anything the owner's notes name or link.
        taken = {normalize_name(target) for target in self.targets.values()}
        taken |= {normalize_name(name) for name in reserved}
        for note in notes:
            taken.add(normalize_name(note.path.stem))
            taken.update(normalize_name(text) for text in _LINK.findall(note.own_text))
        shared = sorted(tune for tune, found in self.shared.items() if len(found) > 1)
        titles = Counter(
            normalize_name(file_name(graph.names[tune])) for tune in shared
        )
        self.tunes = {
            tune: file_name(graph.names[tune])
            for tune in shared
            if titles[key := normalize_name(file_name(graph.names[tune]))] == 1
            and key not in taken
        }

    def _people(
        self, notes: list[Note], reserved: set[str]
    ) -> tuple[dict[str, str], dict[str, str]]:
        """Where the link of each person goes, and why some names get none."""
        graph = self.graph
        # What the owner already links, under every spelling of it.
        written: dict[str, Counter[str]] = defaultdict(Counter)
        for note in notes:
            texts = (
                [name for name in (note.path.stem,) if is_utf8(name)]
                if note.kind == "person"
                else [n for key in ("artist", *CONTRIBUTORS) for n in note.links(key)]
            )
            for text in texts:
                written[normalize_name(text)][text] += 1
        wanted: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for person in sorted(self.on):
            owners: Counter[str] = Counter()
            for name in graph.known[person]:
                owners.update(written.get(normalize_name(name), ()))
            leads = person in graph.owned_artists or len(self.on[person]) > 1
            if not (owners or leads):
                continue
            # A name the owner already links is where the link goes: one artist, one note.
            target = min(
                owners or [file_name(graph.names[person])],
                key=lambda text: (-owners[text], text),
            )
            wanted[normalize_name(target)].append((person, target))
        targets: dict[str, str] = {}
        refused: dict[str, str] = {}
        for found in wanted.values():
            found.sort(key=lambda item: (-len(self.on[item[0]]), item[0]))
            person, target = found[0]
            name = graph.names[person]
            if target.casefold() in reserved:
                refused[name] = "another note bears this name"
                continue
            if len(found) > 1:
                refused[name] = f"{len(found)} artists"
                # As many albums each: a link would say they are one person.
                if len(self.on[person]) == len(self.on[found[1][0]]):
                    continue
            targets[person] = target
        return targets, refused

    def place(self, person: str) -> str | None:
        """Where the credits link a person, or None when they write a plain name."""
        if not can_be_shown(self.graph.names[person]):
            return None
        return self.targets.get(person)

    def person(self, person: str) -> str:
        name, target = self.graph.names[person], self.place(person)
        return name if target is None else link_to(target, name)

    def tune(self, tune: str) -> str | None:
        """How a tune played on several albums is written, or None when it is on one only."""
        if len(self.shared.get(tune, ())) < 2:
            return None
        name, target = self.graph.names[tune], self.tunes.get(tune)
        if target is None or not can_be_shown(name):
            return name
        return link_to(target, name)


def label(credit: Credit) -> str:
    role = credit.role
    for qualifier in reversed(credit.qualifiers):
        role = f"co-{role}" if qualifier == "co" else f"{qualifier} {role}"
    return role


def by_weight(credits: Iterable[Credit]) -> list[Credit]:
    """The roles of one person on an album, the one on the most tracks first."""
    return sorted(credits, key=lambda c: (-len(c.tracks), c.role))


def credits_text(album: str, graph: CreditsGraph, links: Links) -> str | None:
    """The credits of an album as they are written in its note, or None without any."""
    credited = {t for c in graph.credits.get(album, ()) for t in c.tracks}
    credited |= {t for found in graph.tunes.get(album, {}).values() for t in found}
    # The album's own track list, or what is credited when MusicBrainz named no artist.
    everything = graph.listing.get(album) or credited
    discs = {track.split(".")[0] for track in everything | credited}

    def where(tracks: tuple[str, ...]) -> str:
        if not tracks or set(tracks) >= everything:
            return ""
        return f" ({_ranges(tracks, len(discs) > 1)})"

    main = graph.artists.get(album, set())
    players: dict[str, list[Credit]] = defaultdict(list)
    for credit in graph.played(album):
        players[credit.person].append(credit)

    def presence(person: str) -> tuple[bool, int, str, str]:
        tracks = {t for c in players[person] for t in c.tracks}
        return person not in main, -len(tracks), graph.names[person], person

    lines = []
    for person in sorted(players, key=presence):
        roles = by_weight(players[person])
        said = ", ".join(f"{label(c)}{where(c.tracks)}" for c in roles)
        lines.append(f"- {links.person(person)}: {said}")

    sentences = []
    writers = graph.written_by(album)
    if writers:
        order = sorted(writers, key=lambda p: (-writers[p], graph.names[p], p))
        sentences.append(sentence(f"Written by {', '.join(map(links.person, order))}"))
    made: dict[tuple[int, bool, str], set[str]] = defaultdict(set)
    for credit in graph.credits.get(album, ()):
        if credit.role in PRODUCTION:
            key = (
                PRODUCTION.index(credit.role),
                bool(credit.qualifiers),
                label(credit),
            )
            made[key].add(graph.names[credit.person])
    if made:
        sentences.append(
            " ".join(
                sentence(
                    f"{key[2][0].upper()}{key[2][1:]}: {', '.join(sorted(made[key]))}"
                )
                for key in sorted(made)
            )
        )
    tunes = graph.tunes.get(album, {})
    shared = [
        said
        for tune in sorted(
            tunes, key=lambda t: (min(map(_position, tunes[t]), default=()), t)
        )
        if (said := links.tune(tune))
    ]
    if shared:
        sentences.append(
            sentence(
                f"Also played on other albums here: {', '.join(dict.fromkeys(shared))}"
            )
        )
    if not lines and not sentences:
        return None
    return "\n".join(
        ["# credits", "", *lines, *([""] if lines and sentences else []), *sentences]
    )


def sentence(text: str) -> str:
    """End with one full stop, also after a name, linked or not, that ends with its own."""
    return text if text.endswith((".", ".]]")) else f"{text}."


def _ranges(tracks: tuple[str, ...], several_discs: bool) -> str:
    """Track numbers gathered: 1–3, 5. With several discs, each number names its disc."""
    found: list[list[tuple[int, ...]]] = []
    for position in sorted(set(map(_position, tracks))):
        last = found[-1][-1] if found else None
        if last and position[:-1] == last[:-1] and position[-1] == last[-1] + 1:
            found[-1].append(position)
        else:
            found.append([position])

    def said(position: tuple[int, ...]) -> str:
        return ".".join(map(str, position if several_discs else position[-1:]))

    return ", ".join(
        said(run[0]) if len(run) == 1 else f"{said(run[0])}–{said(run[-1])}"
        for run in found
    )


@dataclass(frozen=True)
class Collection:
    """The notes and the graph, read together."""

    notes: list[Note]
    albums: dict[Path, str]  # readable album note -> the album it stands for
    graph: CreditsGraph
    links: Links


def read_collection(vault: ObsidianNotes, library: LinerDatabase) -> Collection:
    notes = vault.read_all()
    readable = [n for n in notes if n.kind == "album" and not n.problem]
    matched = vault.match_albums(readable, library)
    albums = {n.path: album_identity(n, matched.get(n.path)) for n in readable}
    graph = CreditsGraph(library)
    reserved = {name.casefold().removesuffix(".md") for name in vault.names_outside()}
    links = Links(graph, set(albums.values()), notes, reserved)
    return Collection(notes, albums, graph, links)


class NoteCredits:
    """Plans and writes the credits block of the album notes."""

    def __init__(self, notes: ObsidianNotes, library: LinerDatabase) -> None:
        self.notes = notes
        self.library = library

    def plan(self, only: str = "", *, found: Collection | None = None) -> CreditsPlan:
        """What would be written, in the notes whose name contains `only`. Nothing is written.

        `found` is what `read_collection` just returned, to not read it all again.
        """
        found = found or read_collection(self.notes, self.library)
        albums = found.albums
        plan = CreditsPlan()
        skipped: dict[str, list[str]] = defaultdict(list)
        for note in found.notes:
            place = self.notes.place(note.path)
            if only.casefold() not in note.path.stem.casefold():
                continue
            if note.problem:
                if note.kind in ("album", ""):
                    skipped[UNREADABLE].append(f"{place}: {note.problem}")
                continue
            if note.path not in albums:
                continue
            block = credits_text(albums[note.path], found.graph, found.links)
            known = known_block(note, BLOCK)
            if known and known.edited_by_human:
                skipped[EDITED].append(place)
            elif block is None:
                if known:
                    skipped[NO_CREDITS].append(place)
            else:
                plan.blocks[place] = block
                try:
                    text = updated_note(note, BLOCK, SOURCES, block, before=HEADING)
                except NoteError as error:
                    skipped[CANNOT_BE_WRITTEN].append(f"{place}: {error}")
                    continue
                if text is None:
                    plan.same += 1
                else:
                    plan.changes.append(Change(note, place, block, text, known is None))
        plan.skipped = dict(skipped)
        return plan

    def apply(self, plan: CreditsPlan) -> int:
        """Write the planned notes, each only if it is still as it was read."""
        planned = ((c, c.note.path, c.text, c.note.content) for c in plan.changes)
        return len(write_notes(planned, plan.skipped))

    def names_without_link(self) -> list[str]:
        """Names that are no link, or a link for one artist only, because several things bear them."""
        links = read_collection(self.notes, self.library).links
        return sorted(f"{name} ({why})" for name, why in links.refused.items())
