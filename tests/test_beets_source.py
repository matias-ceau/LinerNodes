import sqlite3

import pytest

from linernodes.backend.database.models import DatabaseManager
from linernodes.config.config_manager import ConfigManager
from linernodes.knowledge_graph.graph_db import KnowledgeGraphDB, NameRank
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


def change(library, *statements):
    conn = sqlite3.connect(library)
    for statement in statements:
        conn.execute(statement)
    conn.commit()
    conn.close()


def test_reused_album_number_does_not_inherit_old_tracks(manager, library):
    manager.sync_source("beets")
    change(
        library,
        "DELETE FROM items WHERE album_id = 2",
        "UPDATE albums SET album = 'New', albumartist = 'Other', mb_albumid = 'new' WHERE id = 2",
    )
    conn = sqlite3.connect(library)
    add(
        conn,
        "items",
        id=9,
        album_id=2,
        path=b"/m/9.flac",
        title="Fresh",
        artist="Other",
        mb_releasetrackid="rt9",
    )
    conn.commit()
    conn.close()
    manager.sync_source("beets")
    with manager.db_manager.db.connection() as conn:
        rows = conn.execute(
            "SELECT t.title, a.title FROM tracks t JOIN albums a ON a.id = t.album_id ORDER BY 1"
        )
        assert [tuple(r) for r in rows] == [
            ("Dolphin Dance", "Maiden Voyage"),
            ("Fresh", "New"),
        ]


def test_album_without_tracks_leaves(manager, library):
    manager.sync_source("beets")
    change(
        library,
        "DELETE FROM items WHERE album_id = 2",
        "DELETE FROM albums WHERE id = 2",
    )
    assert manager.sync_source("beets")["tracks_removed"] == 2
    assert manager.db_manager.get_stats()["albums"] == 1


def test_one_wrong_tag_does_not_split_an_artist(manager, library):
    conn = sqlite3.connect(library)
    for number, identifier in (
        (10, "sm"),
        (11, "sm"),
        (12, "rc"),
    ):  # the last one is a tagging mistake
        add(
            conn,
            "items",
            id=number,
            album_id=1,
            path=b"/m/%d" % number,
            title="x",
            artist="Someone Else",
            artists="Someone Else",
            mb_artistids=identifier,
            mb_releasetrackid=str(number),
        )
    for number in (13, 14):
        add(
            conn,
            "items",
            id=number,
            album_id=1,
            path=b"/m/%d" % number,
            title="x",
            artist="Ron Carter",
            artists="Ron Carter",
            mb_artistids="rc",
            mb_releasetrackid=str(number),
        )
    conn.commit()
    conn.close()
    manager.sync_source("beets")
    graph = KnowledgeGraphDB()
    composers = {
        r.target_id
        for r in graph.get_relationships("album:rel")
        if r.role == "composer"
    }
    assert composers == {"artist:rc", "artist:sm"}


def test_two_sources_of_one_type_are_refused(library):
    config = ConfigManager()
    source = {"library": str(library)}
    config.config["sources"] = {"beets": {"main": source, "other": source}}
    manager = SourceManager(config, DatabaseManager())
    assert "only one beets source" in manager.sync_source("beets_main")["error"]


def test_the_library_says_how_it_most_often_calls_an_artist(library):
    conn = sqlite3.connect(library)
    add(
        conn,
        "items",
        id=9,
        album_id=1,
        path=b"/m/9.flac",
        title="Duo",
        artist="Herbie",
        artists="Herbie",
        mb_artistids="hh",
        mb_trackid="r9",
        mb_releasetrackid="rt9",
    )
    conn.commit()
    conn.close()
    names = BeetsSource("beets_main", {"library": str(library)}).graph_data().names
    assert names["artist:hh", "Herbie Hancock"][0] == NameRank.LIBRARY
    assert names["artist:hh", "Herbie"] == [NameRank.ALSO, 1]
    # How often the library says a name is what chooses between two of them.
    assert names["artist:hh", "Herbie Hancock"][1] > 1
    assert names["artist:rc", "Ron Carter"][0] == NameRank.LIBRARY
    # Somebody without an ID is their name: there is nothing to choose.
    assert not [key for key in names if key[0].startswith("artist:name:")]


def test_a_name_in_another_script_does_not_stand_before_a_readable_one(library):
    conn = sqlite3.connect(library)
    conn.execute("UPDATE albums SET albumartist = '吉村弘'")
    conn.execute(
        "UPDATE items SET artist = '吉村弘', artists = '吉村弘', mb_artistids = 'hh'"
    )
    conn.commit()
    conn.close()
    names = BeetsSource("beets_main", {"library": str(library)}).graph_data().names
    assert names["artist:hh", "吉村弘"][0] == NameRank.ALSO
