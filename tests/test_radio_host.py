import json
import random
import sqlite3
import time
from typing import ClassVar

import pytest

from linernodes.backend.database.database import LinerDatabase
from linernodes.cli import radio_commands
from linernodes.knowledge_graph.lookups import LookupStore
from linernodes.radio import host, openrouter, stories
from linernodes.radio.chooser import Choice, Chooser
from linernodes.radio.host import HostError, Piece, places, write
from linernodes.radio.openrouter import OpenRouter, OpenRouterError, find_key
from linernodes.radio.playlist import Spoken
from linernodes.radio.store import Advice, RadioStore
from linernodes.radio.taste import MOST, Taste, kind_of, votes

from .test_radio import NOW, home, reasons, run, shelf_of, track  # noqa: F401
from .test_radio_navidrome import as_json, rate, server  # noqa: F401

DAY = 86_400


# --- What the owner likes


def test_a_vote_leans_towards_the_same_artist_and_never_closes(home):  # noqa: F811
    shelf = shelf_of()
    one, other = track(shelf, "First 1"), track(shelf, "First 2")
    far = track(shelf, "Third 1")
    liked = Taste(shelf, (), {one.recording: 1.0})
    assert 1 < liked.weight(other) < MOST
    assert liked.weight(far) == 1
    banned = Taste(shelf, (), {one.recording: -1.0})
    assert 1 / MOST < banned.weight(other) < 1
    many = Taste(shelf, (), {f"rec{n}": 1.0 for n in range(9)} | {one.recording: 1.0})
    many.artists.update(dict.fromkeys(many.artists, 1e6))
    assert many.weight(other) <= MOST


def test_an_opinion_does_not_count_twice_for_its_own_track(home):  # noqa: F811
    shelf = shelf_of()
    one = track(shelf, "First 1")
    assert Taste(shelf, (), {one.recording: 1.0}).weight(one) == 1


def test_votes(home):  # noqa: F811
    said = votes(
        {"a": "like", "b": "ban", "c": "none"}, {"d": 1, "e": 9}, ["f", "g"], ["g"]
    )
    assert said == {"a": 1, "b": -1, "d": -0.3, "e": -1, "f": 1, "g": -1}


def test_never_is_for_the_artist_and_more_also_for_the_player(home):  # noqa: F811
    shelf = shelf_of()
    plays = track(shelf, "First 1")  # Ron Carter on the double bass
    assert not Taste(shelf, [Advice("artist", "ron carter", "never")]).never(plays)
    assert Taste(shelf, [Advice("artist", "Ron Carter", "more")]).weight(plays) == 3
    assert Taste(shelf, [Advice("artist", "LEADER", "never")]).never(plays)
    assert Taste(shelf, [Advice("genre", "jazz", "never")]).never(plays)
    assert Taste(shelf, [Advice("album", "First", "less")]).weight(plays) < 1
    assert not Taste(shelf, [Advice("host", "Jazz", "so")]).never(plays)


def test_the_last_advice_holds_and_some_days_only_pause_it(home):  # noqa: F811
    with RadioStore() as store:
        store.advise(Advice("genre", "Jazz", "more", None, NOW))
        store.advise(Advice("genre", "jazz", "less", NOW + DAY, NOW))
        assert [a.says for a in store.advice(NOW)] == ["less"]
        assert [a.says for a in store.advice(NOW + 2 * DAY)] == ["more"]
        store.advise(Advice("genre", "JAZZ", "none", None, NOW))
        assert store.advice(NOW) == store.advice(NOW + 2 * DAY) == []
        with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
            store.conn.execute("DELETE FROM advice")


def test_never_holds_in_every_choice_even_the_surprising_ones(home):  # noqa: F811
    shelf = shelf_of()
    with RadioStore() as store:
        store.advise(Advice("artist", "Singer", "never", None, NOW))
        for seed in range(20):
            chooser = Chooser(shelf, store, surprise=1, rng=random.Random(seed))
            before = chooser.first().track
            for _ in range(3):
                choice = chooser.after(before)
                before = choice.track
                assert choice.surprise
            assert "Singer" not in {t.artist for t in chooser.chosen}


def test_without_tastes_there_is_no_surprise(home):  # noqa: F811
    shelf = shelf_of()
    with RadioStore() as store:
        chooser = Chooser(shelf, store, surprise=1, rng=random.Random(1))
        assert not chooser.after(chooser.first().track).surprise


def test_kinds(home):  # noqa: F811
    shelf = shelf_of()
    names = ("jazz", "leader", "Ron Carter", "Second", "nobody")
    assert [kind_of(shelf, n) for n in names] == [
        "genre",
        "artist",
        "artist",
        "album",
        None,
    ]


def test_advise_and_taste_commands(home):  # noqa: F811
    assert "Nothing yet" in run("taste")
    assert "Never again (artist): Singer" in run("advise", "never", "Singer")
    assert "Less of (genre): Jazz, for 3 days" in run(
        "advise", "less", "Jazz", "--days", 3
    )
    assert "The host is told" in run("advise", "host", "Plus court")
    run("like", "--track", "rec31")
    said = as_json("taste")
    assert {(s["says"], s["name"], s["days_left"]) for s in said["said"]} == {
        ("never", "Singer", None),
        ("less", "Jazz", 3),
        ("so", "Plus court", None),
    }
    assert said["learned"]["artists"] == [{"name": "Writer", "score": 1.0}]
    assert "Singer" not in {
        t["artist"] for t in as_json("plan", "--tracks", 9)["tracks"]
    }
    run("advise", "forget", "singer")
    run("advise", "forget", "Plus court")
    assert [s["name"] for s in as_json("taste")["said"]] == ["Jazz"]
    assert "Nothing was said" in run("advise", "forget", "Singer", code=1)
    assert "No artist, album or genre" in run("advise", "more", "Nobody", code=1)


# --- The label


def test_a_shared_label_ties_two_artists(home):  # noqa: F811
    with LinerDatabase().connection() as conn:
        albums = dict(conn.execute("SELECT title, entity_id FROM albums"))
        for label, name in (("label:x", "Warp"), ("label:none", "[no label]")):
            conn.execute(
                "INSERT INTO entities (id, entity_type, name) VALUES (?, 'label', ?)",
                (label, name),
            )
        columns = [row[1] for row in conn.execute("PRAGMA table_info(relationships)")]
        for number, (album, label) in enumerate(
            [
                ("First", "label:x"),
                ("Third", "label:x"),
                ("Fourth", "label:none"),
                ("Third", "label:none"),
            ]
        ):
            row = {
                "id": f"test{number}",
                "source_id": albums[album],
                "target_id": label,
                "relationship_type": "released_by",
                "origin": "beets",
                "created_at": "2026-01-01",
            }
            some = [c for c in row if c in columns]
            conn.execute(
                f"INSERT INTO relationships ({', '.join(some)}) "
                f"VALUES ({', '.join('?' * len(some))})",
                [row[c] for c in some],
            )
    shelf = shelf_of()
    assert "Both came out on Warp." in reasons(shelf, "First 1")["Third 1"]
    assert not track(shelf, "Fourth 1").labels


# --- What was played on the phone


def test_last(server):  # noqa: F811
    _, database = server
    rate(database, "beets/First/1 é#.flac")
    rate(database, "beets/Second/1 é#.flac")
    rate(database, "playlists/linernodes/a voices/b.mp3")
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE scrobbles (media_file_id, submission_time)")
        conn.executemany(
            "INSERT INTO scrobbles VALUES (?, ?)",
            [
                ("beets/First/1 é#.flac", NOW),
                ("beets/Second/1 é#.flac", NOW + 60),
                ("playlists/linernodes/a voices/b.mp3", NOW + 90),
            ],
        )
    conn.close()
    tracks = as_json("last")["tracks"]
    assert [t["title"] for t in tracks] == ["Second 1", "First 1"]
    assert tracks[0]["id"] == "rec21" and tracks[0]["played_at"]


# --- The host


def choices_of(shelf, *kinds: str) -> list[Choice]:
    tracks = [track(shelf, f"{a} {n}") for a in ("First", "Second", "Third", "Fourth") for n in (1, 2)]  # fmt: skip
    return [Choice(tracks[n % 8], kind, "") for n, kind in enumerate(kinds)]


def test_the_host_speaks_first_and_where_there_is_something_to_tell(home):  # noqa: F811
    shelf = shelf_of()
    kinds = ["start", *["genre"] * 9]
    assert places(choices_of(shelf, *kinds), 4) == [0, 4, 8]
    kinds[5] = "musician"
    assert places(choices_of(shelf, *kinds), 4) == [0, 5, 9]
    assert places([], 4) == []


def given(place: int, **more: str) -> dict:
    return {"place": place, "just_played": [], "next": {"year": 1959, **more}}


def test_what_the_host_says_is_checked(home):  # noqa: F811
    asked = []
    answers = [
        '[{"place": 0, "text": "draft"}]',
        """Here: [{"place": 0, "text": "In 1959, the 1950s, the 50s, 7 people."},
        {"place": 4, "text": "In 1960."}, {"place": 9, "text": "Nowhere."}]""",
    ]

    def writer(prompt: str) -> str:
        asked.append(prompt)
        return answers[len(asked) - 1]

    pieces = write(writer, [given(0), given(4)], "French", ["Shorter"], ["Old story"])
    assert pieces == [Piece(0, "In 1959, the 1950s, the 50s, 7 people.")]
    assert "Shorter" in asked[0] and "Old story" in asked[0] and "French" in asked[0]
    assert "draft" in asked[1]


@pytest.mark.parametrize("answer", ["", "no", "[1]", '{"place": 0}', "[]"])
def test_an_unreadable_text_stops_the_host(answer):
    with pytest.raises(HostError):
        write(lambda _: answer, [given(0)], "French")


def test_long_articles_are_cut_to_what_a_command_takes():
    seen = []

    def writer(prompt: str) -> str:
        seen.append(len(prompt.encode()))
        return '[{"place": 0, "text": "Yes."}]'

    write(writer, [given(n, about_the_album="é" * 6000) for n in range(20)], "French")
    assert max(seen) < host.LONGEST


class FakeRouter:
    credit, price, broken = 9.0, 0.05, False

    def __init__(self, key: str) -> None:
        pass

    def left(self) -> float:
        return self.credit

    def speak(self, model: str, voice: str, text: str) -> tuple[bytes, float]:
        if self.broken:
            raise OpenRouterError("no voice")
        return text.encode(), self.price

    def write(self, model: str, prompt: str) -> tuple[str, float]:
        return speech(prompt), 0.1


def speech(prompt: str) -> str:
    facts = json.loads(prompt[prompt.rindex("MATERIAL: ") + 10 :])
    return json.dumps(
        [{"place": f["place"], "text": f"Next {f['place']}."} for f in facts]
    )


@pytest.fixture
def studio(server, monkeypatch):  # noqa: F811
    """A writer, a voice and a recorder that need nothing outside."""

    def record(sound, text, title, folder):
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{text.split()[1]}{time.monotonic_ns()}.mp3"
        (folder / name).write_bytes(sound)
        return Spoken(f"{folder.name}/{name}", title, 12)

    monkeypatch.setenv(openrouter.KEY, "key")
    monkeypatch.setattr(radio_commands, "by_agy", lambda model: speech)
    monkeypatch.setattr(radio_commands, "OpenRouter", FakeRouter)
    monkeypatch.setattr(radio_commands, "record", record)
    monkeypatch.setattr(radio_commands.stories, "ask", lambda *a: None)
    return server[0] / "linernodes"


def test_the_host_is_in_the_playlist(studio):
    said = as_json("navidrome", "--host", "--every", 2, "--tracks", 4)
    assert said["host"][0]["id"] == said["tracks"][0]["id"]
    lines = (studio / "LinerNodes radio.m3u").read_text().splitlines()
    assert lines[3].startswith("#EXTINF:12,Radio: ")
    assert (studio / lines[4]).read_text() == "Next 0."
    with RadioStore() as store:
        assert store.spent(0) == pytest.approx(0.05 * len(said["host"]))
        assert len(store.last_said(9)) == len(said["host"])
    # The next one takes the place of the sounds, and of nothing else.
    before = set(studio.rglob("*.mp3"))
    mine = studio / "mine.mp3"
    mine.write_bytes(b"")
    as_json("navidrome", "--host", "--tracks", 4)
    after = set(studio.rglob("*.mp3"))
    assert mine in after and not before & after


@pytest.mark.parametrize(
    ("credit", "month", "why"), [(2.9, 2, "are left"), (9, 0, "this month")]
)
def test_the_money_is_guarded_and_the_radio_goes_on(
    studio, monkeypatch, credit, month, why
):
    monkeypatch.setattr(FakeRouter, "credit", credit)
    monkeypatch.setenv("LINERNODES_HOST_MONTH", str(month))
    assert why in run("navidrome", "--host", "--tracks", 3)
    assert not list(studio.rglob("*.mp3"))
    assert (studio / "LinerNodes radio.m3u").exists()


def test_the_month_ends_in_the_middle(studio, monkeypatch):
    monkeypatch.setenv("LINERNODES_HOST_MONTH", "0.05")
    assert "this month" in run("navidrome", "--host", "--every", 2, "--tracks", 6)
    assert len(list(studio.rglob("*.mp3"))) == 1


def test_no_voice_is_no_host(studio, monkeypatch):
    monkeypatch.setattr(FakeRouter, "broken", True)
    assert "cut short: no voice" in run("navidrome", "--host", "--tracks", 3)


def test_openrouter_writes_when_agy_does_not(studio, monkeypatch):
    def broken(model):
        def writer(prompt):
            raise HostError("agy did not answer")

        return writer

    monkeypatch.setattr(radio_commands, "by_agy", broken)
    assert "writing with OpenRouter" in run("navidrome", "--host", "--tracks", 1)
    with RadioStore() as store:
        assert store.spent(0) == pytest.approx(0.25)


def test_a_playlist_of_the_owner_costs_nothing(studio):
    studio.mkdir()
    (studio / "LinerNodes radio.m3u").write_text("#EXTM3U\nmine.flac\n")
    assert "left alone" in run("navidrome", "--host", code=1)
    with RadioStore() as store:
        assert store.spent(0) == 0


# --- What is asked outside


def test_the_key(tmp_path, monkeypatch):
    monkeypatch.delenv(openrouter.KEY, raising=False)
    file = tmp_path / ".env"
    file.write_text("OTHER=1\nexport OPENROUTER_API_KEY='abc'\n")
    assert find_key(file) == "abc"
    with pytest.raises(OpenRouterError, match="key_file"):
        find_key(None)
    monkeypatch.setenv(openrouter.KEY, "env")
    assert find_key(file) == "env"


class FakeHTTPS:
    answers: ClassVar[list[tuple[int, dict, bytes]]] = []
    asked: ClassVar[list[tuple[str, str]]] = []

    def __init__(self, place, timeout=None):
        assert place == openrouter.HOST

    def request(self, method, path, body=None, headers=None):
        self.asked.append((method, path))

    def getresponse(self):
        self.status, self.headers, self.body = self.answers.pop(0)
        return self

    def read(self):
        return self.body

    def close(self):
        pass


def test_openrouter(monkeypatch):
    monkeypatch.setattr(openrouter.http.client, "HTTPSConnection", FakeHTTPS)
    FakeHTTPS.asked = []
    sound = (200, {"Content-Type": "audio/mpeg", "X-Generation-Id": "gen 1"}, b"mp3")
    bill = (200, {}, b'{"data": {"total_cost": 0.004}}')
    FakeHTTPS.answers = [sound, (404, {}, b""), bill]
    router = OpenRouter("secret", sleep=lambda s: None)
    assert router.speak("m", "v", "hello") == (b"mp3", 0.004)
    assert FakeHTTPS.asked[-1] == ("GET", "/api/v1/generation?id=gen%201")
    FakeHTTPS.answers = [(200, {"Content-Type": "audio/mpeg"}, b"mp3")]
    assert router.speak("m", "v", "hello")[1] == pytest.approx(5 * openrouter.GUESS)
    FakeHTTPS.answers = [(200, {}, b'{"data": {"total_credits": 5, "total_usage": 2}}')]
    assert router.left() == 3
    FakeHTTPS.answers = [(402, {}, b'{"error": {"message": "no credit"}}')]
    with pytest.raises(OpenRouterError, match="402, no credit") as error:
        router.write("m", "p")
    assert "secret" not in str(error.value)


A, B = "561d854a-6a28-4aa7-8c99-323e6ce46c2a", "8e8a594f-2175-38c7-a871-abb68ec363e7"


class FakeWikis:
    def __init__(self, asked: list[str], place: str) -> None:
        self.asked, self.host = asked, place

    def post(self, path, form):
        self.asked.append(self.host)
        rows = [
            {
                "id": {"value": A},
                "article": {"value": f"https://{site}/wiki/L%27un_%26"},
            }
            for site in reversed(stories.SITES)
        ]
        return json.dumps({"results": {"bindings": rows}}).encode()

    def get(self, path):
        self.asked.append(self.host + path)
        return json.dumps({"query": {"pages": [{"extract": "A story."}]}}).encode()

    def close(self):
        pass


def test_a_story_is_asked_once(isolated_home):
    asked: list[str] = []
    with LookupStore() as lookups:
        for _ in range(2):
            stories.ask(lookups, [A, B, "id-Leader"], lambda p: FakeWikis(asked, p))
        assert stories.text(lookups, A) == "A story."
        assert stories.text(lookups, B) == stories.text(lookups, "x") == ""
    assert len(asked) == 2
    assert asked[1].startswith("en.wikipedia.org/") and asked[1].endswith("=L%27un_%26")
