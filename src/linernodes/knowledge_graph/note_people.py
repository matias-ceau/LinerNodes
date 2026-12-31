"""Where a person is in the collection and who they are tied to, written into their note.

One block per people note, made the same way at every run from what the graph
already says. An artist on enough noted albums can get a note of their own.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..backend.database.database import LinerDatabase
from ..text import normalize_name, same_name_key
from .note_credits import (
    Collection,
    by_weight,
    label,
    plain,
    read_collection,
    sentence,
)
from .note_writing import (
    CANNOT_BE_WRITTEN,
    EDITED,
    NOT_WRITTEN,
    UNREADABLE,
    can_be_linked,
    can_be_shown,
    fits_every_device,
    known_block,
    link_to,
    updated_note,
    write_notes,
)
from .notes import (
    FOLDERS,
    Note,
    NoteError,
    ObsidianNotes,
    parse_note,
    well_formed_mbid,
    with_ai_block,
)

BLOCK = "collection"
SOURCES = "musicbrainz,wikidata"
SEVERAL_ARTISTS = "several artists bear this name"
UNCLEAR_ID = "unclear mb_artistid"
NOTHING_TO_SAY = "nothing to say any more, block left as it is"

# Each kind of tie, whether it is read backwards, and how its sentence starts.
_SENTENCES = (
    ("member_of", False, "Member of"),
    ("member_of", True, "Members:"),
    ("taught_by", False, "Taught by"),
    ("taught_by", True, "Taught"),
    ("influenced_by", False, "Influenced by"),
    ("influenced_by", True, "Influenced"),
)
_YEAR = re.compile(r"(?!0000|1000)[0-9]{4}")  # both are written for an unknown year


@dataclass(frozen=True)
class PersonChange:
    place: str  # the note, from the notes folder
    block: str
    text: str  # the whole note once written
    new: bool  # the note had no such block
    created: bool  # the note itself does not exist yet


@dataclass
class PeoplePlan:
    changes: list[PersonChange] = field(default_factory=list)
    same: int = 0
    skipped: dict[str, list[str]] = field(default_factory=dict)
    blocks: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Kept with the plan: a later reading must not vouch for an older plan.
        self.read: dict[str, bytes] = {}  # what each note to update held
        self.done: list[PersonChange] = []  # what `apply` wrote


class _Owners:
    """Whose note each people note is: by its ID, else by its name alone.

    How many albums somebody is on never counts: a note must not pass from one artist
    to another because a record was added.
    """

    def __init__(self, found: Collection) -> None:
        graph = found.graph
        self.of: dict[Path, str] = {}
        self.several: set[Path] = set()  # notes more than one artist could own
        self.unclear: set[Path] = set()  # notes whose ID cannot be read
        self.notes: dict[str, list[Note]] = defaultdict(list)
        self.bearers: dict[str, set[str]] = defaultdict(set)  # name -> artists
        self._by_mbid: dict[str, str] = {}
        self._mbids = graph.mbids
        for person in sorted(graph.people):
            for name in graph.known[person]:
                self.bearers[normalize_name(name)].add(person)
            if mbid := graph.mbids.get(person):
                self._by_mbid.setdefault(mbid, person)
        for note in found.notes:
            if note.kind != "person":
                continue
            try:
                mbid = note.header_mbid("mb_artistid")
            except NoteError:
                self.unclear.add(note.path)
                continue
            if mbid:
                owner = self._by_mbid.get(mbid)
            else:
                bearers = self._called(note.path.stem)
                if len(bearers) > 1:
                    self.several.add(note.path)
                owner = next(iter(bearers)) if len(bearers) == 1 else None
            if owner is not None:
                self.of[note.path] = owner
                self.notes[owner].append(note)

    def _called(self, name: str) -> set[str]:
        """The artists of this name: those with an ID, or else those without."""
        bearers = self.bearers.get(normalize_name(name), set())
        identified = {
            self._by_mbid[self._mbids[person]]
            for person in bearers
            if person in self._mbids
        }
        return identified or bearers


class _Pages:
    """What the block of each artist says."""

    def __init__(self, found: Collection, owners: _Owners, taken: Counter[str]) -> None:
        self.graph, self.links = found.graph, found.links
        self.owners = owners
        self.taken = taken  # how many notes of the vault bear each name
        self.noted: dict[str, list[Note]] = defaultdict(list)  # album -> its notes
        for note in found.notes:
            if note.path in found.albums:
                self.noted[found.albums[note.path]].append(note)

    def text(self, person: str) -> str | None:
        """The block of an artist, or None when there is nothing to say."""
        albums = [
            (_album_order(note), self._album(note, album, person))
            for album in self.links.on.get(person, ())
            for note in self.noted[album]
        ]
        lines = [line for _, line in sorted(albums)]
        ties = [
            sentence(f"{start} {', '.join(names)}")
            for kind, back, start in _SENTENCES
            if (names := self._names(self.graph.ties[kind, back].get(person, set())))
        ]
        if not lines and not ties:
            return None
        text = "\n".join(
            [
                "# in the collection",
                "",
                *lines,
                *([""] if lines and ties else []),
                *ties,
            ]
        )
        # As it will be read back: the name of a file may hold rare line breaks.
        return "\n".join(text.strip().splitlines())

    def _album(self, note: Note, album: str, person: str) -> str:
        name, written = note.path.stem, note.header.get("title", "")
        title = plain(written)
        if not can_be_linked(name):
            line = f"- {title or plain(name)}"
        elif not title or name == written or not can_be_shown(title):
            line = f"- [[{name}]]"
        else:
            line = f"- {link_to(name, title)}"
        if year := _year(note):
            line += f" ({year})"
        played = [c for c in self.graph.played(album) if c.person == person]
        roles = [label(credit) for credit in by_weight(played)]
        if person in self.graph.written_by(album):
            roles.append("writer")
        return f"{line}: {', '.join(dict.fromkeys(roles))}" if roles else line

    def _names(self, people: set[str]) -> list[str]:
        """The artists of the collection among these, as they are written."""
        names = self.graph.names
        here = [
            person
            for person in people
            if person in self.links.on or person in self.graph.owned_artists
        ]
        here.sort(key=lambda p: (normalize_name(names[p]), names[p], p))
        return [self._name(person) for person in here]

    def _name(self, person: str) -> str:
        shown, notes = self.graph.names[person], self.owners.notes.get(person, [])
        if self.links.place(person) or len(notes) != 1 or not can_be_shown(shown):
            return self.links.person(person)
        name = notes[0].path.stem
        # Of two notes of one name, Obsidian could open either.
        if not can_be_linked(name) or self.taken[same_name_key(name)] > 1:
            return shown
        return link_to(name, shown)


class NotePeople:
    """Plans and writes the collection block of the people notes, and new people notes."""

    def __init__(self, notes: ObsidianNotes, library: LinerDatabase) -> None:
        self.notes = notes
        self.library = library

    def plan(
        self,
        only: str = "",
        create: bool = False,
        least: int = 5,
        *,
        found: Collection | None = None,
    ) -> PeoplePlan:
        """What would be written, in the notes whose name contains `only`. Nothing is written.

        With `create`, also the notes to add for artists on at least `least` noted albums.
        `found` is what `read_collection` just returned, to not read it all again.
        """
        found = found or read_collection(self.notes, self.library)
        owners = _Owners(found)
        taken = self.notes.names_taken()
        pages = _Pages(found, owners, taken)
        asked = same_name_key(only)
        plan = PeoplePlan()
        skipped: dict[str, list[str]] = defaultdict(list)
        blocks: dict[str, str] = {}
        for note in found.notes:
            relative = note.path.relative_to(self.notes.notes_dir)
            place = self.notes.place(note.path)
            if asked not in same_name_key(note.path.stem):
                continue
            if note.problem:
                # Unreadable album notes are reported with the credits.
                if relative.parts[0] == FOLDERS["person"] and note.kind != "album":
                    skipped[UNREADABLE].append(f"{place}: {note.problem}")
                continue
            if note.kind != "person":
                continue
            known = known_block(note, BLOCK)
            if known and known.edited_by_human:
                skipped[EDITED].append(place)
                continue
            if note.path in owners.unclear:
                skipped[UNCLEAR_ID].append(place)
                continue
            if note.path in owners.several:
                skipped[SEVERAL_ARTISTS].append(place)
                continue
            owner = owners.of.get(note.path)
            block = pages.text(owner) if owner else None
            if block is None:
                if known:
                    skipped[NOTHING_TO_SAY].append(place)
                continue
            try:
                text = updated_note(note, BLOCK, SOURCES, block)
            except NoteError as error:
                skipped[CANNOT_BE_WRITTEN].append(f"{place}: {error}")
                continue
            if text is None:
                plan.same += 1
            else:
                plan.changes.append(
                    PersonChange(place, block, text, known is None, False)
                )
                plan.read[place] = note.content
            blocks[place] = block
        for person, name in _to_create(found, owners, taken, least) if create else ():
            block = pages.text(person)
            if asked not in same_name_key(name) or block is None:
                continue
            place = f"{FOLDERS['person']}/{name}.md"
            try:
                text = new_person_note(found.graph.mbids[person], block)
            except NoteError as error:
                skipped[CANNOT_BE_WRITTEN].append(f"{place}: {error}")
                continue
            plan.changes.append(PersonChange(place, block, text, True, True))
            blocks[place] = block
        plan.changes.sort(key=lambda change: change.place)
        plan.blocks = dict(sorted(blocks.items()))
        plan.skipped = {why: sorted(places) for why, places in skipped.items()}
        return plan

    def apply(self, plan: PeoplePlan) -> int:
        """Write the planned notes, each only if it is still as it was read.

        The notes to create come last, once the names of the vault are read again.
        """
        folder = self.notes.notes_dir
        plan.done = write_notes(
            (
                (change, folder / change.place, change.text, plan.read[change.place])
                for change in plan.changes
                if not change.created
            ),
            plan.skipped,
        )
        created = [change for change in plan.changes if change.created]
        taken = self.notes.names_taken() if created else Counter()
        free = []
        for change in created:
            path = folder / change.place
            if taken[same_name_key(path.stem)]:
                plan.skipped.setdefault(NOT_WRITTEN, []).append(
                    f"{path.name} already exists"
                )
            else:
                free.append((change, path, change.text, None))
        plan.done += write_notes(free, plan.skipped)
        return len(plan.done)


def _to_create(
    found: Collection, owners: _Owners, taken: Counter[str], least: int
) -> list[tuple[str, str]]:
    """The artists who earn a note, with the name it would bear."""
    links = found.links
    earned = []
    for person, albums in links.on.items():
        name = links.place(person)
        if (
            name is None
            or len(albums) < least
            or not fits_every_device(name)
            or not well_formed_mbid(found.graph.mbids.get(person, ""))
            or owners.notes.get(person)
            or taken[same_name_key(name)]
        ):
            continue
        # With a note, the credits would see two artists behind the name.
        others = owners.bearers.get(normalize_name(name), set()) - {person}
        if others.isdisjoint(links.on):
            earned.append((person, name))
    return earned


def new_person_note(
    mbid: str, block: str, block_id: str = BLOCK, sources: str = SOURCES
) -> str:
    header = f"---\nntype: person\norigin: ai\nmb_artistid: {mbid}\n---\n"
    return with_ai_block(
        parse_note(Path("new.md"), header.encode()), block_id, sources, block
    )


def _year(note: Note) -> str:
    found = _YEAR.fullmatch(note.header.get("year", ""))
    return found[0] if found else ""


def _album_order(note: Note) -> tuple[bool, str, str, str, str, str, str]:
    """By year, then title, then name of the note. Without a year, last."""
    year, name = _year(note), note.path.stem
    title = plain(note.header.get("title", "")) or name
    return (
        not year,
        year,
        normalize_name(title),
        title,
        normalize_name(name),
        name,
        str(note.path),
    )
