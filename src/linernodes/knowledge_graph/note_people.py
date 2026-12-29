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
from ..text import normalize_name
from .note_credits import (
    BREAKS_A_LINK,
    Collection,
    by_weight,
    label,
    link_to,
    plain,
    read_collection,
    sentence,
)
from .notes import (
    FOLDERS,
    Note,
    NoteError,
    ObsidianNotes,
    block_hash,
    parse_note,
    well_formed_mbid,
    with_ai_block,
    with_header_value,
    write_note,
)

BLOCK = "collection"
SOURCES = "musicbrainz,wikidata"
SEVERAL_ARTISTS = "several artists bear this name"
EDITED = "edited by a human, left alone"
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
_NO_LINK_TO = re.compile(r"[\[\]|#^]")  # a note so named cannot be linked
_NO_FILE = re.compile(r'\A\.|[\[\]|#^\\/:*"<>?]')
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
    """Whose note each people note is."""

    def __init__(self, found: Collection) -> None:
        graph, links = found.graph, found.links
        self.of: dict[Path, str] = {}
        self.several: set[Path] = set()  # notes more than one artist could own
        self.notes: dict[str, list[Note]] = defaultdict(list)
        self.bearers: dict[str, set[str]] = defaultdict(set)  # name -> artists
        by_mbid: dict[str, str] = {}
        linked: dict[str, str] = {}
        for person in sorted(graph.people):
            for name in graph.known[person]:
                self.bearers[normalize_name(name)].add(person)
            if mbid := graph.mbids.get(person):
                by_mbid.setdefault(mbid, person)
            if target := links.place(person):
                linked[target.casefold()] = person
        for note in found.notes:
            if note.kind != "person":
                continue
            name = note.path.stem
            if mbid := well_formed_mbid(note.header.get("mb_artistid", "")):
                owner = by_mbid.get(mbid)
            elif (owner := linked.get(name.casefold())) is None:
                bearers = self.bearers.get(normalize_name(name), set())
                if len(bearers) > 1:
                    self.several.add(note.path)
                owner = next(iter(bearers)) if len(bearers) == 1 else None
            if owner is not None:
                self.of[note.path] = owner
                self.notes[owner].append(note)


class _Pages:
    """What the block of each artist says."""

    def __init__(self, found: Collection, owners: _Owners) -> None:
        self.graph, self.links = found.graph, found.links
        self.owners = owners
        self.stems = Counter(note.path.stem.casefold() for note in found.notes)
        self.stems.update(found.reserved)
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
        if _NO_LINK_TO.search(name):
            line = f"- {title or plain(name)}"
        elif not title or name in (title, written) or BREAKS_A_LINK.search(title):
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
        if self.links.place(person) or len(notes) != 1 or BREAKS_A_LINK.search(shown):
            return self.links.person(person)
        name = notes[0].path.stem
        # Of two notes of one name, Obsidian could open either.
        if _NO_LINK_TO.search(name) or self.stems[name.casefold()] > 1:
            return shown
        return link_to(name, shown)


class NotePeople:
    """Plans and writes the collection block of the people notes, and new people notes."""

    def __init__(self, notes: ObsidianNotes, library: LinerDatabase) -> None:
        self.notes = notes
        self.library = library

    def plan(self, only: str = "", create: bool = False, least: int = 5) -> PeoplePlan:
        """What would be written, in the notes whose name contains `only`. Nothing is written.

        With `create`, also the notes to add for artists on at least `least` noted albums.
        """
        found = read_collection(self.notes, self.library)
        owners = _Owners(found)
        pages = _Pages(found, owners)
        plan = PeoplePlan()
        skipped: dict[str, list[str]] = defaultdict(list)
        blocks: dict[str, str] = {}
        for note in found.notes:
            relative = note.path.relative_to(self.notes.notes_dir)
            place = str(relative)
            if only.casefold() not in note.path.stem.casefold():
                continue
            if note.problem:
                # Unreadable album notes are reported with the credits.
                if relative.parts[0] == FOLDERS["person"] and note.kind != "album":
                    skipped["unreadable"].append(f"{place}: {note.problem}")
                continue
            if note.kind != "person":
                continue
            known = next((b for b in note.blocks if b.id == BLOCK), None)
            if known and known.edited_by_human:
                skipped[EDITED].append(place)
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
            if known and known.hash == block_hash(block):
                plan.same += 1
            else:
                try:
                    text = with_ai_block(note, BLOCK, SOURCES, block)
                except NoteError as error:
                    skipped["cannot be written"].append(f"{place}: {error}")
                    continue
                if not note.blocks:
                    # With its first generated block, the note is no longer the owner's alone.
                    text = with_header_value(text, "origin", "human", "mixed")
                plan.changes.append(
                    PersonChange(place, block, text, known is None, False)
                )
                plan.read[place] = note.content
            blocks[place] = block
        for person, name in _to_create(found, owners, pages, least) if create else ():
            block = pages.text(person)
            if only.casefold() not in name.casefold() or block is None:
                continue
            place = f"{FOLDERS['person']}/{name}.md"
            try:
                text = _new_note(found.graph.mbids[person], block)
            except NoteError as error:
                skipped["cannot be written"].append(f"{place}: {error}")
                continue
            plan.changes.append(PersonChange(place, block, text, True, True))
            blocks[place] = block
        plan.changes.sort(key=lambda change: change.place)
        plan.blocks = dict(sorted(blocks.items()))
        plan.skipped = {why: sorted(places) for why, places in skipped.items()}
        return plan

    def apply(self, plan: PeoplePlan) -> int:
        """Write the planned notes, each only if it is still as it was read."""
        plan.done = []
        for change in plan.changes:
            expected = None if change.created else plan.read[change.place]
            try:
                write_note(self.notes.notes_dir / change.place, change.text, expected)
            except (NoteError, OSError) as error:
                plan.skipped.setdefault("not written", []).append(str(error))
            else:
                plan.done.append(change)
        return len(plan.done)


def _to_create(
    found: Collection, owners: _Owners, pages: _Pages, least: int
) -> list[tuple[str, str]]:
    """The artists who earn a note, with the name it would bear."""
    links = found.links
    earned = []
    for person, albums in links.on.items():
        name = links.place(person)
        if (
            name is None
            or len(albums) < least
            or _NO_FILE.search(name)
            or not well_formed_mbid(found.graph.mbids.get(person, ""))
            or owners.notes.get(person)
            or pages.stems[name.casefold()]
        ):
            continue
        # With a note, the credits would see two artists behind the name.
        others = owners.bearers.get(normalize_name(name), set()) - {person}
        if others.isdisjoint(links.on):
            earned.append((person, name))
    return earned


def _new_note(mbid: str, block: str) -> str:
    header = f"---\nntype: person\norigin: ai\nmb_artistid: {mbid}\n---\n"
    return with_ai_block(
        parse_note(Path("new.md"), header.encode()), BLOCK, SOURCES, block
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
