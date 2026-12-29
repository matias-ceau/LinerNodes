import json
import re
import sqlite3
import zipfile
from contextlib import closing

import pytest
from click.testing import CliRunner

from linernodes.cli.commands import cli
from linernodes.config.config_manager import ConfigManager
from linernodes.history import HistoryError, HistoryStore, Listen, ListenBrainzHistory
from linernodes.history.base import HistoryPage
from linernodes.history.heard import read_plays
from linernodes.knowledge_graph.graph_db import (
    GraphData,
    KnowledgeGraphDB,
    make_relationship,
)
from linernodes.knowledge_graph.models import EntityFactory, RelationshipType
from linernodes.services.sync_service import SyncError, SyncService

from .fake_listens import (
    ACCOUNT,
    IN_2019,
    IN_2020,
    IN_2023,
    hear,  # noqa: F401
    match,
    mbid,
    play,
    plays,
    remember,
)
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


# The music heard but not owned

VOYAGE, HERBIE, RON = mbid(1), mbid(2), mbid(3)
SAFARI, HOMEWORK = mbid(31), mbid(32)
AIR, DAFT, GEORGE = mbid(41), mbid(42), mbid(43)
OWNED = match(VOYAGE, (HERBIE, "Herbie Hancock"), recording="rec")
MATCHED_SAFARI = match(SAFARI, (AIR, "Air"))
MATCHED_HOMEWORK = match(HOMEWORK, (DAFT, "Daft Punk"))


@pytest.fixture
def shelf(home, library):  # noqa: F811
    """The library, its album and artists under real MusicBrainz IDs, already synchronized."""
    with closing(sqlite3.connect(library)) as conn, conn:
        conn.execute("UPDATE albums SET mb_albumid = ?", (VOYAGE,))
        conn.execute(
            "UPDATE albums SET mb_albumartistid = ?, mb_albumartistids = ?",
            (HERBIE, HERBIE),
        )
        for old, new in (("hh", HERBIE), ("rc", RON)):
            conn.execute(
                "UPDATE items SET mb_artistids = REPLACE(mb_artistids, ?, ?)",
                (old, new),
            )
    SyncService().sync_library()
    return home


def known_as(origin: str) -> set[str]:
    with closing(KnowledgeGraphDB()) as graph:
        rows = graph.conn.execute(
            "SELECT entity_id FROM entity_origins WHERE origin = ?", (origin,)
        )
        return {row[0] for row in rows}


def heard_rows() -> dict[str, tuple[int, int, int]]:
    with closing(KnowledgeGraphDB()) as graph:
        rows = graph.conn.execute(
            "SELECT entity_id, listens, first_at, last_at FROM entity_listens"
        )
        return {row[0]: tuple(row[1:]) for row in rows}


def top(*options: str) -> list[tuple[int, str, int, int, int, str]]:
    """The lines of `history top`: rank, name, listens, first year, last year, owned or not."""
    found = []
    for line in run("history", "top", *options).splitlines():
        cells = re.fullmatch(
            r" *(\d+)\. (.+): ([\d,]+) listens?, (\d{4})(?:-(\d{4}))?, (not owned|owned)",
            line,
        )
        if cells:
            rank, name, listens, first, last, owned = cells.groups()
            count = int(listens.replace(",", ""))
            found.append(
                (int(rank), name, count, int(first), int(last or first), owned)
            )
    return found


def several_years() -> list[Listen]:
    dance = {"title": "Dolphin Dance", "artist": "Herbie Hancock"}
    return [
        *plays(4, IN_2019, OWNED, "Maiden Voyage", **dance),
        *plays(1, IN_2023, OWNED, "Maiden Voyage", **dance),
        *plays(3, IN_2019, MATCHED_HOMEWORK, "Homework"),
        *plays(4, IN_2020, MATCHED_SAFARI, "Moon Safari"),
    ]


def test_the_history_step_writes_the_heard_music_and_how_much(shelf, hear):  # noqa: F811
    hear(*several_years())
    assert known_as("listenbrainz") == {
        f"album:{SAFARI}",
        f"album:{HOMEWORK}",
        f"artist:{AIR}",
        f"artist:{DAFT}",
        f"artist:{HERBIE}",
    }
    assert heard_rows() == {
        f"album:{VOYAGE}": (5, IN_2019, IN_2023),
        f"artist:{HERBIE}": (5, IN_2019, IN_2023),
        f"album:{SAFARI}": (4, IN_2020, IN_2020 + 3),
        f"artist:{AIR}": (4, IN_2020, IN_2020 + 3),
        f"album:{HOMEWORK}": (3, IN_2019, IN_2019 + 2),
        f"artist:{DAFT}": (3, IN_2019, IN_2019 + 2),
    }


def test_how_much_was_heard_is_computed_again_at_each_sync(shelf, hear):  # noqa: F811
    hear(*plays(3, IN_2020, MATCHED_SAFARI, "Moon Safari"))
    hear(play(IN_2023, MATCHED_SAFARI, "Moon Safari"))
    assert heard_rows() == {
        f"album:{SAFARI}": (4, IN_2020, IN_2023),
        f"artist:{AIR}": (4, IN_2020, IN_2023),
    }
    # What leaves the graph leaves the table.
    ConfigManager().set("listenbrainz", "min_listens", 5)
    hear()
    assert heard_rows() == {}
    assert known_as("listenbrainz") == set()


def test_importing_an_export_puts_the_heard_music_in_the_graph(shelf):
    path = shelf / "listenbrainz_me_1700000050.zip"
    lines = [
        json.dumps(listen.raw)
        for listen in plays(3, IN_2020, MATCHED_SAFARI, "Moon Safari")
    ]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("user.json", '{"username": "me"}')
        archive.writestr("listens/2020/9.jsonl", "\n".join(lines))
    run("history", "import", path)
    assert known_as("listenbrainz") == {f"album:{SAFARI}", f"artist:{AIR}"}
    assert heard_rows()[f"album:{SAFARI}"] == (3, IN_2020, IN_2020 + 2)


def test_a_second_sync_gives_the_same_graph(shelf, hear):  # noqa: F811
    run("notes", "import", "--apply")
    hear(*several_years())
    run("sync")
    before = dump(SyncService())
    assert heard_rows()
    run("sync")
    assert dump(SyncService()) == before


def test_the_threshold_is_a_setting(shelf, hear):  # noqa: F811
    run("config", "set", "listenbrainz", "min_listens", "1")
    hear(play(IN_2020, MATCHED_SAFARI, "Moon Safari"))
    assert known_as("listenbrainz") == {f"album:{SAFARI}", f"artist:{AIR}"}


@pytest.mark.parametrize("least", [0, -1])
def test_a_threshold_below_one_is_refused(shelf, hear, least):  # noqa: F811
    hear(play(IN_2020, MATCHED_SAFARI, "Moon Safari"))
    ConfigManager().set("listenbrainz", "min_listens", least)
    assert "listenbrainz.min_listens" in run("history", "sync", code=1)
    (line,) = [x for x in run("sync", code=1).splitlines() if "✗ history" in x]
    assert "listenbrainz.min_listens" in line


def test_sync_ends_its_history_line_with_what_is_heard_but_not_owned(shelf, hear):  # noqa: F811
    run("notes", "import", "--apply")
    hear(
        *several_years(),
        *plays(3, IN_2023, match(None, (GEORGE, "George Coleman"))),
        *plays(3, IN_2023, match(None, (RON, "Ron Carter")), title="Two"),
    )
    (line,) = [x for x in run("sync").splitlines() if "✓ history" in x]
    # Herbie Hancock and Ron Carter were heard as much, and are of the library.
    assert line.endswith(
        "0 listens added, 18 in total, 2 albums and 3 artists heard but not owned"
    )


def test_large_numbers_of_the_history_line_are_readable(shelf, hear):  # noqa: F811
    ConfigManager().set("listenbrainz", "min_listens", 1)
    listens = [
        play(IN_2020 + i, match(mbid(5000 + i), (AIR, "Air")), f"Album {i}")
        for i in range(1234)
    ]
    message = hear(*listens)
    assert ", 1,234 albums and " in message


def test_the_heard_music_is_computed_when_listenbrainz_cannot_be_reached(
    shelf, monkeypatch
):
    def down(self, before):
        raise HistoryError("ListenBrainz cannot be reached: HTTP 500")

    monkeypatch.setattr(ListenBrainzHistory, "fetch", down)
    monkeypatch.setattr("linernodes.history.base.time.time", lambda: IN_2023 + 1000)
    remember(*plays(3, IN_2020, MATCHED_SAFARI, "Moon Safari"))
    assert "cannot be reached" in run("history", "sync", code=1)
    assert known_as("listenbrainz") == {f"album:{SAFARI}", f"artist:{AIR}"}
    assert heard_rows()[f"artist:{AIR}"] == (3, IN_2020, IN_2020 + 2)


def test_the_heard_music_only_adds_listens_to_the_history(shelf, hear):  # noqa: F811
    remember(*several_years(), play(IN_2020 + 50))

    def state() -> tuple[list, set]:
        with HistoryStore() as store:
            tables = store.conn.execute("SELECT * FROM sqlite_master").fetchall()
            listens = store.conn.execute("SELECT * FROM listens").fetchall()
        return [tuple(row) for row in tables], {tuple(row) for row in listens}

    tables, listens = state()
    hear(play(IN_2023 + 50, MATCHED_SAFARI, "Moon Safari"))
    assert known_as("listenbrainz")
    after_tables, after = state()
    assert after_tables == tables
    assert listens < after and len(after) == len(listens) + 1


def test_the_heard_music_writes_no_note(shelf, hear):  # noqa: F811
    run("notes", "import", "--apply")
    folder = shelf / "dump/music"

    def notes() -> dict[str, tuple[bytes, int]]:
        return {
            str(path.relative_to(folder)): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in folder.rglob("*")
            if path.is_file()
        }

    before = notes()
    assert list(before) == ["albums/Maiden Voyage.md"]
    hear(*several_years())
    run("sync")
    assert known_as("listenbrainz")
    assert notes() == before


def test_rebuild_gives_the_heard_music_again(shelf, hear):  # noqa: F811
    hear(*several_years())
    before = heard_rows(), known_as("listenbrainz")
    assert all(before)
    run("database", "rebuild")
    assert (heard_rows(), known_as("listenbrainz")) == before


def test_rebuild_from_another_version_does_not_stop_at_the_heard_music(home):
    # The history gives it again: nothing would be lost.
    old_database(
        SyncService(),
        "CREATE TABLE entity_origins (entity_id, origin)",
        "INSERT INTO entity_origins VALUES (1, 'listenbrainz')",
        "CREATE TABLE relationships (id, origin, reference)",
        f"INSERT INTO relationships VALUES (1, 'listenbrainz', '{SAFARI}')",
    )
    assert "Rebuilt" in run("database", "rebuild")


def test_history_top_shows_the_most_heard_artists(shelf, hear):  # noqa: F811
    hear(*several_years())
    assert top() == [
        (1, "Herbie Hancock", 5, 2019, 2023, "owned"),
        (2, "Air", 4, 2020, 2020, "not owned"),
        (3, "Daft Punk", 3, 2019, 2019, "not owned"),
    ]


def test_history_top_shows_the_most_heard_albums(shelf, hear):  # noqa: F811
    hear(*several_years())
    assert top("--albums") == [
        (1, "Maiden Voyage", 5, 2019, 2023, "owned"),
        (2, "Moon Safari", 4, 2020, 2020, "not owned"),
        (3, "Homework", 3, 2019, 2019, "not owned"),
    ]


def test_history_top_can_leave_out_what_the_library_holds(shelf, hear):  # noqa: F811
    hear(*several_years())
    assert [line[1] for line in top("--not-owned")] == ["Air", "Daft Punk"]
    albums = top("--albums", "--not-owned")
    assert [line[1] for line in albums] == ["Moon Safari", "Homework"]
    # The limit counts the lines shown, not those left out.
    assert [line[1] for line in top("--not-owned", "--limit", "1")] == ["Air"]


def test_history_top_shows_twenty_lines_unless_told_otherwise(shelf, hear):  # noqa: F811
    hear(
        *(
            listen
            for i in range(21)
            for listen in plays(
                3, IN_2020 + 10 * i, match(None, (mbid(100 + i), f"Player {i}"))
            )
        )
    )
    assert len(top()) == 20
    assert len(top("--limit", "50")) == 21
    assert len(top("--limit", "2")) == 2


def test_an_artist_is_owned_by_a_track_and_not_by_a_credit(shelf, hear):  # noqa: F811
    # Ron Carter plays on a track of the library; MusicBrainz alone names George Coleman.
    with closing(KnowledgeGraphDB()) as graph:
        george = EntityFactory.create_artist(
            "George Coleman", id=f"artist:{GEORGE}", mbid=GEORGE
        )
        graph.add_entity(george, origin="musicbrainz")
    hear(
        *plays(2, IN_2020, match(SAFARI, (RON, "Ron Carter")), "Moon Safari"),
        play(IN_2023, match(SAFARI, (GEORGE, "George Coleman")), "Moon Safari"),
    )
    assert [(line[1], line[5]) for line in top()] == [
        ("Ron Carter", "owned"),
        ("George Coleman", "not owned"),
    ]


def test_history_top_reads_the_graph_only(shelf, hear):  # noqa: F811
    hear(*several_years())
    before = top()
    history = SyncService().db_path.with_name("history.db")
    history.rename(history.with_name("elsewhere"))
    assert before and top() == before
    assert not history.exists()


def test_history_top_says_when_there_is_nothing_yet(shelf, hear):  # noqa: F811
    hear()
    assert heard_rows() == {}
    for options in ((), ("--albums",)):
        assert " yet" in run("history", "top", *options)


def test_history_stats_counts_the_listens_not_placed(shelf, hear):  # noqa: F811
    hear(*several_years(), *plays(7, IN_2023 + 50))
    (line,) = [x for x in run("history", "stats").splitlines() if "not placed" in x]
    assert re.search(r"\b7\b", line)


def test_history_top_prints_exactly_these_lines(shelf, hear):  # noqa: F811
    hear(
        *plays(1200, IN_2019, OWNED, "Maiden Voyage"),
        play(IN_2023, OWNED, "Maiden Voyage", title="Last"),
        # As many listens: by name, whatever the IDs.
        *plays(4, IN_2020, match(None, (mbid(90), "Alpha"))),
        *plays(4, IN_2020 + 10, match(None, (mbid(80), "Beta"))),
        *(
            listen
            for i in range(9)
            for listen in plays(3, IN_2020 + 100 + 10 * i, match(None, (mbid(70 - i), "Same")))
        ),
    )  # fmt: skip
    lines = run("history", "top").splitlines()
    assert lines[:4] == [
        "  1. Herbie Hancock: 1,201 listens, 2019-2023, owned",
        "  2. Alpha: 4 listens, 2020, not owned",
        "  3. Beta: 4 listens, 2020, not owned",
        "  4. Same: 3 listens, 2020, not owned",
    ]
    assert lines[9] == " 10. Same: 3 listens, 2020, not owned"
    assert len(lines) == 12
    lines = run("history", "top", "--not-owned", "--limit", "2").splitlines()
    assert lines == [
        "  1. Alpha: 4 listens, 2020, not owned",
        "  2. Beta: 4 listens, 2020, not owned",
    ]


def test_history_top_orders_namesakes_by_id(shelf, hear):  # noqa: F811
    hear(
        *plays(3, IN_2023, match(None, (mbid(72), "Same"))),
        *plays(3, IN_2019, match(None, (mbid(71), "Same")), title="Two"),
    )
    assert run("history", "top").splitlines() == [
        "  1. Same: 3 listens, 2019, not owned",
        "  2. Same: 3 listens, 2023, not owned",
    ]


def test_history_top_writes_one_listen_in_the_singular(shelf, hear):  # noqa: F811
    hear(play(IN_2020, OWNED))
    line = "  1. Maiden Voyage: 1 listen, 2020, owned\n"
    assert run("history", "top", "--albums") == line
    assert run("history", "top", "--albums", "--not-owned") == (
        "Everything heard is in the library.\n"
    )


def test_history_top_without_anything_heard(shelf, hear):  # noqa: F811
    hear()
    for options in ((), ("--albums",), ("--not-owned",)):
        assert run("history", "top", *options) == "Nothing heard yet.\n"


@pytest.mark.parametrize("limit", ["0", "-1"])
def test_history_top_refuses_a_limit_below_one(shelf, limit):
    assert "--limit" in run("history", "top", "--limit", limit, code=2)


def test_history_stats_gives_the_listens_not_placed_exactly(shelf, hear):  # noqa: F811
    said = " listens not placed (no ListenBrainz match, no owned track)"
    hear(play(IN_2020, OWNED))
    assert f"0{said}" in run("history", "stats").splitlines()
    hear(*plays(1234, IN_2020 + 1, title="Unknown"))
    assert f"1,234{said}" in run("history", "stats").splitlines()


@pytest.mark.parametrize("least", ["many", "2.5", 2.5, "", None, float("nan")])
def test_a_threshold_that_is_not_a_number_is_refused(shelf, hear, least):  # noqa: F811
    hear(play(IN_2020, MATCHED_SAFARI, "Moon Safari"))
    ConfigManager().set("listenbrainz", "min_listens", least)
    assert "listenbrainz.min_listens" in run("history", "sync", code=1)
    (line,) = [x for x in run("sync", code=1).splitlines() if "✗ history" in x]
    assert "listenbrainz.min_listens" in line


def test_a_threshold_of_one_can_come_from_the_environment(shelf, hear, monkeypatch):  # noqa: F811
    monkeypatch.setenv("LINERNODES_LISTENBRAINZ_MIN_LISTENS", "1")
    hear(play(IN_2020, MATCHED_SAFARI, "Moon Safari"))
    assert known_as("listenbrainz") == {f"album:{SAFARI}", f"artist:{AIR}"}


def test_importing_says_what_it_said_and_reaches_the_graph(shelf):
    path = shelf / "listenbrainz_me_1700000050.zip"
    heard = [*plays(3, IN_2020, MATCHED_SAFARI, "Moon Safari"), play(IN_2023, OWNED)]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("user.json", '{"username": "me"}')
        archive.writestr("listens/1.jsonl", "\n".join(json.dumps(x.raw) for x in heard))
    said = "4 listens added, 4 in total, 1 of owned tracks\n"
    assert run("history", "import", path) == said
    assert known_as("listenbrainz") == {f"album:{SAFARI}", f"artist:{AIR}"}
    assert set(heard_rows()) == {
        *(f"album:{x}" for x in (SAFARI, VOYAGE)),
        *(f"artist:{x}" for x in (AIR, HERBIE)),
    }


def test_a_note_does_not_mean_somebody_only_heard(shelf, hear):  # noqa: F811
    # Else enrich would ask about them, as about anybody a note names.
    (shelf / "PKM/Maiden Voyage.md").write_text(
        NOTE.replace("Aunt Jo", "Air") + "personnel:: [[Air]]\n"
    )
    run("notes", "import", "--apply")
    hear(*plays(3, IN_2020, MATCHED_SAFARI, "Moon Safari"))
    run("sync")
    assert "artist:name:air" in known_as("note")
    assert f"artist:{AIR}" not in known_as("note")


def test_a_file_made_before_this_step_learns_the_artist_of_each_track(shelf, hear):  # noqa: F811
    service = SyncService()
    with closing(sqlite3.connect(service.db_path)) as conn, conn:
        conn.execute("ALTER TABLE tracks DROP COLUMN artist_mbid")
    run("sources", "sync", "beets")
    with closing(sqlite3.connect(service.db_path)) as conn:
        rows = conn.execute("SELECT artist_mbid FROM tracks ORDER BY id").fetchall()
    # The first is credited to two artists.
    assert rows == [(None,), (HERBIE,), (HERBIE,)]


# A stored listen cannot be corrected: whatever it holds stops no command


@pytest.mark.parametrize(
    "raw",
    [
        "{bad",
        *(
            json.dumps({"track_metadata": {"mbid_mapping": matched}})
            for matched in (
                5,
                {"artists": 5},
                {"artists": True},
                {"artist_mbids": 3},
                {"artists": [{"artist_mbid": AIR, "artist_credit_name": 7}]},
                {"artists": [None, 5, "Air"]},
                {"release_mbid": {}, "artists": [{"artist_mbid": 5}]},
            )
        ),
    ],
)
def test_a_malformed_listen_stops_no_command(shelf, hear, raw):  # noqa: F811
    run("notes", "import", "--apply")
    hear(*several_years(), play(IN_2023 + 50, title="Odd"))
    with HistoryStore() as store, store.conn:
        store.conn.execute("UPDATE listens SET raw = ? WHERE title = 'Odd'", (raw,))
    output = run("sync")
    assert output.count("✓") == 4
    assert "listens not placed" in run("history", "stats")
    assert top("--albums")[0][1] == "Maiden Voyage"
    assert "Rebuilt" in run("database", "rebuild")
    assert heard_rows()[f"album:{SAFARI}"] == (4, IN_2020, IN_2020 + 3)


def test_a_time_that_is_none_stops_no_command(shelf, hear):  # noqa: F811
    hear(play(IN_2020 * 1_000_000_000, MATCHED_SAFARI), play(IN_2020, OWNED))
    assert " to ?" in run("history", "stats")
    hear(play(IN_2020 * 1_000_000_000, OWNED, title="Two"))
    assert run("history", "top") == ("  1. Herbie Hancock: 2 listens, 2020-?, owned\n")


def test_the_credits_step_leaves_the_counts_alone_when_the_threshold_is_none(
    shelf,
    hear,  # noqa: F811
):
    hear(*several_years())
    before = heard_rows(), known_as("listenbrainz")
    ConfigManager().set("listenbrainz", "min_listens", 0)
    results = {result.name: result for result in SyncService().sync()}
    assert not results["history"].ok
    assert results["credits"].ok, results["credits"].message
    assert (heard_rows(), known_as("listenbrainz")) == before


def test_the_credits_step_without_a_history_makes_none(shelf, hear):  # noqa: F811
    hear(*several_years())
    before = heard_rows()
    history = SyncService().db_path.with_name("history.db")
    history.unlink()
    SyncService().sync_credits()
    assert not history.exists()
    assert heard_rows() == before


def test_the_graph_is_drawn_again_once_the_heard_music_is_written(shelf, hear):  # noqa: F811
    hear()
    service = SyncService()
    cache = service.library.get_graph_cache_path()
    service.library.get_graph_data_bulk_cached()
    assert cache.exists()
    with HistoryStore() as store:
        store.add(ACCOUNT, several_years())
        service._write_heard(read_plays(store), 3)
    assert not cache.exists()


def test_history_top_writes_a_name_on_one_line(shelf, hear):  # noqa: F811
    hear(*plays(3, IN_2020, match(None, (AIR, "Air\n  and\tothers"))))
    line = "  1. Air and others: 3 listens, 2020, not owned\n"
    assert run("history", "top") == line
