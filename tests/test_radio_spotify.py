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
from linernodes.radio.locate import Locator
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
        self.catalogue: dict[str, list[dict]] = {}  # what a search gives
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
        if path.startswith("/v1/search"):
            wanted = parse_qs(urlsplit(path).query)["q"][0]
            found = self.catalogue.get(wanted, [])
            return 200, json.dumps({"tracks": {"items": found}}).encode()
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


# --- Music never heard


def item(number: int, title: str, artist: str, seconds: int = 200, page="p") -> dict:
    return {
        "uri": uri(number),
        "name": title,
        "artists": [{"id": page, "name": artist}],
        "album": {"name": "On Spotify", "release_date": "1964-05"},
        "duration_ms": seconds * 1000,
    }


ELVIN, PAGE = person("Elvin", mbid(800)), "e" * 22


@pytest.fixture
def unheard(listened):
    """Release 9 has tracks never heard, one with Elvin, who was never heard himself."""
    ron = [credit("instrument", RON, "cello"), credit("instrument", ELVIN, "drums")]
    found = answer(9, "Elsewhere", [], ron, ron, ron, [], [], [], [])
    guest = person("Guest Star", mbid(700))
    pal = person("Pal", mbid(701))
    titles = (
        "Heard 1", "Heard 2", "New One", "Heard 2 (Remastered)", "Unmatched",
        "[silence]", "Guest Star Interview", "Too Short",
    )  # fmt: skip
    for number, one in enumerate(found["media"][0]["tracks"], 1):
        one["recording"] |= {
            "id": mbid(900 + number),
            "title": titles[number - 1],
            "length": 30_000 if number == 8 else 200_000,
            "artist-credit": [
                {"name": "Guest Star", "artist": guest, "joinphrase": " feat. "},
                {"name": "Pal", "artist": pal},
            ],
        }
    page = {"url": {"resource": f"https://open.spotify.com/artist/{PAGE}"}}
    with LookupStore() as lookups:
        lookups.put("musicbrainz", "release", mbid(9), json.dumps(found).encode(), "u")
        for who, more in ((ELVIN, [page]), (person("Unknown", mbid(801)), [])):
            said = json.dumps({**who, "relations": more}).encode()
            lookups.put("musicbrainz", "artist", who["id"], said, "u")
    graph = GraphData()
    for number, artist, album, _, _, tracks in RECORDS:
        release_graph(
            mbid(number), answer(number, album, *tracks, artist=artist), graph
        )
    release_graph(mbid(9), found, graph)
    db = KnowledgeGraphDB(LinerDatabase().db_path)
    db.replace_origin("musicbrainz", graph)
    db.close()


def new_shelf() -> SpotifyShelf:
    with HistoryStore() as history, LookupStore() as lookups:
        return SpotifyShelf(LinerDatabase(), history, lookups, MUSIC, unheard=True)


def test_only_what_was_never_heard_is_new(unheard):
    shelf = new_shelf()
    # "Heard 1" is another recording than the live one heard: the title tells.
    assert {(t.artist, t.title) for t in shelf.tracks if t.new} == {
        ("Guest Star feat. Pal", "Heard 1"),
        ("Guest Star feat. Pal", "New One"),
        ("Elvin", ""),
    }
    assert not any(t.new for t in spotify_shelf().tracks)
    assert shelf.about(track(shelf, "New One"))[0] == "Never heard."
    elvin = next(t for t in shelf.tracks if t.artist == "Elvin")
    assert shelf.about(elvin) == ["Never heard, nor anything else by them."]
    said = "Elvin, who plays drums on the one before, leads here."
    links = {link.through: link for link in shelf.links(track(shelf, "Heard 2"))}
    link = links["artist:" + mbid(800)]
    assert elvin in link.tracks
    assert shelf.why(link, track(shelf, "Heard 2"), elvin) == said


@pytest.mark.parametrize(
    ("found", "right"),
    [
        (item(50, "New One - 2009 Remaster", "Guest Star", 205), True),
        (item(50, "New One", "Guest Star", 240), False),
        (item(50, "New One (Live)", "Guest Star"), False),
        (item(50, "New One", "A Tribute Band"), False),
        (item(2, "New One", "Guest Star"), False),  # heard
        (item(77, "New One", "Guest Star"), False),  # liked
    ],
)
def test_a_track_is_the_same_on_spotify_or_is_not_given(unheard, web, found, right):
    shelf = new_shelf()
    web.catalogue['track:"New One" artist:"Guest Star"'] = [found]
    one = track(shelf, "New One")
    assert Locator(log_in(web), shelf, {uri(77)})(one) is right
    assert one.uri == (uri(50) if right else "")


def test_an_artist_is_told_from_a_namesake(unheard, web):
    shelf = new_shelf()
    web.catalogue['artist:"Elvin"'] = [
        item(60, "By Another", "Elvin", page="x" * 22),
        item(61, "Too Long", "Elvin", 1200, PAGE),
        item(62, "Three Card Molly", "Elvin", 300, PAGE),
    ]
    elvin = next(t for t in shelf.tracks if t.artist == "Elvin")
    assert Locator(log_in(web), shelf, ())(elvin)
    assert (elvin.uri, elvin.recording) == (uri(62), uri(62))
    assert (elvin.title, elvin.year, elvin.seconds) == ("Three Card Molly", 1964, 300)


def test_the_playlist_holds_music_never_heard(unheard, account):
    found = item(50, "New One", "Guest Star")
    account.catalogue['track:"New One" artist:"Guest Star"'] = [found]
    asked = ("--tracks", 2, "--from", "Heard 2", "--seed", 1)
    # "Heard 2" is followed by another artist: Elvin is not on Spotify here.
    said = run("spotify", *asked, "--discover", 100)
    assert "2 tracks" in said and "Never heard" not in said
    account.catalogue['artist:"Elvin"'] = [item(62, "Molly", "Elvin", page=PAGE)]
    said = run("spotify", *asked, "--discover", 100)
    assert "Never heard, nor anything else by them." in said
    assert account.playlists["list0"] == [uri(2), uri(62)]
    with RadioStore() as store:
        assert uri(62) in store.last_given()
    # It was given: it is not found again.
    assert "Never heard" not in run("spotify", *asked, "--discover", 100)


def test_without_discovery_nothing_is_searched(unheard, account):
    run("spotify", "--discover", 0)
    assert not any(path.startswith("/v1/search") for _, path, _ in account.asked)
