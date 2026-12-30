import json
import stat
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from linernodes.backend.database.database import LinerDatabase
from linernodes.cli import radio_commands
from linernodes.history import HistoryStore
from linernodes.knowledge_graph.graph_db import GraphData, KnowledgeGraphDB
from linernodes.knowledge_graph.lookups import LookupStore
from linernodes.knowledge_graph.musicbrainz_credits import release_graph
from linernodes.radio.shelf import Shelf
from linernodes.radio.spotify import SCOPES, Spotify, SpotifyError
from linernodes.radio.spotify_shelf import SpotifyShelf
from linernodes.radio.store import RadioStore

from .fake_listens import play, remember
from .test_credits import credit, person
from .test_note_credits import answer, mbid
from .test_radio import (
    MUSIC,
    RECORDS,
    home,  # noqa: F401
    reasons,
    run,
    shelf_of,
    track,
)

RON = person("Ron Carter")
AT = 1_700_000_000


def uri(number: int) -> str:
    return f"spotify:track:{number:022d}"


def on_spotify(at: int, number: int, title: str, matched=None, **info):
    listen = play(at, matched, "Elsewhere", title=title, artist="Guest Star")
    listen.raw["track_metadata"]["additional_info"] = {
        "spotify_id": f"https://open.spotify.com/track/{number:022d}",
        "duration_ms": 180_400,
        **info,
    }
    return listen


def matched(release: int, recording: str, *names: str):
    return {
        "recording_mbid": recording,
        "release_mbid": mbid(release),
        "artist_mbids": [mbid(700 + n) for n, _ in enumerate(names)],
        "artists": [
            {"artist_credit_name": name, "artist_mbid": mbid(700 + n)}
            for n, name in enumerate(names)
        ],
    }


@pytest.fixture
def listened(home):  # noqa: F811
    """Album 9 is only heard: Ron Carter plays on its second track. "First 1" is owned."""
    found = answer(9, "Elsewhere", [], [credit("instrument", RON, "cello")])
    for number, one in enumerate(found["media"][0]["tracks"], 1):
        one["recording"] |= {"id": mbid(900 + number), "title": f"Heard {number}"}
    with LookupStore() as lookups:
        lookups.put("musicbrainz", "release", mbid(9), json.dumps(found).encode(), "u")
    graph = GraphData()
    for number, artist, album, _, _, tracks in RECORDS:
        release_graph(
            mbid(number), answer(number, album, *tracks, artist=artist), graph
        )
    release_graph(mbid(9), found, graph)
    db = KnowledgeGraphDB(LinerDatabase().db_path)
    db.replace_origin("musicbrainz", graph)
    db.close()
    own = on_spotify(AT, 1, "First 1")
    remember(
        own,
        *(
            on_spotify(AT + n, 2, "Heard 2", matched(9, mbid(902), "Guest Star", "Pal"))
            for n in range(1, 4)
        ),
        on_spotify(AT + 9, 3, "Heard 1 (Live)", matched(9, mbid(555), "Guest Star")),
        on_spotify(AT + 10, 4, "Unmatched"),
        on_spotify(AT + 11, 5, "Broken", spotify_id="https://elsewhere.example/x"),
        on_spotify(AT + 12, 6, "No Length", duration_ms=None),
        play(AT + 13, title="Not On Spotify"),
    )
    with LinerDatabase().connection() as conn:
        conn.execute(
            "INSERT INTO listen_tracks SELECT ?, id FROM tracks WHERE title = 'First 1'",
            (own.recording_msid,),
        )


def spotify_shelf() -> SpotifyShelf:
    with HistoryStore() as history, LookupStore() as lookups:
        return SpotifyShelf(LinerDatabase(), history, lookups, MUSIC)


def test_what_was_heard_on_spotify_is_there_and_nothing_else(listened):
    found = {t.title: (t.uri, t.owned, t.heard) for t in spotify_shelf().tracks}
    assert found == {
        "First 1": (uri(1), True, 1),
        "Heard 2": (uri(2), False, 3),
        "Heard 1 (Live)": (uri(3), False, 1),
        "Unmatched": (uri(4), False, 1),
    }


def test_heard_and_owned_music_are_linked_by_who_plays(listened):
    shelf = spotify_shelf()
    said = "Ron Carter, who plays double bass on the one before, plays cello here."
    assert said in reasons(shelf, "First 1")["Heard 2"]
    one = track(shelf, "Heard 2")
    assert shelf.about(one)[0].endswith("2023, not on your shelf.")
    assert "Pal" in shelf.about(one)[1]
    assert (one.seconds, one.album) == (180, "Elsewhere")


def test_the_radio_of_the_shelf_does_not_change(listened):
    with HistoryStore() as history:
        shelf = Shelf(LinerDatabase(), history, MUSIC)
    assert {t.title for t in shelf.tracks} == {t.title for t in shelf_of().tracks}
    assert all(t.owned for t in shelf.tracks)
    assert "Pal" not in shelf.graph.names.values()


# --- The account


class FakeSpotify:
    """What Spotify answers, and every request it got."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str, dict]] = []
        self.playlists: dict[str, list[str]] = {}
        self.liked: list[str] = []
        self.refuse: dict[str, tuple[int, dict]] = {}
        self.tokens = 0
        self.public = True  # whatever was asked, as the real one

    def __call__(self, host, method, path, headers, body):
        assert host in ("accounts.spotify.com", "api.spotify.com")
        form = host.startswith("accounts")
        sent = (
            {}
            if not body
            else dict(parse_qs(body.decode()))
            if form
            else json.loads(body)
        )
        self.asked.append((method, path, sent))
        for start, (status, said) in self.refuse.items():
            if path.startswith(start):
                return status, json.dumps(said).encode()
        if form:
            self.tokens += 1
            said = {"access_token": f"access{self.tokens}", "expires_in": 3600}
            if sent["grant_type"] == ["authorization_code"]:
                said["refresh_token"] = "refresh"
            return 200, json.dumps(said).encode()
        assert headers["Authorization"] == f"Bearer access{self.tokens}"
        if path.startswith("/v1/me/tracks"):
            at = int(parse_qs(urlsplit(path).query)["offset"][0])
            page = [{"track": {"uri": u}} for u in self.liked[at : at + 50]]
            more = at + 50 < len(self.liked)
            return 200, json.dumps(
                {"items": page, "next": "x" if more else None}
            ).encode()
        if path == "/v1/me/playlists":
            name = f"list{len(self.playlists)}"
            self.playlists[name] = []
            return 201, json.dumps({"id": name}).encode()
        tracks = self.playlists[path.split("/")[3]]
        if method == "GET":
            return 200, json.dumps({"public": self.public}).encode()
        if method == "PUT":
            tracks.clear()
        assert len(sent["uris"]) <= 100
        tracks += sent["uris"]
        return 200, b'{"snapshot_id": "s"}'


@pytest.fixture
def web():
    return FakeSpotify()


def log_in(web: FakeSpotify) -> Spotify:
    spotify = Spotify(send=web)
    query = parse_qs(urlsplit(spotify.ask("my-app")).query)
    # Another run of the command takes the answer.
    spotify = Spotify(send=web)
    spotify.answer(f"http://127.0.0.1:8888/callback?code=abc&state={query['state'][0]}")
    return spotify


def test_access_is_asked_without_a_secret_and_kept_private(web):
    asked = parse_qs(urlsplit(Spotify(send=web).ask("my-app")).query)
    assert (asked["scope"], asked["code_challenge_method"]) == ([SCOPES], ["S256"])
    spotify = log_in(web)
    form = web.asked[-1][2]
    assert set(form) == {
        "grant_type",
        "code",
        "redirect_uri",
        "code_verifier",
        "client_id",
    }
    assert stat.S_IMODE(spotify.path.stat().st_mode) == 0o600
    assert "verifier" not in spotify.kept


@pytest.mark.parametrize(
    ("address", "said"),
    [
        ("http://127.0.0.1:8888/callback?code=abc&state=other", "another request"),
        ("http://127.0.0.1:8888/callback?error=access_denied", "access_denied"),
        ("hello", "not the address"),
    ],
)
def test_a_wrong_answer_gives_no_access(web, address, said):
    spotify = Spotify(send=web)
    spotify.ask("my-app")
    with pytest.raises(SpotifyError, match=said):
        spotify.answer(address)
    assert not web.asked


def test_an_access_that_ended_is_renewed_and_a_lost_one_is_said(web):
    spotify = log_in(web)
    spotify.liked()
    assert web.tokens == 1
    spotify._keep(ends_at=time.time() - 1)
    spotify.liked()
    assert (web.tokens, spotify.kept["refresh_token"]) == (2, "refresh")
    spotify._keep(ends_at=0)
    web.refuse["/api/token"] = 400, {"error": "invalid_grant"}
    with pytest.raises(SpotifyError, match="radio login"):
        spotify.liked()
    with pytest.raises(SpotifyError, match="no access"):
        Spotify(path=spotify.path.with_name("none.json"), send=web).liked()


def test_the_same_private_playlist_is_replaced(web):
    spotify = log_in(web)
    many = [uri(n) for n in range(250)]
    assert spotify.write(many) == "https://open.spotify.com/playlist/list0"
    assert web.playlists == {"list0": many}
    created = next(sent for _, path, sent in web.asked if path == "/v1/me/playlists")
    assert created["public"] is False
    Spotify(send=web).write(many[:3])
    assert web.playlists == {"list0": many[:3]}
    spotify.write(many[:2], new=True)
    assert web.playlists == {"list0": many[:3], "list1": many[:2]}


def test_all_the_pages_of_likes_are_read(web):
    spotify = log_in(web)
    web.liked = [uri(n) for n in range(120)]
    assert spotify.liked() == set(web.liked)


# --- The commands


@pytest.fixture
def account(listened, web, monkeypatch):
    log_in(web)
    monkeypatch.setattr(radio_commands, "Spotify", lambda: Spotify(send=web))
    return web


def test_the_command_writes_the_choices_and_remembers_them(account):
    said = run("spotify", "--tracks", 3, "--seed", 1)
    assert "3 tracks: https://open.spotify.com/playlist/list0" in said
    first = account.playlists["list0"].copy()
    assert len(set(first)) == 3
    with RadioStore() as store:
        assert len(store.last_given()) == 3
    # What was given is not given again, as long as something else is left.
    run("spotify", "--tracks", 1)
    assert not set(first) & set(account.playlists["list0"])


def test_a_playlist_that_is_not_private_is_said(account):
    assert "Anyone with this link" in run("spotify", "--tracks", 1)
    account.public = False
    assert "Anyone with this link" not in run("spotify", "--tracks", 1)


def test_a_heart_on_the_phone_is_a_like(account, monkeypatch):
    account.liked = [uri(2), uri(77)]
    seen = []
    real = radio_commands.Chooser

    def spy(*args, **options):
        seen.extend(options["liked"])
        return real(*args, **options)

    monkeypatch.setattr(radio_commands, "Chooser", spy)
    run("spotify")
    assert seen == [mbid(902)]


def test_nothing_is_remembered_when_spotify_refuses(account):
    account.refuse["/v1/playlists"] = 403, {"error": {"message": "Forbidden"}}
    said = run("spotify", code=1)
    assert "Spotify refused (403 Forbidden)" in said
    with RadioStore() as store:
        assert not store.last_given()


def test_the_plan_needs_no_access(listened):
    said = run("plan", "--spotify", "--from", "Guest Star")
    assert said.count("Heard ") >= 4
    assert "radio login" in run("spotify", code=1)


def test_login_command(isolated_home):
    assert "--client-id" in run("login", code=1)
    said = run("login", "--client-id", "my-app")
    assert said.startswith("https://accounts.spotify.com/authorize?client_id=my-app")
    assert "not the address" in run("login", "hello", code=1)
