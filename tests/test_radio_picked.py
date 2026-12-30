import json

import pytest

from linernodes.cli import radio_commands
from linernodes.knowledge_graph.lookups import LookupStore
from linernodes.radio import live, picked, stories
from linernodes.radio.chooser import Choice
from linernodes.radio.host import places
from linernodes.radio.spotify import Found, Spotify, SpotifyError
from linernodes.radio.store import RadioStore

from .test_radio import home, run, shelf_of, track  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_live import program, serving
from .test_radio_navidrome import server  # noqa: F401
from .test_radio_spotify import account, listened, uri, web  # noqa: F401

WHO, OTHER = "a" * 22, "b" * 22
BAND = "561d854a-6a28-4aa7-8c99-323e6ce46c2a"
ALBUM, SINGLE = (f"8e8a594f-2175-38c7-a871-abb68ec363e{n}" for n in (1, 2))
LINK = "https://open.spotify.com/playlist/" + "p" * 22


def found(number: int, title: str, album: str, who=(WHO, "The Band")) -> Found:
    return Found(uri(number), title, (who,), album, 2018, 200)


def row(**said) -> dict:
    said = {"artist": BAND, **said}
    return {name: {"value": str(value)} for name, value in said.items()}


def work(item: int, title: str, links: int, **more) -> dict:
    place = f"http://www.wikidata.org/entity/Q{item}"
    return row(item=place, title=title, links=links, **more)


class FakeWikidata:
    """Knows the page of one artist, and the name of the other."""

    def __init__(self, *rows: dict) -> None:
        self.rows, self.asked = list(rows), []

    def post(self, path, form):
        self.asked.append(form["query"])
        known = WHO in form["query"] or '"Nobody\\"s"@fr' in form["query"]
        rows = self.rows if known else []
        return json.dumps({"results": {"bindings": rows}}).encode()

    def close(self):
        pass


WORKS = (
    work(1, "Poison", 66, album=ALBUM, date="2001-09-04"),
    work(2, "Poison", 25, album=SINGLE, date="2002-01-01"),
    work(3, "Echo", 9),
    work(4, "Echo", 0),
)


def test_each_track_gets_its_artist_album_and_song(isolated_home):
    tracks = [
        found(1, "Poison", "Poison (Deluxe)"),
        found(2, "Echo - Part 1 - Live", "Elsewhere"),
        found(3, "Unknown", "Poison"),
    ]
    wikidata = FakeWikidata(*WORKS)
    with LookupStore() as lookups:
        for _ in range(2):
            known = picked.identify(lookups, tracks, wikidata)
    assert len(wikidata.asked) == 1
    # A single has the name of the album: each keeps its own story.
    assert known[uri(1)] == picked.Known(BAND, ALBUM, 2001, "Q2")
    assert known[uri(2)] == picked.Known(BAND, "", None, "Q3")
    assert known[uri(3)] == picked.Known(BAND, ALBUM, 2001, "")


def test_an_artist_without_a_page_is_found_by_name_when_alone(isolated_home):
    one = found(1, "Echo", "Poison", (OTHER, 'Nobody"s'))
    with LookupStore() as lookups:
        wikidata = FakeWikidata(*WORKS)
        assert picked.identify(lookups, [one], wikidata)[uri(1)].artist == BAND
        assert len(wikidata.asked) == 2
    namesake = found(2, "Echo", "Poison", ("c" * 22, 'Nobody"s'))
    with LookupStore() as lookups:
        wikidata = FakeWikidata(*WORKS, work(9, "Echo", 1, artist=ALBUM))
        assert picked.identify(lookups, [namesake], wikidata) == {}


def test_the_host_does_not_cut_a_piece_in_two_parts(home):  # noqa: F811
    first, second = (track(shelf_of(), t) for t in ("First 1", "First 2"))
    first.title, second.title = "Echo - Part 1 - Live", "Echo - Part 2 - Live"
    other = track(shelf_of(), "Second 1")
    some = [Choice(t, "", "") for t in (other, other, first, second)]
    assert places(some, 3, lambda choice: choice.track is second) == [0, 2]


def test_the_longest_article_is_the_one_told(isolated_home):
    def article(text: str) -> bytes:
        return json.dumps({"query": {"pages": [{"extract": text}]}}).encode()

    with LookupStore() as lookups:
        lookups.put(stories.SERVICE, stories.KIND, "Q3", article("Short."), "u")
        assert stories.text(lookups, "Q3") == "Short."
        lookups.put(stories.SERVICE, "article-fr", "Q3", article("Plus long."), "u")
        assert stories.text(lookups, "Q3") == "Plus long."


def item(number: int, title: str, kind: str = "track") -> dict:
    return {
        "item": {
            "type": kind,
            "id": f"{number:022d}",
            "uri": uri(number),
            "name": title,
            "artists": [{"id": WHO, "name": "The Band"}],
            "album": {"name": "Poison", "release_date": "2018-01-01"},
            "duration_ms": 200_000,
        }
    }


def test_the_tracks_of_a_playlist(isolated_home, monkeypatch):
    asked = []

    def call(self, method, path, body=None):
        asked.append((method, path))
        if "/items" not in path:
            return {"name": "Mine"}
        if path.endswith("offset=0"):
            return {"items": [item(1, "One"), item(2, "Talk", "episode")], "next": "x"}
        return {"items": [{"item": None}, item(3, "Three")], "next": None}

    monkeypatch.setattr(Spotify, "_call", call)
    for link in (f"{LINK}?si=1", LINK.replace("/playlist", "/intl-fr/playlist")):
        name, address, tracks = Spotify().playlist(link)
        assert (name, address) == ("Mine", LINK)
        assert [t.title for t in tracks] == ["One", "Three"]
    assert {method for method, _ in asked} == {"GET"}
    for bad in ("https://evil.example/playlist/" + "p" * 22, "x"):
        with pytest.raises(SpotifyError, match="not the link"):
            Spotify().playlist(bad)


@pytest.fixture
def mine(account, studio, monkeypatch):  # noqa: F811
    tracks = [
        found(n, t, "Poison") for n, t in ((2, "Heard 2"), (71, "Poison"), (72, "Echo"))
    ]
    monkeypatch.setattr(Spotify, "playlist", lambda self, link: ("Mine", LINK, tracks))
    monkeypatch.setattr(
        radio_commands, "PoliteClient", lambda *a, **k: FakeWikidata(*WORKS)
    )
    return live.default_folder()


def test_the_host_presents_two_playlists_and_leaves_one(mine):
    run("spotify", "--host", "--tracks", 2, "--discover", 0)
    radio = program(mine)
    assert "Next 0." in run("present", LINK, "--every", 2)
    both = program(mine)
    assert [p["name"] for p in both["playlists"]] == ["Mine", "LinerNodes radio"]
    assert both["playlist"] == LINK
    assert [t["title"] for t in both["tracks"][:3]] == ["Heard 2", "Poison", "Echo"]
    assert both["tracks"][3:] == radio["tracks"]
    assert both["tracks"][0]["voice"] and both["tracks"][1]["after"] == uri(2)
    voices = {t["voice"] for t in both["tracks"]} - {None}
    assert {f.name for f in (mine / "voices").iterdir()} == voices
    with RadioStore() as store:
        assert all(store.given(t["id"]) for t in both["tracks"])
    with serving(mine) as ask:
        page = ask("GET", "/")[1].decode()
    assert f'href="{LINK}">Mine' in page and radio["playlist"] in page
    # The radio written again takes the place of its own playlist only.
    run("spotify", "--tracks", 1, "--discover", 0)
    assert len(program(mine)["tracks"]) == 4
    assert "left Mine" in run("present", LINK, "--stop")
    assert [p["name"] for p in program(mine)["playlists"]] == ["LinerNodes radio"]


def test_a_host_without_a_voice_changes_nothing(mine, monkeypatch):
    run("present", LINK)
    before = program(mine)
    monkeypatch.setenv("LINERNODES_HOST_MONTH", "0")
    assert "nothing changed" in run("present", LINK, code=1)
    assert program(mine) == before


def test_a_program_of_before_keeps_its_playlist(tmp_path):
    old = {
        "made_at": 1,
        "playlist": "https://open.spotify.com/playlist/old",
        "tracks": [{"id": "x", "voice": None}],
    }
    (tmp_path / live.PROGRAM).write_text(json.dumps(old))
    live.save(tmp_path, [], {}, {}, 2, LINK)
    now = program(tmp_path)
    assert now["playlists"] == [
        {"name": "LinerNodes radio", "address": old["playlist"]}
    ]
    assert now["tracks"] == [{"id": "x", "voice": None, "playlist": old["playlist"]}]
