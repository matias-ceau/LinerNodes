import hashlib
import os

import pytest

from linernodes.backend.database.models import DatabaseManager
from linernodes.knowledge_graph.graph_db import GraphData, KnowledgeGraphDB, NameRank
from linernodes.knowledge_graph.models import EntityFactory
from linernodes.knowledge_graph.notes import (
    NoteError,
    ObsidianNotes,
    block_hash,
    parse_note,
    with_ai_block,
    write_note,
)
from linernodes.sources.base import SourceTrack

RELEASE = "ed4547fc-7a2a-496e-8343-a8196cebc0de"
GROUP = "c675f2ab-cc42-4f0e-b3a0-fea8c19024f7"
ARTIST = "90b8db83-bdaf-4f6f-9a4e-d33395db57d5"
ALBUM = f"""---
ntype: album
title: Bleep: A Guide  
albumartist: "Friends"
year: 2012
latitude: 44.8378
beets_id: 101
---

# data

#GENRE/rock/indie_rock

**artist**:: [[Friends]]
**personnel**:: [[Friends]], [[Ron Carter|Ron]]
**label**:: [[Fat Possum Records]]
recommended_by:: [[Aunt Jo]]
mastered_by:: [[Some Engineer]]

    mb_albumartistid:: {ARTIST}
    mb_albumid:: {RELEASE}
    mb_releasegroupid:: {GROUP}

# notes
Trailing spaces stay.   
"""
PERSON = "---\nntype: person\n---\n"


def note(text, name="Note.md"):
    from pathlib import Path

    return parse_note(Path(name), text.encode())


@pytest.fixture
def vault(tmp_path):
    archive = tmp_path / "PKM"
    for name, text in {
        "collections/Bleep (Fat Possum, 2012).md": ALBUM,
        "Ron Carter.md": PERSON,
        "Aunt Jo.md": PERSON,
        "Stranger.md": PERSON,
        "Diary.md": "secret",
        "data/ntypeTEMPLATES/album.md": "---\nntype: album\n---\n",
    }.items():
        path = archive / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    shared = tmp_path / "brain-dump"
    (shared / ".obsidian").mkdir(parents=True)
    return archive, shared


@pytest.fixture
def notes(vault):
    return ObsidianNotes(vault[1] / "music", vault[0])


def imported(notes):
    notes.apply_import(notes.plan_import())
    return next((notes.notes_dir / "albums").glob("*.md"))


@pytest.fixture
def library():
    manager = DatabaseManager()

    def add(**values):
        track = {
            "title": "Song",
            "source_type": "beets",
            "source_id": "1",
            "artist": "Friends",
            **values,
        }
        manager.sync_source_tracks("beets", [SourceTrack(**track)])
        return manager.db

    return add


# Reading


def test_header_and_fields():
    parsed = note(ALBUM)
    assert parsed.problem is None
    assert (parsed.kind, parsed.value("title"), parsed.value("albumartist")) == (
        "album",
        "Bleep: A Guide",
        "Friends",
    )
    assert parsed.links("personnel") == ["Friends", "Ron Carter"]
    assert parsed.mbid("mb_albumid") == RELEASE


def test_crlf_note_reads_the_same():
    unix, windows = note(ALBUM), note(ALBUM.replace("\n", "\r\n"))
    assert (windows.header, windows.fields, windows.problem) == (
        unix.header,
        unix.fields,
        None,
    )


@pytest.mark.parametrize(
    "content", [b"no header", b"---\nntype: album\n", b"---\nntype: \xff\n---\n", b""]
)
def test_unreadable_notes_cannot_be_written(content):
    from pathlib import Path

    parsed = parse_note(Path("x.md"), content)
    assert parsed.problem
    with pytest.raises(NoteError):
        with_ai_block(parsed, "credits", "musicbrainz", "text")


# AI blocks


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_ai_block_is_added_then_updated(ending):
    original = ALBUM.replace("\n", ending)
    first = with_ai_block(note(original), "credits", "musicbrainz", "One\n\nTwo")
    assert first.startswith(original)
    assert not note(first).blocks[0].edited_by_human
    with_two = (
        with_ai_block(note(first), "facts", "wikidata", "Fact") + f"Human text{ending}"
    )
    updated = with_ai_block(note(with_two), "credits", "musicbrainz", "Three")
    assert updated == with_two.replace(f"One{ending}{ending}Two", "Three").replace(
        block_hash("One\n\nTwo"), block_hash("Three")
    )
    assert (ending == "\r\n") == ("\r\n" in updated)


@pytest.mark.parametrize("mark", ["\u2028", "\x85", "\x0c", "\r"])
def test_rare_line_breaks_do_not_lock_the_block(mark):
    text = with_ai_block(note(ALBUM), "credits", "musicbrainz", f"One{mark}Two")
    assert not note(text).blocks[0].edited_by_human


def test_block_edited_by_a_human_is_left_alone():
    text = with_ai_block(
        note(ALBUM), "credits", "musicbrainz", "Bass: Ron Carter"
    ).replace("Bass", "Double bass")
    assert note(text).blocks[0].edited_by_human
    with pytest.raises(NoteError, match="edited by a human"):
        with_ai_block(note(text), "credits", "musicbrainz", "New")


@pytest.mark.parametrize(
    "extra",
    [
        "%% ai:begin id=a sources=b hash=ab %%\ntext\n",
        "text\n%% ai:end %%\n",
        "%% ai:begin id=a %%\ntext\n%% ai:end %%\n",
        "%% ai:begin id=a sources=b hash=ab %%\n" * 2 + "%% ai:end %%\n",
        "%% ai:begin id=a sources=b hash=ab %%\n%% ai:end %%\n" * 2,
        "Some text %% ai:end %%\n",
    ],
)
def test_malformed_blocks_make_the_note_read_only(extra):
    parsed = note(ALBUM + extra)
    assert parsed.problem
    with pytest.raises(NoteError):
        with_ai_block(parsed, "credits", "musicbrainz", "text")


def test_ai_text_cannot_contain_markers():
    with pytest.raises(NoteError, match="break the block format"):
        with_ai_block(note(ALBUM), "credits", "musicbrainz", "x\n%% ai:end %%")


# Writing


def test_write_is_abandoned_when_the_note_changed(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("old")
    write_note(path, "new", expected=b"old")
    assert path.read_text() == "new"
    with pytest.raises(NoteError, match="changed since"):
        write_note(path, "newer", expected=b"old")
    with pytest.raises(NoteError, match="already exists"):
        write_note(path, "newer", expected=None)
    path.unlink()
    with pytest.raises(NoteError, match="changed since"):
        write_note(path, "newer", expected=b"new")
    assert os.listdir(tmp_path) == []


# First import


def test_import_plan_writes_nothing(notes):
    plan = notes.plan_import()
    assert {n.path.name for n, _, _ in plan.copies} == {
        "Bleep (Fat Possum, 2012).md",
        "Ron Carter.md",
    }
    assert plan.people_left_out == ["Aunt Jo", "Stranger"]
    assert not notes.notes_dir.exists()


def test_import_changes_only_the_header(notes, vault):
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in vault[0].rglob("*.md")}
    copy = imported(notes)
    assert {
        p: (p.read_bytes(), p.stat().st_mtime_ns) for p in vault[0].rglob("*.md")
    } == before
    expected = ALBUM.replace("latitude: 44.8378\n", "").replace(
        "beets_id: 101\n", f"beets_id: 101\norigin: human\nmb_albumid: {RELEASE}\n"
    )
    assert copy.read_bytes().decode() == expected
    assert parse_note(copy, copy.read_bytes()).header["mb_albumid"] == RELEASE


def test_second_import_overwrites_nothing(notes):
    copy = imported(notes)
    copy.write_text("mine")
    plan = notes.plan_import()
    assert (plan.copies, len(plan.already_there)) == ([], 2)
    assert notes.apply_import(plan) == 0
    assert copy.read_text() == "mine"


def test_two_originals_with_one_name_are_refused(notes, vault):
    (vault[0] / "Bleep (Fat Possum, 2012).md").write_text(ALBUM)
    with pytest.raises(NoteError, match="rename one of them"):
        notes.plan_import()


def test_names_used_elsewhere_in_the_vault_are_reported(notes, vault):
    (vault[1] / "ron carter.md").write_text("another")
    assert [p.name for p in notes.plan_import().same_name_elsewhere] == [
        "ron carter.md"
    ]


def test_check(notes, vault, library):
    db = library(album="Other", album_artist="Other")
    copy = imported(notes)
    assert notes.check(db) == {"albums not in the library": [f"albums/{copy.name}"]}
    (vault[0] / "Ron Carter.md").write_text("edited")
    (copy.parent / "Bleep.sync-conflict-20260101-000000-ABC.md").write_text(ALBUM)
    (copy.parent / "Broken.md").write_text("nothing")
    problems = notes.check(db)
    assert problems["originals changed since the import"] == ["Ron Carter.md"]
    assert problems["sync conflicts"] == [
        "albums/Bleep.sync-conflict-20260101-000000-ABC.md"
    ]
    assert problems["unreadable"] == ["albums/Broken.md: no header"]


# Graph


@pytest.mark.parametrize(
    "album",
    [
        {"album": "x", "album_mbid": RELEASE},
        {"album": "x", "album_mbid": "another", "release_group_mbid": GROUP},
        {"album": "Bleep: a guide (Remastered)", "album_artist": "FRIENDS"},
    ],
)
def test_album_matching(notes, library, album):
    db = library(**album)
    imported(notes)
    with db.connection() as conn:
        expected = conn.execute("SELECT entity_id FROM albums").fetchone()[0]
    assert [a.entity_id for a in notes.match_albums(notes.read_all(), db).values()] == [
        expected
    ]


def test_graph_links(notes, library):
    db = library(album="Other")
    imported(notes)
    graph = KnowledgeGraphDB(db.db_path)
    graph.replace_origin("note", notes.graph_data(db))
    links = {
        (r.relationship_type.value, r.role, r.target_id, r.reference)
        for r in graph.get_relationships(f"album:{RELEASE}")
    }
    reference = "albums/Bleep (Fat Possum, 2012).md"
    assert links == {
        ("performed_by", "", f"artist:{ARTIST}", reference),
        ("contributor", "", "artist:name:roncarter", reference),
        ("contributor", "mastering", "artist:name:someengineer", reference),
        ("released_by", "", "label:name:fatpossumrecords", reference),
        ("recommended_by", "", "artist:name:auntjo", reference),
        ("has_genre", "", "genre:name:indierock", reference),
    }
    assert [
        r.target_id
        for r in graph.get_relationships("genre:name:indierock")
        if r.source_id.startswith("genre")
    ] == ["genre:name:rock"]
    assert graph.replace_origin("note", notes.graph_data(db)) == {
        "added": 0,
        "removed": 0,
    }


def test_record_keeps_the_original_state(notes, vault):
    imported(notes)
    digest = hashlib.sha256((vault[0] / "Ron Carter.md").read_bytes()).hexdigest()
    assert digest in notes.record.read_text()


# Names


def test_the_notes_name_nobody(notes, library):
    # A link is a file name, often without accents: it is not how an artist is called.
    db = library(album="Other")
    imported(notes)
    assert not notes.graph_data(db).names


def test_a_link_finds_its_artist_under_any_usual_name(notes, library):
    db = library(album="Other")
    imported(notes)
    graph = KnowledgeGraphDB(db.db_path)
    known = GraphData()
    carter = known.add_entity(
        EntityFactory.create_artist("Ronald Carter", id="artist:rc", mbid="rc")
    )
    known.name(carter, "Ronald Carter", NameRank.REFERENCE)
    known.name(carter, "Ron Carter", NameRank.LIBRARY)
    graph.replace_origin("musicbrainz", known)

    graph.replace_origin("note", notes.graph_data(db))
    assert graph.get_entity("artist:name:roncarter") is None
    assert graph.get_entity(carter).name == "Ronald Carter"
    assert "contributor" in {
        r.relationship_type.value for r in graph.get_relationships(carter)
    }
    # Read again, the notes say the same.
    assert graph.replace_origin("note", notes.graph_data(db)) == {
        "added": 0,
        "removed": 0,
    }


def test_how_one_record_credited_somebody_finds_nobody(notes, library):
    # A wrong tag on one track must not hand the owner's link to somebody else.
    db = library(album="Other")
    imported(notes)
    graph = KnowledgeGraphDB(db.db_path)
    known = GraphData()
    other = known.add_entity(
        EntityFactory.create_artist("Somebody Else", id="artist:se", mbid="se")
    )
    known.name(other, "Somebody Else", NameRank.REFERENCE)
    known.name(other, "Ron Carter", NameRank.ALSO)
    graph.replace_origin("musicbrainz", known)

    graph.replace_origin("note", notes.graph_data(db))
    assert graph.get_entity("artist:name:roncarter") is not None
    assert not graph.get_relationships(other)


def test_a_note_read_again_is_the_note_as_it_is_now(tmp_path):
    folder = tmp_path / "albums"
    folder.mkdir()
    first, second = folder / "First.md", folder / "Second.md"
    first.write_text("---\ntitle: One\n---\n")
    second.write_text("---\ntitle: Two\n---\n")
    notes = ObsidianNotes(tmp_path)
    before = {note.path: note for note in notes.read_all()}
    times = first.stat().st_mtime_ns
    first.write_text("---\ntitle: Own\n---\n")
    os.utime(first, ns=(times, times))  # the same size and the same time
    after = {note.path: note for note in notes.read_all()}
    assert after[first].header == {"title": "Own"}
    assert after[second] is before[second]
    second.unlink()
    assert [note.path for note in notes.read_all()] == [first]
