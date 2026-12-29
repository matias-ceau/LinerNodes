"""Album and people notes kept in an Obsidian vault, shared by humans and AI.

Notes are read line by line and never re-serialized, so human text cannot change.
AI text lives in marked blocks whose hash shows whether a human edited them since.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from ..backend.database.database import LinerDatabase, default_db_path
from ..text import normalize_name, normalize_title, same_name_key
from .graph_db import (
    GraphData,
    NameRank,
    entity_id,
    in_collection,
    make_relationship,
)
from .models import Album, Artist, EntityType, Genre, Label, Person, RelationshipType

ORIGIN = "note"
FOLDERS = {"album": "albums", "person": "people"}
CONTRIBUTORS = {
    "personnel": "",
    "composer": "composer",
    "producer": "producer",
    "produced_by": "producer",
    "engineer": "engineer",
    "mixed_by": "mixing",
    "mastered_by": "mastering",
    "cover_by": "cover art",
    "cover_design": "cover art",
    "artwork_by": "cover art",
}
_PRIVATE_KEYS = ("latitude", "longitude", "altitude")
_HEADER = re.compile(
    r"\A\ufeff?---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)", re.DOTALL | re.MULTILINE
)
_KEY = re.compile(r"([A-Za-z_][\w-]*)[ \t]*:(?:[ \t]+(.*?))?[ \t]*\r?\n?\Z")
_NEXT_FIELD = re.compile(r"[^\s-].*?:(?:\s|\Z)")
_FIELD = re.compile(
    r"^[ \t]*(?:[-+*] )?\**([A-Za-z_]\w*)\**[ \t]*::[ \t]*(.*?)[ \t]*\r?$", re.MULTILINE
)
_LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
_GENRE = re.compile(r"(?<![\w/])#?GENRE/([\w/&'-]+)")
_MBID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_BEGIN = re.compile(r"%% ai:begin id=([\w-]+) sources=(\S+) hash=([0-9a-f]+) %%")
_END = "%% ai:end %%"
_MARKER = re.compile(r"%%\s*ai:")


class NoteError(RuntimeError):
    """The note must not be written."""


@dataclass(frozen=True)
class AiBlock:
    id: str
    sources: str
    hash: str
    text: str
    start: int  # line numbers of both markers
    end: int

    @property
    def edited_by_human(self) -> bool:
        return block_hash(self.text) != self.hash


def block_hash(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").strip().encode()).hexdigest()[:16]


def well_formed_mbid(text: str) -> str | None:
    found = _MBID.fullmatch(text.lower())
    return found[0] if found else None


def is_utf8(name: str) -> bool:
    """Whether the name of a file is text. Python keeps the bytes that are not as surrogates."""
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


@dataclass
class Note:
    path: Path
    content: bytes
    text: str
    header: dict[str, str]
    fields: dict[str, list[str]]
    blocks: list[AiBlock]
    problem: str | None  # set when the program must not write this note

    @property
    def kind(self) -> str:
        return self.header.get("ntype", "")

    @property
    def own_text(self) -> str:
        """The note without its generated blocks: what a program wrote is not the owner's word."""
        return _outside_blocks(self.text, self.blocks)

    def value(self, name: str) -> str:
        """Return a value from the header, else from the first `name:: value` line."""
        return self.header.get(name) or next(
            (v for v in self.fields.get(name, []) if v), ""
        )

    def mbid(self, name: str) -> str | None:
        return well_formed_mbid(self.value(name))

    def header_mbid(self, name: str) -> str | None:
        """The ID a header field holds, or None when the field is absent or empty.

        The case of the field name does not count. Raises NoteError when something else
        than one ID is there: the owner meant somebody, and nobody knows whom.
        """
        match = _HEADER.match(self.text)
        lines = match[1].splitlines() if match else []
        field_line = re.compile(rf"\s*[\"']?{re.escape(name)}[\"']?\s*:", re.IGNORECASE)
        found: set[str | None] = set()
        for number, line in enumerate(lines):
            if not field_line.match(line):
                continue
            entry = _KEY.match(line)
            # Written in a way the notes reader does not see, it still says something.
            value = _unquote(entry[2] or "") if entry else line.split(":", 1)[1].strip()
            following = next(
                (x for x in lines[number + 1 :] if x.strip() and x[0] != "#"), ""
            )
            if following and not _NEXT_FIELD.match(following):
                value += following  # a list, or a value on several lines
            if value:
                found.add(well_formed_mbid(value) if entry else None)
        if None in found or len(found) > 1:
            raise NoteError(f"unclear {name}")
        return next(iter(found), None)

    def links(self, name: str) -> list[str]:
        """Return the names linked by a field, without repeats."""
        text = " ".join([self.header.get(name, ""), *self.fields.get(name, [])])
        return list(dict.fromkeys(link.strip() for link in _LINK.findall(text)))


def parse_note(path: Path, content: bytes) -> Note:
    problem = None
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return Note(path, content, "", {}, {}, [], "not valid UTF-8")
    header: dict[str, str] = {}
    match = _HEADER.match(text)
    if match:
        for line in match[1].splitlines():
            entry = _KEY.match(line)
            if entry:
                header.setdefault(entry[1], _unquote(entry[2] or ""))
    else:
        problem = "no header"
    blocks: list[AiBlock] = []
    try:
        blocks = _parse_blocks(text)
    except NoteError as error:
        problem = problem or str(error)
    own = _outside_blocks(text, blocks)
    start = _HEADER.match(own)
    fields: dict[str, list[str]] = defaultdict(list)
    for entry in _FIELD.finditer(own, start.end() if start else 0):
        fields[entry[1]].append(entry[2])
    return Note(path, content, text, header, dict(fields), blocks, problem)


def _outside_blocks(text: str, blocks: list[AiBlock]) -> str:
    if not blocks:
        return text
    inside = {n for block in blocks for n in range(block.start, block.end + 1)}
    return "\n".join(
        line for number, line in enumerate(text.split("\n")) if number not in inside
    )


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        return (
            inner.replace('\\"', '"').replace("\\\\", "\\")
            if value[0] == '"'
            else inner.replace("''", "'")
        )
    return value


def _parse_blocks(text: str) -> list[AiBlock]:
    blocks: list[AiBlock] = []
    opened: tuple[re.Match[str], int] | None = None
    lines = text.split("\n")
    for number, raw in enumerate(lines):
        line = raw.strip()
        if not _MARKER.search(line):
            continue
        begin = _BEGIN.fullmatch(line)
        if begin and opened is None:
            opened = begin, number
        elif line == _END and opened is not None:
            found, start = opened
            blocks.append(
                AiBlock(
                    found[1],
                    found[2],
                    found[3],
                    "\n".join(lines[start + 1 : number]),
                    start,
                    number,
                )
            )
            opened = None
        else:
            raise NoteError(f"malformed AI block at line {number + 1}")
    if opened is not None:
        raise NoteError(f"unclosed AI block at line {opened[1] + 1}")
    if len({block.id for block in blocks}) != len(blocks):
        raise NoteError("two AI blocks have the same id")
    return blocks


def with_ai_block(
    note: Note, block_id: str, sources: str, text: str, before: str | None = None
) -> str:
    """Return the note text with one AI block added or updated, and nothing else changed.

    A new block goes just before the first line that reads `before`, a blank line
    after it, or else at the end. A block already there stays where it is.
    """
    if note.problem:
        raise NoteError(f"{note.path.name}: {note.problem}")
    text = "\n".join(
        text.strip().splitlines()
    )  # rare line breaks would not survive the file
    begin = f"%% ai:begin id={block_id} sources={sources} hash={block_hash(text)} %%"
    if _MARKER.search(text) or not _BEGIN.fullmatch(begin):
        raise NoteError("the AI text or its label would break the block format")
    ending = "\r\n" if "\r\n" in note.text else "\n"
    new = [begin, *text.splitlines(), _END]
    known = next((block for block in note.blocks if block.id == block_id), None)
    if known is None:
        lines = note.text.split("\n")
        place = None if before is None else _line_of_the_body(note, lines, before)
        if place is None:
            gap = "" if note.text.endswith("\n") else ending
            return f"{note.text}{gap}{ending}{ending.join(new)}{ending}"
        mark = "\r" if ending == "\r\n" else ""
        lines[place:place] = [line + mark for line in (*new, "")]
        return "\n".join(lines)
    if known.edited_by_human:
        raise NoteError(f"{note.path.name}: block {block_id} was edited by a human")
    lines = note.text.split("\n")
    mark = "\r" if ending == "\r\n" else ""
    lines[known.start : known.end + 1] = [line + mark for line in new[:-1]] + [
        _END + ("\r" if lines[known.end].endswith("\r") else "")
    ]
    return "\n".join(lines)


def with_header_value(text: str, key: str, old: str, new: str) -> str:
    """Return a note with the header field `key` changed to `new`, when it reads `old`.

    The field is the one the reader sees: the first of that name, quoted or not.
    """
    match = _HEADER.match(text)
    if not match:
        return text
    lines = match[1].splitlines(keepends=True)
    for number, line in enumerate(lines):
        entry = _KEY.match(line)
        if entry and entry[1] == key:
            value = entry[2] or ""
            if _unquote(value) == old and value.count(old) == 1:
                start = entry.start(2) + value.index(old)
                lines[number] = line[:start] + new + line[start + len(old) :]
                return text[: match.start(1)] + "".join(lines) + text[match.end(1) :]
            break
    return text


def _line_of_the_body(note: Note, lines: list[str], wanted: str) -> int | None:
    """The first line reading `wanted` that is the owner's and is not quoted code."""
    header = _HEADER.match(note.text)
    start = note.text.count("\n", 0, header.end()) if header else 0
    inside = {n for b in note.blocks for n in range(b.start, b.end + 1)}
    fence = None
    for number, raw in enumerate(lines):
        line = raw.rstrip("\r")
        mark = line.lstrip()[:3]
        if fence is None and mark in ("```", "~~~"):
            fence = mark
        elif fence is not None and mark == fence:
            fence = None
        elif (
            fence is None
            and number >= start
            and number not in inside
            and line == wanted
        ):
            return number
    return None


def write_note(path: Path, text: str, expected: bytes | None) -> None:
    """Write a note atomically.

    `expected` is the content read earlier, or None for a new note. The write is
    abandoned if the file is no longer in that state.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # Syncthing never sends files with this name to other devices.
    temporary = path.parent / f".syncthing.linernodes-{os.getpid()}.tmp"
    try:
        with temporary.open("wb") as file:
            file.write(text.encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())
        if expected is None:
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise NoteError(f"{path.name} already exists") from None
            return
        if path.is_symlink():  # it would be replaced by a file
            raise NoteError(f"{path.name}: symbolic link")
        if not path.is_file() or path.read_bytes() != expected:
            raise NoteError(f"{path.name} changed since it was read")
        temporary.chmod(path.stat().st_mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@dataclass
class ImportPlan:
    copies: list[tuple[Note, Path, str]] = field(default_factory=list)
    already_there: list[Path] = field(default_factory=list)
    people_left_out: list[str] = field(default_factory=list)
    same_name_elsewhere: list[Path] = field(default_factory=list)


@dataclass(frozen=True)
class LibraryAlbum:
    """An album entity already known from the library."""

    entity_id: str
    title: str
    artist: str


class ObsidianNotes:
    def __init__(
        self,
        notes_dir: Path,
        archive: Path | None = None,
        record: Path | None = None,
        parsed: dict[Path, Note] | None = None,
    ) -> None:
        """`parsed` holds the notes already read, for who reads the folder several times."""
        self.notes_dir = notes_dir.expanduser()
        self.archive = archive.expanduser() if archive else None
        self.record = record or default_db_path().with_name("notes-import.json")
        self._parsed = {} if parsed is None else parsed

    # First import

    def plan_import(self) -> ImportPlan:
        """List what would be copied from the original vault, without writing anything."""
        if self.archive is None or not self.archive.is_dir():
            raise NoteError(f"the original vault is missing: {self.archive}")
        notes = [
            note
            for path in _markdown_files(self.archive)
            if "TEMPLATES" not in str(path.relative_to(self.archive).parent)
            and (note := parse_note(path, path.read_bytes())).kind in FOLDERS
        ]
        musicians = {
            normalize_name(name)
            for note in notes
            if note.kind == "album"
            for key in ("artist", *CONTRIBUTORS)
            for name in note.links(key)
        }
        elsewhere = self.names_outside()
        plan = ImportPlan()
        targets: set[Path] = set()
        for note in notes:
            if note.problem:
                raise NoteError(f"{note.path}: {note.problem}")
            # Friends and family are linked by `recommended_by` only: they stay private.
            if (
                note.kind == "person"
                and normalize_name(note.path.stem) not in musicians
            ):
                plan.people_left_out.append(note.path.stem)
                continue
            target = self.notes_dir / FOLDERS[note.kind] / note.path.name
            if target in targets:
                raise NoteError(
                    f"two original notes are named {target.name}: rename one of them"
                )
            targets.add(target)
            if target.exists():
                plan.already_there.append(target)
                continue
            plan.copies.append((note, target, _imported_text(note)))
            plan.same_name_elsewhere += elsewhere.get(note.path.name.casefold(), [])
        return plan

    def apply_import(self, plan: ImportPlan) -> int:
        """Copy the planned notes and remember the state of their originals."""
        assert self.archive is not None
        record = self._read_record()
        copied = 0
        try:
            for note, target, text in plan.copies:
                write_note(target, text, expected=None)
                modified = note.path.stat().st_mtime
                os.utime(target, (modified, modified))
                record[str(note.path.relative_to(self.archive))] = hashlib.sha256(
                    note.content
                ).hexdigest()
                copied += 1
        finally:
            self.record.parent.mkdir(parents=True, exist_ok=True)
            self.record.write_text(
                json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        return copied

    def _read_record(self) -> dict[str, str]:
        return (
            json.loads(self.record.read_text(encoding="utf-8"))
            if self.record.exists()
            else {}
        )

    def names_outside(self) -> dict[str, list[Path]]:
        """Names used in the rest of the vault: `[[links]]` to them would be ambiguous."""
        vault = self._vault()
        names: dict[str, list[Path]] = defaultdict(list)
        for path in _markdown_files(vault) if vault else ():
            if self.notes_dir not in path.parents:
                names[path.name.casefold()].append(path)
        return names

    def names_taken(self) -> Counter[str]:
        """How many notes of the whole vault bear each name, by `same_name_key`.

        Unlike the notes reader, this also counts the files that end in ".MD".
        """
        names: Counter[str] = Counter()
        for folder, folders, files in os.walk(self._vault() or self.notes_dir):
            folders[:] = [name for name in folders if not name.startswith(".")]
            names.update(
                same_name_key(name[:-3])
                for name in files
                if name[-3:].casefold() == ".md" and not name.startswith(".")
            )
        return names

    def _vault(self) -> Path | None:
        return next(
            (p for p in self.notes_dir.parents if (p / ".obsidian").is_dir()), None
        )

    # Reading

    def read_all(self) -> list[Note]:
        notes = []
        for path in _markdown_files(self.notes_dir):
            content = path.read_bytes()
            note = self._parsed.get(path)
            if note is None or note.content != content:
                note = self._parsed[path] = parse_note(path, content)
            if not is_utf8(str(path.relative_to(self.notes_dir))):
                note.problem = note.problem or "its name is not valid UTF-8"
            notes.append(note)
        return notes

    def place(self, path: Path) -> str:
        """A note, from the notes folder, as it can be printed."""
        relative = os.fsencode(path.relative_to(self.notes_dir))
        return relative.decode("utf-8", "backslashreplace")

    def match_albums(
        self, notes: Iterable[Note], library: LinerDatabase
    ) -> dict[Path, LibraryAlbum]:
        """Find the library album each note describes: by ID, release group, then name."""
        with library.connection() as conn:
            rows = conn.execute(
                "SELECT entity_id, title, artist_credit, mbid, release_group_mbid FROM albums ORDER BY id"
            ).fetchall()
        by_id: dict[str, LibraryAlbum] = {}
        by_group: dict[str, LibraryAlbum] = {}
        by_name: dict[tuple[str, str], LibraryAlbum] = {}
        for row in (
            rows
        ):  # several copies or editions of an album: the first one stands for it
            album = LibraryAlbum(
                row["entity_id"], row["title"], row["artist_credit"] or ""
            )
            by_id.setdefault(row["mbid"] or "", album)
            by_group.setdefault(row["release_group_mbid"] or "", album)
            by_name.setdefault(
                (normalize_name(album.artist), normalize_title(album.title)), album
            )
        found: dict[Path, LibraryAlbum] = {}
        for note in notes:
            if note.kind != "album":
                continue
            mbid, group = note.mbid("mb_albumid"), note.mbid("mb_releasegroupid")
            album = (
                (by_id.get(mbid) if mbid else None)
                or (by_group.get(group) if group else None)
                or by_name.get(
                    (normalize_name(_artist(note)), normalize_title(_title(note)))
                )
            )
            if album:
                found[note.path] = album
        return found

    def check(self, library: LinerDatabase) -> dict[str, list[str]]:
        """Return the problems a human may want to look at, by kind."""
        notes = self.read_all()
        matched = self.match_albums(notes, library)
        names = _ArtistNames(library)
        problems: dict[str, list[str]] = defaultdict(list)
        for note in notes:
            place = self.place(note.path)
            if note.problem:
                problems["unreadable"].append(f"{place}: {note.problem}")
            for block in note.blocks:
                if block.edited_by_human:
                    problems["edited AI blocks"].append(f"{place}: {block.id}")
            if note.kind != "album":
                continue
            if note.path not in matched:
                problems["albums not in the library"].append(place)
            for key in ("artist", *CONTRIBUTORS):
                problems["ambiguous artists"] += [
                    f"{place}: {name}"
                    for name in note.links(key)
                    if names.is_ambiguous(name)
                ]
        problems["sync conflicts"] = [
            self.place(path)
            for path in sorted(self.notes_dir.rglob("*.sync-conflict-*"))
        ]
        if self.archive:
            for name, digest in self._read_record().items():
                original = self.archive / name
                if (
                    not original.exists()
                    or hashlib.sha256(original.read_bytes()).hexdigest() != digest
                ):
                    problems["originals changed since the import"].append(name)
        return {
            kind: list(dict.fromkeys(found))
            for kind, found in problems.items()
            if found
        }

    def graph_data(self, library: LinerDatabase) -> GraphData:
        """Return the entities and links the notes describe."""
        notes = [note for note in self.read_all() if note.kind == "album"]
        matched = self.match_albums(notes, library)
        names = _ArtistNames(library)
        data = GraphData()
        albums: dict[Path, str] = {}
        by_stem: dict[str, str] = {}
        for note in notes:
            known = matched.get(note.path)
            title, artist = _title(note), _artist(note)
            identity = album_identity(note, known)
            year = note.value("year")
            data.add_entity(
                Album(
                    id=identity,
                    entity_type=EntityType.ALBUM,
                    name=known.title if known else title,
                    mbid=identity.removeprefix("album:")
                    if _MBID.search(identity)
                    else None,
                    artist_credit=known.artist if known else artist,
                    # 1000 is what the owner writes for an unknown year.
                    metadata={"year": int(year)}
                    if year.isdecimal() and year != "1000"
                    else {},
                )
            )
            albums[note.path] = by_stem[note.path.stem] = identity

        for note in notes:
            album = albums[note.path]
            reference = str(note.path.relative_to(self.notes_dir))

            def link(
                target: str,
                kind: RelationshipType,
                role: str = "",
                album: str = album,
                reference: str = reference,
            ) -> None:
                if target != album:
                    data.link(
                        make_relationship(album, target, kind, ORIGIN, reference, role)
                    )

            def artist_of(name: str, mbid: str | None = None) -> str:
                mbid = mbid or names.only_id(name)
                return data.add_entity(
                    Artist(
                        id=entity_id(EntityType.ARTIST, name, mbid),
                        entity_type=EntityType.ARTIST,
                        name=name,
                        mbid=mbid,
                    )
                )

            artists = note.links("artist")
            own_id = note.mbid("mb_albumartistid") if len(artists) == 1 else None
            main = {artist_of(name, own_id) for name in artists}
            for target in sorted(main):
                link(target, RelationshipType.PERFORMED_BY)
            for key, role in CONTRIBUTORS.items():
                for name in note.links(key):
                    target = artist_of(name, own_id if name in artists else None)
                    if (
                        role or target not in main
                    ):  # personnel mostly repeats the album artist
                        link(target, RelationshipType.CONTRIBUTOR, role)
            for name in note.links("label"):
                target = entity_id(EntityType.LABEL, name)
                data.add_entity(
                    Label(id=target, entity_type=EntityType.LABEL, name=name)
                )
                link(target, RelationshipType.RELEASED_BY)
            for name in note.links("recommended_by"):
                target = by_stem.get(name)
                if target is None:
                    mbid = names.only_id(name)
                    target = entity_id(EntityType.PERSON, name, mbid)
                    data.add_entity(
                        Person(
                            id=target,
                            entity_type=EntityType.PERSON,
                            name=name,
                            mbid=mbid,
                        )
                    )
                link(target, RelationshipType.RECOMMENDED_BY)
            for tag in dict.fromkeys(_GENRE.findall(note.own_text)):
                parent = None
                for part in filter(None, tag.split("/")):
                    name = part.replace("_", " ").title()
                    target = entity_id(EntityType.GENRE, name)
                    data.add_entity(
                        Genre(id=target, entity_type=EntityType.GENRE, name=name)
                    )
                    if parent and parent != target:
                        data.link(
                            make_relationship(
                                target,
                                parent,
                                RelationshipType.SUBGENRE_OF,
                                ORIGIN,
                                "genre tags",
                            )
                        )
                    parent = target
                if parent:
                    link(parent, RelationshipType.HAS_GENRE)
        return data


def album_identity(note: Note, known: LibraryAlbum | None) -> str:
    """The album a note describes: the one of the library, else the one it names."""
    if known:
        return known.entity_id
    return entity_id(
        EntityType.ALBUM, f"{_artist(note)} {_title(note)}", note.mbid("mb_albumid")
    )


class _ArtistNames:
    """MusicBrainz IDs of the artists of the collection by name, whatever the notes say."""

    def __init__(self, library: LinerDatabase) -> None:
        self._ids: dict[str, set[str]] = defaultdict(set)
        with library.connection() as conn:
            collection = in_collection(conn)
            mbids: dict[str, str] = {}
            for row in conn.execute(
                "SELECT id, name, mbid FROM entities "
                "WHERE mbid IS NOT NULL AND entity_type IN ('artist', 'person')"
            ):
                if collection.held_by.get(row["id"], set()) - {ORIGIN}:
                    mbids[row["id"]] = row["mbid"]
                    self._ids[normalize_name(row["name"])].add(row["mbid"])
            # An artist is found under each of their usual names. How one record credited
            # them does not count: a wrong tag would make somebody else bear the name.
            for row in conn.execute(
                "SELECT entity_id, name, origin FROM entity_names WHERE rank < ?",
                (int(NameRank.ALSO),),
            ):
                mbid = mbids.get(row["entity_id"])
                if mbid and tuple(row) not in collection.heard_names:
                    self._ids[normalize_name(row["name"])].add(mbid)

    def only_id(self, name: str) -> str | None:
        found = self._ids.get(normalize_name(name), set())
        return next(iter(found)) if len(found) == 1 else None

    def is_ambiguous(self, name: str) -> bool:
        return len(self._ids.get(normalize_name(name), ())) > 1


def _artist(note: Note) -> str:
    return note.value("albumartist") or next(iter(note.links("artist")), "")


def _title(note: Note) -> str:
    return note.value("title") or re.sub(r" \([^()]*\)$", "", note.path.stem)


def _markdown_files(folder: Path) -> list[Path]:
    """Return the notes of a folder, without hidden folders and Syncthing conflicts."""
    above = len(folder.parts)
    return sorted(
        path
        for path in folder.rglob("*.md")
        if ".sync-conflict-" not in path.name
        and not any(part.startswith(".") for part in path.parts[above:])
    )


def _imported_text(note: Note) -> str:
    """Return the note with its header completed. The body is kept byte for byte."""
    match = _HEADER.match(note.text)
    assert match is not None
    lines = match[1].splitlines(keepends=True)
    kept = [
        line
        for line in lines
        if not ((key := _KEY.match(line)) and key[1] in _PRIVATE_KEYS)
    ]
    ending = "\r\n" if "\r\n" in match[0] else "\n"
    if "origin" not in note.header:
        kept.append(f"origin: human{ending}")
    mbid = note.mbid("mb_albumid") if note.kind == "album" else None
    if mbid and "mb_albumid" not in note.header:
        kept.append(f"mb_albumid: {mbid}{ending}")
    return note.text[: match.start(1)] + "".join(kept) + note.text[match.end(1) :]
