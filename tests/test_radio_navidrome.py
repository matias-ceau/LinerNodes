import json
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from linernodes.cli.commands import cli
from linernodes.config.config_manager import ConfigManager
from linernodes.radio.navidrome import opinions
from linernodes.radio.store import RadioStore

from .test_radio import home, run  # noqa: F401

SERVED = "/library/beets"


@pytest.fixture
def server(home, tmp_path):  # noqa: F811
    """Navidrome's playlists folder and database, both set in the configuration."""
    folder, database = tmp_path / "lists #1", tmp_path / "navi #1.db"
    folder.mkdir()
    conn = sqlite3.connect(database)
    conn.executescript(
        "CREATE TABLE library (id, path);"
        "CREATE TABLE media_file (id, path, library_id);"
        "CREATE TABLE annotation (item_id, item_type, starred, rating);"
        "INSERT INTO library VALUES (1, '/library');"
    )
    conn.close()
    config = ConfigManager()
    config.set("navidrome", "playlists", str(folder))
    config.set("navidrome", "music", SERVED)
    config.set("navidrome", "database", str(database))
    return folder, database


def rate(
    database: Path, file: str, starred: bool = False, rating: int | None = 0
) -> None:
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO media_file VALUES (?, ?, 1)", (file, file))
        conn.execute(
            "INSERT INTO annotation VALUES (?, 'media_file', ?, ?)",
            (file, starred, rating),
        )
    conn.close()


def as_json(*args: object) -> dict:
    """What a program reads: the standard output alone."""
    result = CliRunner(mix_stderr=False).invoke(
        cli, ["radio", *map(str, args), "--json"]
    )
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_the_playlist_names_the_files_as_navidrome_sees_them(server):
    folder, _ = server
    said = run("navidrome", "--tracks", 3, "--from", "First 1")
    assert '3 tracks in Navidrome, playlist "LinerNodes radio"' in said
    lines = (folder / "linernodes/LinerNodes radio.m3u").read_text().splitlines()
    assert lines[2] == "#PLAYLIST:LinerNodes radio"
    files = [line for line in lines if not line.startswith("#")]
    assert files[0] == f"{SERVED}/First/1 é#.flac"
    assert len(files) == 3 and all(f.startswith(f"{SERVED}/") for f in files)
    with RadioStore() as store:
        assert len(store.last_given()) == 3


def test_each_name_is_a_playlist(server):
    folder, _ = server
    run("navidrome", "--tracks", 1)
    run("navidrome", "--tracks", 1, "--name", "../Soir: jazz/folk")
    run("navidrome", "--tracks", 1)
    found = {f.relative_to(folder).as_posix() for f in folder.rglob("*.m3u")}
    assert found == {
        "linernodes/LinerNodes radio.m3u",
        "linernodes/_Soir_ jazz_folk.m3u",
    }


def test_a_playlist_of_the_owner_is_left_alone(server):
    folder, _ = server
    mine = folder / "linernodes/LinerNodes radio.m3u"
    mine.parent.mkdir()
    mine.write_text("#EXTM3U\nmine.flac\n")
    assert "left alone" in run("navidrome", code=1)
    assert mine.read_text() == "#EXTM3U\nmine.flac\n"
    with RadioStore() as store:
        assert not store.last_given()


def test_without_settings_it_says_what_to_set(home):  # noqa: F811
    assert "config set navidrome playlists" in run("navidrome", code=1)


def test_hearts_and_stars(server):
    _, database = server
    rate(database, "beets/a.flac", starred=True)
    rate(database, "beets/b.flac", rating=4)
    rate(database, "beets/c.flac", rating=1)
    rate(database, "beets/d.flac", starred=True, rating=1)
    rate(database, "beets/e.flac", rating=3)
    rate(database, "beets/f.flac", starred=True, rating=None)
    rate(database, "beets-old/g.flac", starred=True)
    before = database.read_bytes()
    liked, banned = opinions(database, SERVED + "/")
    assert (liked, banned) == ({"a.flac", "b.flac", "f.flac"}, {"c.flac", "d.flac"})
    assert database.read_bytes() == before


def test_one_star_on_the_phone_is_a_ban(server):
    _, database = server
    for number in (1, 2):
        rate(database, f"beets/First/{number} é#.flac", rating=1)
    titles = {t["title"] for t in as_json("plan", "--tracks", 20)["tracks"]}
    assert titles and not titles & {"First 1", "First 2"}


def test_a_database_that_cannot_be_read_does_not_stop_the_radio(server):
    _, database = server
    database.unlink()
    result = CliRunner(mix_stderr=False).invoke(
        cli, ["radio", "plan", "--tracks", "1", "--json"]
    )
    assert result.exit_code == 0
    assert "cannot be read" in result.stderr
    assert json.loads(result.stdout)["tracks"]
    assert not database.exists()


def test_what_a_program_reads(server):
    said = as_json("navidrome", "--tracks", 2, "--from", "First 1")
    assert said["playlist"] == "LinerNodes radio"
    first = said["tracks"][0]
    assert (first["id"], first["title"], first["owned"]) == ("rec11", "First 1", True)
    assert first["why"] == "To start with, as you asked."
    assert first["file"] == "First/1 é#.flac"


def test_an_opinion_on_a_track_that_is_not_playing(server):
    assert "Never again: First 1 – Leader" in run("ban", "--track", "rec11")
    assert "Liked: First 2" in run("like", "--track", "First/2 é#.flac")
    with RadioStore() as store:
        store.offered(1, [("spotify:track:x", "Far", "Away", "tie", "why")])
    assert "Liked: Away – Far" in run("like", "--track", "spotify:track:x")
    assert "No track has the id nope" in run("like", "--track", "nope", code=1)
    with RadioStore() as store:
        assert store.opinions() == {
            "rec11": "ban",
            "rec12": "like",
            "spotify:track:x": "like",
        }
