import json
import sqlite3
import zipfile
from contextlib import closing

import pytest
from click.testing import CliRunner

from linernodes.cli.commands import cli
from linernodes.config.config_manager import ConfigManager
from linernodes.history import HistoryStore, Listen, ListenBrainzHistory
from linernodes.history.base import HistoryPage
from linernodes.knowledge_graph.graph_db import (
    GraphData,
    KnowledgeGraphDB,
    make_relationship,
)
from linernodes.knowledge_graph.models import EntityFactory, RelationshipType
from linernodes.services.sync_service import SyncError, SyncService

from .test_beets_source import library  # noqa: F401

NOTE = """---
ntype: album
title: Maiden Voyage
albumartist: Herbie Hancock
---
**artist**:: [[Herbie Hancock]]
recommended_by:: [[Aunt Jo]]
"""


@pytest.fixture
def listens(monkeypatch):
    held = [
        Listen(1_700_000_000 + i, "m", "Herbie Hancock", "Dolphin Dance")
        for i in range(3)
    ]

    def fetch(self, before):
        found = [x for x in reversed(held) if before is None or x.listened_at < before]
        return HistoryPage(found, held[0].listened_at)

    monkeypatch.setattr(ListenBrainzHistory, "fetch", fetch)
    monkeypatch.setattr(ListenBrainzHistory, "count", lambda self: len(held))
    monkeypatch.setattr("linernodes.history.base.time.time", lambda: 1_700_000_100)
    return held


@pytest.fixture
def home(isolated_home, library, tmp_path):  # noqa: F811
    archive = tmp_path / "PKM"
    archive.mkdir()
    (archive / "Maiden Voyage.md").write_text(NOTE)
    config = ConfigManager()
    config.config["sources"] = {
        "beets": {"main": {"library": str(library), "directory": "/music"}}
    }
    config.config["listenbrainz"] = {"username": "me"}
    config.config["notes"] = {
        "dir": str(tmp_path / "dump/music"),
        "import_from": str(archive),
    }
    config.save_config()
    return tmp_path


@pytest.fixture
def export(tmp_path):
    path = tmp_path / "listenbrainz_me_1700000050.zip"
    raw = {
        "listened_at": 1_700_000_000.0,
        "recording_msid": "m",
        "track_metadata": {
            "artist_name": "Herbie Hancock",
            "track_name": "Dolphin Dance",
        },
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("user.json", '{"username": "me"}')
        archive.writestr("listens/2023/11.jsonl", json.dumps(raw))
    return path


def run(*args, code=0):
    result = CliRunner().invoke(cli, [str(a) for a in args], env={"COLUMNS": "200"})
    assert result.exit_code == code, result.output
    return result.output


def dump(service):
    with sqlite3.connect(service.db_path) as conn:
        return [line for line in conn.iterdump() if "sqlite_sequence" not in line]


def test_whole_path_through_the_commands(home, export, listens):
    assert "Nothing written" in run("notes", "import")
    assert not (home / "dump").exists()
    assert "Copied 1 notes" in run("notes", "import", "--apply")
    assert "1 listens added" in run("history", "import", export)
    output = run("sync")
    assert "3 tracks added" in output
    assert "2 listens added, 3 in total" in output

    service = SyncService()
    before, note = (
        dump(service),
        (home / "dump/music/albums/Maiden Voyage.md").read_bytes(),
    )
    output = run("sync")
    assert "0 tracks added, 0 updated" in output
    assert "0 listens added" in output
    assert dump(service) == before
    assert (home / "dump/music/albums/Maiden Voyage.md").read_bytes() == note

    assert "3 listens (100%)" in run("history", "stats")
    output = run("knowledge", "related", "herbie hancock")
    assert "beets, note" in output
    assert "recommended by" in run("knowledge", "related", "Aunt Jo")
    assert "Close names: Herbie Hancock" in run(
        "knowledge", "related", "herbie", code=1
    )
    assert "Nothing to report" in run("notes", "check")


def test_unavailable_sources_do_not_stop_the_others(home, listens):
    output = run("sync", code=1)
    assert "✓ library" in output
    assert "✗ history: no listenbrainz export" in output
    assert "✗ notes: no notes in" in output


def test_missing_listens_are_reported(home, export, listens, monkeypatch):
    run("history", "import", export)
    monkeypatch.setattr(ListenBrainzHistory, "count", lambda self: 10)
    assert "7 are missing" in run("history", "sync", code=1)


def manual_link():
    data = GraphData()
    ends = [
        data.add_entity(EntityFactory.create_artist(n, id=f"artist:{n}"))
        for n in ("a", "b")
    ]
    data.link(make_relationship(*ends, RelationshipType.INFLUENCED_BY, "manual"))
    return data


def test_rebuild_keeps_history_and_other_origins(home, export, listens):
    run("notes", "import", "--apply")
    run("history", "import", export)
    run("sync")
    service = SyncService()
    graph = KnowledgeGraphDB()
    graph.replace_origin("manual", manual_link())
    links = set(graph.conn.execute("SELECT id FROM relationships").fetchall())
    links = {row[0] for row in links}
    graph.close()
    with HistoryStore() as store:
        heard = list(store.conn.iterdump())
    assert "Rebuilt: 3 tracks, 2 albums" in run("database", "rebuild")
    with HistoryStore() as store:
        assert list(store.conn.iterdump()) == heard
    with sqlite3.connect(service.db_path) as conn:
        assert {row[0] for row in conn.execute("SELECT id FROM relationships")} == links
        assert conn.execute("SELECT COUNT(*) FROM listen_tracks").fetchone()[0] == 3
    names = {
        p.name
        for p in service.db_path.parent.iterdir()
        if not p.name.endswith(("-wal", "-shm"))
    }
    assert names == {"music.db", "music.db.previous", "history.db", "notes-import.json"}


def test_rebuild_keeps_details_from_other_origins(home):
    service = SyncService()
    service.sync_library()
    album = EntityFactory.create_album(
        "Maiden Voyage", id="album:rel", mbid="rel", barcode="123"
    )
    with closing(KnowledgeGraphDB()) as graph:
        graph.add_entity(album, origin="musicbrainz")
    service.rebuild()
    with closing(KnowledgeGraphDB()) as graph:
        assert getattr(graph.get_entity("album:rel"), "barcode", None) == "123"


def test_export_holds_every_track(home, tmp_path, monkeypatch):
    service = SyncService()
    with service.library.db.connection() as conn:
        conn.execute("INSERT INTO albums (id, title) VALUES (1, 'Big')")
        conn.executemany(
            "INSERT INTO tracks (title, album_id) VALUES (?, 1)",
            [(str(i),) for i in range(10_050)],
        )
    path = tmp_path / "all.json"
    run("database", "export", "--output", path)
    assert "10050" in run("database", "export", "--output", path)


def test_failed_rebuild_keeps_the_old_file(home, library):  # noqa: F811
    service = SyncService()
    service.sync_library()
    before = dump(service)
    library.unlink()
    with pytest.raises(SyncError, match="not available"):
        SyncService().rebuild()
    assert dump(service) == before
    assert not service.db_path.with_name("music.db.new").exists()


def test_rebuild_refuses_to_lose_the_notes(home):
    run("notes", "import", "--apply")
    service = SyncService()
    service.sync_library()
    service.sync_notes()
    (home / "dump").rename(home / "gone")
    with pytest.raises(SyncError, match="no notes in"):
        SyncService().rebuild()


def old_database(service, *statements):
    service.db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(service.db_path) as conn:
        for statement in ("CREATE TABLE track_ratings (rating)", *statements):
            conn.execute(statement)


def test_rebuild_replaces_an_old_version(home):
    service = SyncService()
    old_database(service)
    assert "database rebuild" in run("history", "stats", code=1)
    for _ in range(3):
        assert "Rebuilt" in run("database", "rebuild")
    (kept,) = service.db_path.parent.glob("music.db.version-0-*")
    with closing(sqlite3.connect(kept)) as conn:
        assert [row[0] for row in conn.execute("SELECT name FROM sqlite_master")] == [
            "track_ratings"
        ]


def test_rebuild_stops_when_another_version_holds_other_links(home):
    service = SyncService()
    old_database(
        service,
        "CREATE TABLE entity_origins (entity_id, origin)",
        "INSERT INTO entity_origins VALUES (1, 'ai')",
    )
    assert "cannot carry over: ai" in run("database", "rebuild", code=1)


def test_rebuild_never_drops_what_the_user_entered(home):
    service = SyncService()
    old_database(service, "INSERT INTO track_ratings VALUES (5)")
    before = service.db_path.read_bytes()
    assert "track_ratings" in run("database", "rebuild", code=1)
    assert service.db_path.read_bytes() == before
