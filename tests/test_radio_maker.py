import base64
import json
import time
from urllib.parse import quote

import pytest

from linernodes.cli import radio_commands, radio_maker
from linernodes.radio import live
from linernodes.radio.find import Entry
from linernodes.radio.making import Piece, changed, understood
from linernodes.radio.spotify import Spotify, SpotifyError
from linernodes.radio.talk import TalkError

from .test_radio import home, shelf_of, track  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_live import program, serving
from .test_radio_navidrome import server  # noqa: F401
from .test_radio_picked import WORKS, FakeWikidata
from .test_radio_spotify import listened, uri, web  # noqa: F401
from .test_radio_talk import Home

NEW = "https://open.spotify.com/playlist/" + "n" * 22
JPEG = b"\xff\xd8\xff a photo"
MARK = {"X-LinerNodes": "1"}


def piece(title: str, news: str = "") -> Piece:
    return Piece(Entry(title, "The Band", "", None, 0, title), news)


def said(*actions, answer="Voici.", name="") -> str:
    return json.dumps({"answer": answer, "name": name, "actions": actions})


# --- What an AI may do to the list


def test_only_the_list_may_be_changed():
    made = understood(
        said(
            {"do": "remove", "track": 1},
            {"do": "add", "artist": "x", "title": "y", "read": True},
            {"do": "undo"},
            {"do": "ban", "track": 1},
            {"do": "remove", "track": 9},
            name=" Une  liste ",
        ),
        2,
    )
    assert [a["do"] for a in made.actions] == ["remove", "add"]
    assert made.actions[1]["read"] is True
    assert len(made.refused) == 3 and made.name == "Une liste"
    for bad in ("", "no", '{"actions": []}', '{"answer": "x", "actions": 3}'):
        with pytest.raises(TalkError):
            understood(bad, 2)


def test_what_is_added_is_news_and_a_track_is_never_there_twice():
    actions = understood(
        said(
            {"do": "add", "artist": "The Band", "title": "C", "after": 0, "read": True},
            {"do": "add", "artist": "The Band", "title": "D"},
            {"do": "add", "artist": "The Band", "title": "A"},
            {"do": "add", "artist": "The Band", "title": "Lost"},
        ),
        2,
    ).actions
    known = {"A", "C", "D"}
    after, missing = changed(
        [piece("A"), piece("B")],
        actions,
        lambda artist, title: piece(title).entry if title in known else None,
    )
    assert [(p.entry.title, p.news) for p in after] == [
        ("C", "read"),
        ("A", ""),
        ("B", ""),
        ("D", "idea"),
    ]
    assert missing == ["Lost, The Band"]


# --- With the phone


class Phone:
    def __init__(self, ask) -> None:
        self.ask = ask

    def get(self, path: str, code: int = 200):
        status, body = self.ask("GET", path)
        assert status == code
        return json.loads(body) if code == 200 else None

    def find(self, typed: str, where: str = "") -> list[dict]:
        return self.get(f"/find.json?q={quote(typed)}&in={where}")["tracks"]

    def make(self, code: int = 200, **asked) -> dict:
        body = json.dumps(asked).encode()
        status, answer = self.ask("POST", "/make", body, **MARK)
        assert status == code
        if code != 200:
            return {}
        for _ in range(500):
            report = self.get(f"/make/{json.loads(answer)['id']}")
            if report["state"] != "working":
                return report
            time.sleep(0.01)
        raise AssertionError("still working")


@pytest.fixture
def spotify(listened, studio, monkeypatch):  # noqa: F811
    theirs = Home(2, 71, 72, 73)
    monkeypatch.setattr(Spotify, "_call", lambda self, *a: theirs.call(*a))
    monkeypatch.setattr(
        radio_commands, "PoliteClient", lambda *a, **k: FakeWikidata(*WORKS)
    )
    return theirs


@pytest.fixture
def phone(spotify, tmp_path):
    folder = live.default_folder()
    folder.mkdir(parents=True, exist_ok=True)
    maker = radio_maker.Maker()
    maker._read()
    with serving(folder) as ask:
        yield Phone(ask), maker


@pytest.fixture(autouse=True)
def attached(monkeypatch):
    """Every server made here has the maker that is made last."""
    last: list[radio_maker.Maker] = []
    init, make = radio_maker.Maker.__init__, live.server

    def noted(self) -> None:
        init(self)
        last.append(self)

    def served(*a, **k):
        running = make(*a, **k)
        running.maker = last[-1] if last else None
        return running

    monkeypatch.setattr(radio_maker.Maker, "__init__", noted)
    monkeypatch.setattr(live, "server", served)


def writes(monkeypatch, answer: str) -> list[tuple]:
    asked: list[tuple] = []

    def write(prompt: str, pictures=()) -> str:
        asked.append((prompt, list(pictures)))
        return answer

    monkeypatch.setattr(radio_commands, "by_agy", lambda model: write)
    return asked


def test_the_tracks_of_the_owner_are_suggested(phone):
    say, _ = phone
    found = say.find("frst1", "own")
    assert found[0]["title"] == "First 1" and found[0]["marks"] == [0, 2, 3, 4, 6]
    assert found[0]["own"] == radio_maker.identity(track(shelf_of(), "First 1").path)
    assert "path" not in found[0]
    # Heard on Spotify, not at home.
    assert not say.find("heard 2", "own")
    assert say.find("heard 2")[0]["uri"] == uri(2)


def test_spotify_is_searched_with_what_is_typed(phone, spotify, monkeypatch):
    say, _ = phone
    typed = []

    def suggest(self, text):
        typed.append(text)
        return [spotify.found(uri(71)), spotify.found(uri(72))]

    monkeypatch.setattr(Spotify, "suggest", suggest)
    found = say.find("ech", "spotify")
    assert [one["title"] for one in found] == ["Echo", "Poison"]
    assert found[0]["marks"] == [0, 1, 2] and found[1]["marks"] == []
    say.find("Ech ", "spotify")
    assert say.find("e", "spotify") == []
    assert typed == ["ech"]  # once for the same words, and never for one letter

    def fails(self, text):
        raise SpotifyError("too many requests")

    monkeypatch.setattr(Spotify, "suggest", fails)
    say.get("/find.json?q=other&in=spotify", 502)


def test_a_track_is_looked_for_in_the_other_place(phone):
    say, _ = phone
    asked = "/find.json?artist=The%20Band&title=Fifth&in="
    (found,) = say.get(asked + "spotify")["tracks"]
    assert found["uri"] == uri(74) and not found["own"]
    assert say.get(asked + "own")["tracks"] == []


def test_nothing_is_made_without_a_maker_nor_from_a_page(spotify, tmp_path):
    with serving(tmp_path) as ask:
        assert ask("GET", "/find.json?q=x")[0] == 404
        assert ask("POST", "/make", b"{}", **MARK)[0] == 400
        assert ask("POST", "/make", b"{}")[0] >= 400


def test_the_list_comes_back_changed(phone, monkeypatch):
    say, _ = phone
    (mine,) = say.find("first 1", "own")
    asked = writes(
        monkeypatch,
        said(
            {"do": "add", "artist": "The Band", "title": "Fifth", "read": True},
            {"do": "add", "artist": "The Band", "title": "Nothing"},
            name="Du magasin",
        ),
    )
    photo = {"picture": base64.b64encode(JPEG).decode()}
    notes = {"name": "list.txt", "text": "The Band - Fifth"}
    report = say.make(
        do="ask",
        to="spotify",
        name="",
        tracks=[mine],
        text="ajoute ceux-ci",
        files=[photo, notes],
        before=[{"who": "you", "said": "bonjour"}],
    )
    assert report["state"] == "done" and report["name"] == "Du magasin"
    assert [(t["title"], t["news"]) for t in report["tracks"]] == [
        ("First 1", ""),
        ("Fifth", "read"),
    ]
    assert report["missing"] == ["Nothing, The Band"]
    ((prompt, pictures),) = asked
    assert pictures == [JPEG]
    assert "ajoute ceux-ci" in prompt and "bonjour" in prompt and "list.txt" in prompt


@pytest.mark.parametrize(
    "bad",
    [
        {"do": "erase"},
        {"to": "elsewhere"},
        {"text": ""},
        {"files": [{"picture": base64.b64encode(b"GIF89a").decode()}]},
        {"files": [{"picture": "!"}]},
        {"files": ["x"]},
        {"files": [{"text": "x"}] * 5},
        {"tracks": "x"},
        {"tracks": [{"artist": "nameless"}]},
        {"tracks": [{"title": "x", "uri": "spotify:album:x"}]},
        {"do": "save", "tracks": []},
        {"do": "save", "name": " ", "tracks": [{"title": "x"}]},
    ],
)
def test_what_does_not_hold_is_refused(phone, bad):
    say, _ = phone
    say.make(400, **({"do": "ask", "to": "own", "text": "x"} | bad))


def test_what_is_not_an_object_is_refused(phone):
    say, _ = phone
    for body in (b"no", b"[]", b"3", b"\xff"):
        assert say.ask("POST", "/make", body, **MARK)[0] == 400
    say.get("/make/0123456789abcdef", 404)


def test_a_failure_is_told(phone, monkeypatch):
    say, _ = phone
    writes(monkeypatch, "nothing to read")
    report = say.make(do="ask", to="own", text="x")
    assert report["state"] == "failed" and report["answer"].startswith("Cela n'a pas")


def test_a_playlist_is_saved_to_spotify_then_presented(phone, spotify):
    say, maker = phone
    tracks = [
        {"title": "Poison", "artist": "The Band", "uri": uri(71)},
        {"title": "Echo", "artist": "The Band"},
        {"title": "Nothing", "artist": "The Band"},
    ]
    report = say.make(do="save", to="spotify", name="Neuve", tracks=tracks, host=True)
    assert report["state"] == "done" and report["address"] == NEW
    assert report["missing"] == ["Nothing, The Band"]
    assert spotify.lists[NEW] == [uri(71), uri(72)]
    maker._slow.shutdown(wait=True)
    now = program(live.default_folder())["tracks"]
    assert [t["title"] for t in now] == ["Poison", "Echo"]
    assert now[0]["voice"]


def test_a_playlist_is_saved_to_the_files(phone, studio):  # noqa: F811
    say, maker = phone
    first, second = say.find("first 1", "own")[0], say.find("second 1", "own")[0]
    asked = {"do": "save", "to": "own", "name": "À moi / 1", "tracks": [first, second]}
    report = say.make(**asked)
    assert report["state"] == "done" and report["missing"] == []
    (path,) = studio.glob("À moi*.m3u")
    assert path.name == "À moi _ 1.m3u"
    kept = path.read_text()
    assert kept.index("First 1") < kept.index("Second 1")
    # What is there is never written over.
    again = say.make(**asked)
    assert again["state"] == "failed" and "déjà" in again["answer"]
    assert path.read_text() == kept
    spoken = say.make(**asked | {"name": "Avec Verso", "host": True})
    assert spoken["state"] == "done"
    maker._slow.shutdown(wait=True)
    assert "Radio: " in (studio / "Avec Verso.m3u").read_text()
