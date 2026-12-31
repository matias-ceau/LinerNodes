import http.client
import json
import threading
from contextlib import contextmanager

import pytest
from click.testing import CliRunner

from linernodes.cli.commands import cli
from linernodes.config.config_manager import ConfigManager
from linernodes.radio import live
from linernodes.radio.chooser import Choice
from linernodes.radio.host import subjects
from linernodes.radio.local import Item
from linernodes.radio.playlist import Spoken
from linernodes.radio.store import RadioStore

from .test_radio import home, run, shelf_of, track  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_navidrome import server  # noqa: F401
from .test_radio_spotify import account, listened, spotify_shelf, web  # noqa: F401

VOICE = "0123456789abcdef.mp3"


def program(folder) -> dict:
    return json.loads((folder / live.PROGRAM).read_text())


@contextmanager
def serving(folder, say=lambda identity, says: None, **more):
    running = live.server(folder, 0, say, **more)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()

    def ask(method: str, path: str, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", running.server_port)
        connection.request(method, path, body, headers)
        answer = connection.getresponse()
        return answer.status, answer.read()

    ask.running = running  # type: ignore[attr-defined]
    try:
        yield ask
    finally:
        running.shutdown()
        running.server_close()


def test_the_program_says_what_each_piece_comes_after(home, tmp_path):  # noqa: F811
    shelf = shelf_of()
    choices = [Choice(track(shelf, t), "genre", "") for t in ("First 1", "Second 1")]
    voices = tmp_path / "voices"
    voices.mkdir()
    for name in (VOICE, "old.mp3"):
        (voices / name).write_bytes(b"x")
    live.save(tmp_path, choices, {1: Spoken(f"voices/{VOICE}", "", 9)}, {1: "Hello"}, 5)
    first, second = program(tmp_path)["tracks"]
    assert first["voice"] is None and first["after_title"] is None
    assert (second["voice"], second["text"]) == (VOICE, "Hello")
    assert second["after_title"] == "First 1"
    assert [f.name for f in voices.iterdir()] == [VOICE]


def test_the_server_gives_only_what_the_app_needs(home, tmp_path):  # noqa: F811
    shelf = shelf_of()
    live.save(tmp_path, [Choice(track(shelf, "First 1"), "start", "")], {}, {}, 5)
    (tmp_path / "voices").mkdir()
    (tmp_path / "voices" / VOICE).write_bytes(b"sound")
    (tmp_path / "secret.mp3").write_bytes(b"no")
    said = []
    with serving(tmp_path, lambda *what: said.append(what)) as ask:
        assert ask("GET", f"/voices/{VOICE}") == (200, b"sound")
        assert json.loads(ask("GET", "/program.json")[1])["made_at"] == 5
        assert (
            b"linernodes://open?server=https%3A%2F%2Fme.ts.net%3A8444"
            in (ask("GET", "/", Host="me.ts.net:8444")[1])
        )
        assert b"<script" not in ask("GET", "/", Host='"><script>')[1]
        for path in ("/voices/../secret.mp3", "/secret.mp3", "/linernodes.apk", "/x"):
            assert ask("GET", path)[0] == 404
        good = json.dumps({"id": "rec11", "says": "ban"})
        assert ask("POST", "/say", good)[0] == 404  # as a page of the web would
        mark = {live.MARK: "1"}
        for bad in ("", "no", "[]", '{"id": "rec11", "says": "x"}', '{"id": "z", "says": "ban"}', "x" * 30_000):  # fmt: skip
            assert ask("POST", "/say", bad, **mark)[0] == 400
        assert not said
        assert ask("POST", "/say", good, **mark)[0] == 200
    assert said == [("rec11", "ban")]


def test_the_journal_of_the_phone(tmp_path):
    lines = []
    with serving(tmp_path, tell=lines.append) as ask:
        text = "16:00 begins: Été\n16:01 \x1b[31mred".encode()
        assert ask("POST", "/log", text)[0] == 404
        assert ask("POST", "/log", text, **{live.MARK: "1"})[0] == 200
    assert lines == ["16:00 begins: Été", "16:01 [31mred"]


@pytest.fixture
def on_air(account, studio):  # noqa: F811
    return live.default_folder()


def test_the_host_of_spotify(on_air):
    said = run("spotify", "--host", "--tracks", 3, "--discover", 0)
    assert "Next 0." in said
    tracks = program(on_air)["tracks"]
    assert (on_air / "voices" / tracks[0]["voice"]).read_text() == "Next 0."
    assert all(t["uri"].startswith("spotify:track:") for t in tracks)
    assert [t["after"] for t in tracks] == [None, *[t["uri"] for t in tracks[:-1]]]
    with RadioStore() as store:
        assert all(store.given(t["id"]) for t in tracks)
    # A playlist without its host silences the one before.
    run("spotify", "--tracks", 1, "--discover", 0)
    assert program(on_air)["tracks"][0]["voice"] is None
    assert not list((on_air / "voices").iterdir())


def test_the_page_opens_the_playlist(on_air):
    run("spotify", "--tracks", 1, "--discover", 0)
    address = program(on_air)["playlist"]
    assert address.startswith("https://open.spotify.com/playlist/")
    with serving(on_air) as ask:
        assert f'href="{address}"'.encode() in ask("GET", "/")[1]


def test_the_player_of_the_app_teaches_the_radio(home, tmp_path, monkeypatch):  # noqa: F811
    """The command joins the server to the store."""
    lists = tmp_path / "lists"
    lists.mkdir()
    config = ConfigManager()
    config.set("navidrome", "playlists", str(lists))
    config.set("navidrome", "music", "/library")
    given = []

    def answer(folder, port, say, tell, local, heard):
        given.extend((say, local, heard))
        raise RuntimeError("enough")

    monkeypatch.setattr(live, "server", answer)
    CliRunner().invoke(cli, ["radio", "serve"])
    say, local, heard = given
    one = track(shelf_of(), "First 1")
    say(one.path, "like")
    heard(Item("x", lists, one.path, "", "Why.", 200), 5, 9, True)
    assert local.folder == lists / "linernodes"
    with RadioStore() as store:
        assert store.opinions() == {one.recording: "like"}
        assert store.skips() == {one.recording: 1}


def test_the_album_of_a_listen_has_its_story(listened):  # noqa: F811
    shelf = spotify_shelf()
    heard = next(t for t in shelf.tracks if t.album_id and not t.owned)
    shelf.groups[heard.album_id] = "a-group"
    assert "a-group" in subjects(shelf, [Choice(heard, "genre", "")])


def test_the_voices_of_a_playlist_before_are_kept(tmp_path):
    voices = tmp_path / "voices"
    voices.mkdir()
    (voices / "old.mp3").write_bytes(b"paid for")
    live.save(tmp_path, [], {}, {}, 5)
    assert not list(voices.iterdir())
    assert (tmp_path / live.KEPT / "old.mp3").read_bytes() == b"paid for"


def test_the_page_asks_nothing_of_anybody_else(on_air):
    run("spotify", "--tracks", 1, "--discover", 0)
    with serving(on_air) as ask:
        page = ask("GET", "/")[1].decode()
    assert "<svg" in page and 'rel="icon" href="data:' in page
    for loads in ("<script", "src=", "@import", "url(", 'rel="stylesheet"'):
        assert loads not in page
