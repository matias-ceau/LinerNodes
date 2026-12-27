import sqlite3

import pytest

from linernodes.backend.database.models import DatabaseManager
from linernodes.config.config_manager import ConfigManager
from linernodes.knowledge_graph.graph_db import KnowledgeGraphDB
from linernodes.sources.beets_source import _ALBUM_COLUMNS, _ITEM_COLUMNS, BeetsSource
from linernodes.sources.source_manager import SourceManager

SEP = "\\\u2400"


@pytest.fixture
def library(tmp_path):
    path = tmp_path / "library.db"
    conn = sqlite3.connect(path)
    for table, columns in (("items", _ITEM_COLUMNS), ("albums", _ALBUM_COLUMNS)):
        conn.execute(f"CREATE TABLE {table} ({', '.join(columns)})")
    add(
        conn,
        "albums",
        id=1,
        album="Maiden Voyage",
        albumartist="Herbie Hancock",
        mb_albumartistid="hh",
        mb_albumartistids="hh",
        mb_albumid="rel",
        label="Blue Note",
        genres=f"Jazz{SEP}Hard Bop",
        original_year=1965,
    )
    add(
        conn,
        "albums",
        id=2,
        album="Maiden Voyage",
        albumartist="Herbie Hancock",
        mb_albumartistid="hh",
        mb_albumartistids="hh",
        mb_albumid="rel",
    )
    add(
        conn,
        "items",
        id=1,
        album_id=1,
        path=b"Herbie/1.flac",
        title="Dolphin Dance",
        artist="Herbie Hancock & Ron Carter",
        artists=f"Herbie Hancock{SEP}Ron Carter",
        mb_artistids=f"hh{SEP}rc",
        mb_trackid="rec",
        mb_releasetrackid="rt1",
        length=60.4,
        composers=f"Ron Carter{SEP}Someone Else",
    )
    add(
        conn,
        "items",
        id=2,
        album_id=2,
        path=b"/m/2.flac",
        title="Dolphin Dance",
        artist="Herbie Hancock",
        artists="Herbie Hancock",
        mb_artistids="hh",
        mb_trackid="rec",
        mb_releasetrackid="same",
    )
    add(
        conn,
        "items",
        id=3,
        album_id=2,
        path=b"/m/3\xff.flac",
        title="Dolphin Dance",
        artist="Herbie Hancock",
        artists="Herbie Hancock",
        mb_artistids="hh",
        mb_trackid="rec",
        mb_releasetrackid="same",
    )
    conn.commit()
    conn.close()
    return path


def add(conn, table, **values):
    conn.execute(
        f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
        tuple(values.values()),
    )


@pytest.fixture
def manager(library):
    config = ConfigManager()
    config.config["sources"] = {"beets": {"main": {"library": str(library)}}}
    return SourceManager(config, DatabaseManager())


def test_every_copy_is_imported(manager):
    result = manager.sync_source("beets")
    assert (result["status"], result["tracks_added"]) == ("success", 3)
    stats = manager.db_manager.get_stats()
    assert (stats["albums"], stats["tracks"]) == (2, 3)


def test_relative_paths_start_at_the_music_folder(library):
    source = BeetsSource("beets_main", {"library": str(library), "directory": "/music"})
    assert [t.source_url for t in source.scan_tracks()] == [
        "file:///music/Herbie/1.flac",
        "file:///m/2.flac",
        "file:///m/3%FF.flac",
    ]


def test_second_sync_changes_nothing(manager):
    manager.sync_source("beets")
    result = manager.sync_source("beets")
    assert result["tracks_unchanged"] == 3
    assert not any(
        result[k]
        for k in (
            "tracks_added",
            "tracks_updated",
            "tracks_removed",
            "links_added",
            "links_removed",
        )
    )


def test_changes_and_removals_are_followed(manager, library):
    manager.sync_source("beets")
    conn = sqlite3.connect(library)
    conn.execute("UPDATE items SET title = 'Renamed' WHERE id = 1")
    conn.execute("DELETE FROM items WHERE id = 2")
    conn.commit()
    conn.close()
    result = manager.sync_source("beets")
    # Track 3 is now the only one with its release-track ID, which becomes its identity.
    assert result["tracks_updated"] == 1
    assert manager.db_manager.search_music("Renamed")
    assert manager.db_manager.get_stats()["available_tracks"] == 2


def test_links_name_their_origin(manager):
    manager.sync_source("beets")
    graph = KnowledgeGraphDB()
    links = {
        (r.relationship_type.value, r.role, r.target_id)
        for r in graph.get_relationships("album:rel")
    }
    assert ("performed_by", "", "artist:hh") in links
    assert ("has_genre", "", "genre:name:hardbop") in links
    assert ("released_by", "", "label:name:bluenote") in links
    assert ("contributor", "composer", "artist:rc") in links, (
        "a known name should use its MusicBrainz ID"
    )
    assert ("contributor", "composer", "artist:name:someoneelse") in links
    assert {r.origin for r in graph.get_relationships("artist:rc")} == {"beets"}


def test_graph_shows_genres_and_labels(manager):
    manager.sync_source("beets")
    data = manager.db_manager.get_graph_data_bulk()
    assert {n["type"] for n in data["nodes"]} >= {
        "album",
        "artist",
        "genre",
        "label",
        "track",
    }


def test_library_is_never_written(manager, library):
    before = library.read_bytes()
    manager.sync_source("beets")
    assert library.read_bytes() == before


def test_missing_column_is_reported(tmp_path):
    path = tmp_path / "other.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE items (id, title)")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="mb_trackid"):
        list(BeetsSource("beets_main", {"library": str(path)}).scan_tracks())
