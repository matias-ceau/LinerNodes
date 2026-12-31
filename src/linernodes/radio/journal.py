"""What the host told, kept in the notes of the owner, and what the owner wrote there.

A story goes into the note of its album, or else of its artist, in one block made the same
way at every run from what the radio remembers.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..backend.database.database import LinerDatabase
from ..knowledge_graph.note_credits import HEADING, plain
from ..knowledge_graph.note_people import (
    SEVERAL_ARTISTS,
    PeoplePlan,
    PersonChange,
    new_person_note,
)
from ..knowledge_graph.note_writing import (
    CANNOT_BE_WRITTEN,
    EDITED,
    UNREADABLE,
    file_name,
    fits_every_device,
    known_block,
    updated_note,
)
from ..knowledge_graph.notes import (
    FOLDERS,
    Note,
    NoteError,
    ObsidianNotes,
    album_artist,
    album_title,
    well_formed_mbid,
)
from ..text import normalize_name, normalize_title, same_name_key
from .host import Writer, lasting
from .store import RadioStore, Remark, Told

BLOCK, SOURCES = "radio", "wikipedia,musicbrainz"
REMARKS, OWNER = "remarks", "owner"  # what the owner wrote from the app
NO_NOTE = "no note, and none can be made"
AT_ONCE = 20  # texts
_FRONT = re.compile(r"\A\ufeff?---[ \t]*\r?\n.*?^---[ \t]*$", re.DOTALL | re.MULTILINE)

# What a shop adds to a title, at its end: "Aerials - Remastered 2018", "Tutu (Deluxe)".
_SHOP = r"remaster(?:ed)?|mix|deluxe|expanded|edition|anniversary|feat\.?|mono|stereo"
_ADDED = re.compile(
    rf"\s+(?:[(\[][^()\[\]]*\b(?:{_SHOP})(?!\w)[^()\[\]]*[)\]]|- [^-]*\b(?:{_SHOP})(?!\w)[^-]*)$",
    re.IGNORECASE,
)


def distill(store: RadioStore, writer: Writer) -> int:
    """Take what lasts out of the stories nobody looked at yet. Returns how many."""
    waiting = [(n, one) for n, one in store.told().items() if one.story is None]
    done = 0
    for start in range(0, len(waiting), AT_ONCE):
        some = {
            number: {
                "artist": one.artist,
                "title": one.title,
                "album": one.album,
                "text": one.text,
            }
            for number, one in waiting[start : start + AT_ONCE]
        }
        for number, story in lasting(writer, some).items():
            store.lasts(number, story)
            done += 1
    return done


class Notebook:
    """The notes, by the album or the artist they are about."""

    def __init__(self, notes: ObsidianNotes, library: LinerDatabase) -> None:
        self.notes = notes
        self._bearers: dict[str, set[str]] = defaultdict(set)  # name -> MusicBrainz IDs
        with library.connection() as conn:
            for identity, name in conn.execute(
                "SELECT id, name FROM entities WHERE id LIKE 'artist:%'"
            ):
                if mbid := well_formed_mbid(identity.removeprefix("artist:")):
                    self._bearers[normalize_name(name)].add(mbid)
        self._groups: dict[str, list[Note]] = defaultdict(list)
        self._albums: dict[tuple[str, str], list[Note]] = defaultdict(list)
        self._people: dict[str, list[Note]] = defaultdict(list)
        self._names: dict[str, list[Note]] = defaultdict(list)  # without an ID
        for note in notes.read_all():
            if note.kind == "album":
                if group := note.mbid("mb_releasegroupid"):
                    self._groups[group].append(note)
                names = normalize_name(album_artist(note)), _short(album_title(note))
                self._albums[names].append(note)
            elif note.kind == "person":
                try:
                    mbid = note.header_mbid("mb_artistid")
                except NoteError:
                    continue
                if mbid:
                    self._people[mbid].append(note)
                else:
                    self._names[normalize_name(note.path.stem)].append(note)

    def album(self, group: str, artist: str, title: str) -> Note | None:
        """The only note about this album."""
        found = self._groups.get(group, []) if group else []
        if not found and title:
            # Of the same name, but another album by its ID: it is another album.
            found = [
                note
                for note in self._albums.get(
                    (normalize_name(artist), _short(title)), ()
                )
                if not group or note.mbid("mb_releasegroupid") in (None, group)
            ]
        return found[0] if len(found) == 1 else None

    def person(self, mbid: str, name: str) -> Note | None:
        found = self._people.get(mbid, []) if mbid else []
        if not found and not self.others(mbid, name):
            found = self._names.get(normalize_name(name), [])
        return found[0] if len(found) == 1 else None

    def others(self, mbid: str, name: str) -> bool:
        """Whether somebody else could be meant by this name."""
        bearers = self._bearers.get(normalize_name(name), set())
        return bool(bearers - {mbid}) if mbid else len(bearers) > 1

    def words(self, group: str, artist: str, mbid: str, title: str) -> str:
        """What the owner wrote themselves of an album and its artist."""
        found = (self.album(group, artist, title), self.person(mbid, artist))
        return "\n".join(filter(None, (own_words(n) for n in found if n)))


def _short(title: str) -> str:
    """An album without what a shop adds to its name: "Tutu (Deluxe Edition)"."""
    return normalize_title(title.partition(" (")[0] or title)


def own_words(note: Note) -> str:
    """The paragraphs of the owner: no field, list, table, picture or heading."""
    if note.problem:
        return ""
    body = _FRONT.sub("", note.own_text, count=1)
    if note.kind == "album":  # what is above was filled by a program
        body = body.partition(f"\n{HEADING}")[2]
    lines = []
    for raw in body.splitlines():
        line = raw.strip()
        if (
            line[:1] in ("", *"#+-*!|_>`[%")
            or raw.startswith(("    ", "\t"))
            or "::" in line
            or "://" in line
            or len(line.split()) < 4
        ):
            continue
        lines.append(line)
    return "\n".join(lines)


def remarks(
    book: Notebook, there: Iterable[Remark], gone: Iterable[Remark] = ()
) -> PeoplePlan:
    """What the owner wrote of their tracks, in a block of its own of the same notes.

    `gone` was taken back: its note may have to lose a line, or the last one.
    """
    stories = [Told(*one[1:], [], one.text) for one in there]
    stories += [Told(*one[1:], [], "") for one in gone]
    return plan(book, stories, block_id=REMARKS)


def plan(
    book: Notebook, stories: Iterable[Told], only: str = "", block_id: str = BLOCK
) -> PeoplePlan:
    """What would be written, in the notes whose name contains `only`. Nothing is written."""
    own = block_id == REMARKS
    sources = OWNER if own else SOURCES
    made, skipped = PeoplePlan(), defaultdict(set)
    there: dict[Path, tuple[Note, list[Told]]] = {}
    missing: dict[str, list[Told]] = defaultdict(list)
    for one in stories:
        if not one.story and not own:
            continue
        note = book.album(one.album_id, one.artist, one.album) or book.person(
            one.artist_id, one.artist
        )
        if not one.story and not (note and known_block(note, block_id)):
            continue
        if note:
            there.setdefault(note.path, (note, []))[1].append(one)
        elif not one.artist_id or book.others(one.artist_id, one.artist):
            why = SEVERAL_ARTISTS if book.others(one.artist_id, one.artist) else NO_NOTE
            skipped[why].add(one.artist)
        else:
            missing[one.artist_id].append(one)
    asked = same_name_key(only)
    for path, (note, told) in there.items():
        if asked not in same_name_key(path.stem):
            continue
        place = book.notes.place(path)
        if note.problem:
            skipped[UNREADABLE].add(f"{place}: {note.problem}")
            continue
        known = known_block(note, block_id)
        if known and known.edited_by_human:
            skipped[EDITED].add(place)
            continue
        block = page(told, note.kind == "album", own)
        made.blocks[place] = block
        try:
            text = updated_note(note, block_id, sources, block, before=HEADING)
        except NoteError as error:
            skipped[CANNOT_BE_WRITTEN].add(f"{place}: {error}")
            continue
        if text is None:
            made.same += 1
        else:
            made.changes.append(PersonChange(place, block, text, known is None, False))
            made.read[place] = note.content
    taken = book.notes.names_taken() if missing else {}
    for mbid, told in missing.items():
        name = file_name(told[0].artist)
        if asked not in same_name_key(name):
            continue
        if not fits_every_device(name) or taken.get(same_name_key(name)):
            skipped[NO_NOTE].add(told[0].artist)
            continue
        block, place = page(told, False, own), f"{FOLDERS['person']}/{name}.md"
        text = new_person_note(mbid, block, block_id, sources)
        made.blocks[place] = block
        made.changes.append(PersonChange(place, block, text, True, True))
    made.changes.sort(key=lambda change: change.place)
    made.skipped = {why: sorted(who) for why, who in skipped.items()}
    return made


def page(told: Iterable[Told], of_album: bool, own: bool = False) -> str:
    """The block of a note: a line for each story."""
    lines = []
    for one in told:
        if own and not one.story:
            continue
        album = _bare(one.album)
        where = ", ".join(filter(None, (album and f"*{album}*", str(one.year or ""))))
        about = f"**{_bare(one.title)}**"
        if where and not of_album:
            about += f" ({where})"
        day = time.strftime("%Y-%m-%d", time.localtime(one.at))
        links = [_link(address) for address in one.sources]
        links = links or ([] if own else ["MusicBrainz"])
        lines.append(
            f"- {about}: {plain(one.story or '')} ({', '.join([*links, day])})"
        )
    return "\n".join(["# mes notes" if own else "# radio", "", *dict.fromkeys(lines)])


def _bare(title: str) -> str:
    """A title without what a shop added, safe between two stars."""
    return _ADDED.sub("", plain(title)).replace("*", "")


def _link(address: str) -> str:
    """An article by its name. A bracket in the address would end the link too early."""
    name = unquote(urlsplit(address).path.rpartition("/")[2]).replace("_", " ")
    shown = re.sub(r"[\[\]]", "", plain(name)) or "article"
    return f"[{shown}]({address.replace('(', '%28').replace(')', '%29')})"
