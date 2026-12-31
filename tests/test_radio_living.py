"""What the owner says of a track has effects, and the radio that goes on by itself."""

import json
import time
from dataclasses import replace
from itertools import pairwise

import pytest

from linernodes.cli import (
    radio_albums,
    radio_commands,
    radio_live,
    radio_notes,
)
from linernodes.radio import live
from linernodes.radio.chooser import Choice, Chooser
from linernodes.radio.find import Entry
from linernodes.radio.host import albums, openings, voice_name, write
from linernodes.radio.onair import AHEAD, LATE, on_air
from linernodes.radio.store import Aired, RadioStore, Remark
from linernodes.radio.talk import TalkError, checked
from linernodes.radio.timeless import lasting, lasts

from .test_radio import home, run, shelf_of, track  # noqa: F401
from .test_radio_comments import two_parts
from .test_radio_files import act, mine_at_home, shown  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_journal import album, vault  # noqa: F401
from .test_radio_live import program, serving
from .test_radio_navidrome import server  # noqa: F401
from .test_radio_picked import LINK
from .test_radio_spotify import listened, uri, web  # noqa: F401
from .test_radio_talk import do, mine  # noqa: F401

MARK = {live.MARK: "1"}


# --- What is said stays true


@pytest.mark.parametrize(
    "said",
    [
        "Vous l'avez beaucoup écouté en 2025.",
        "Il l'enregistre en 1959, un an après la mort de son père.",
        "You played it a lot in 2022.",
        "C'est la première fois qu'il chante sur un disque.",
        "Le groupe se sépare dix ans plus tard.",
    ],
)
def test_what_holds_in_ten_years_is_kept(said):
    assert lasts(said)


@pytest.mark.parametrize(
    "said",
    [
        "Un titre que vous avez écouté pour la dernière fois en 2022.",
        "Vous l'avez écouté en boucle hier.",
        "Il est sorti il y a dix ans.",
        "Vous ne l'avez jamais entendu.",
        "The album came out last year.",
        "Un disque paru récemment.",
    ],
)
def test_what_is_true_only_once_is_taken_out(said):
    assert lasting(f"Voici Echo. {said} Bonne écoute.") == "Voici Echo. Bonne écoute."


def test_a_piece_that_only_held_today_is_not_said():
    given = [{"place": 0, "next": {"title": "x"}}, {"place": 1, "next": {"title": "y"}}]
    said = json.dumps(
        [
            {"place": 0, "link": "", "text": "Vous l'avez écouté hier."},
            {"place": 1, "link": "Hier encore.", "text": "Un air. Paru récemment."},
        ]
    )
    (one,) = write(lambda prompt: said, given, "French")
    assert (one.place, one.text, one.link) == (1, "Un air.", "")


# --- Likes


def test_a_like_on_spotify_counts_at_home(home):  # noqa: F811
    shelf = shelf_of()
    liked = track(shelf, "First 1")
    with RadioStore() as store:
        store.say(1, "spotify:track:x", "Leader", "First 1", "like")
        choosing = Chooser(shelf, store)
        choosing._read_store()
        assert choosing._opinions[liked.recording] == "like"
        assert choosing.taste.weight(track(shelf, "First 2")) > 1
        store.say(2, "spotify:track:x", "Leader", "First 1", "none")
        choosing._read_store()
        assert choosing.taste.weight(track(shelf, "First 2")) == 1
        # Another title of an artist of the shelf: a vote for the artist.
        store.say(3, "spotify:track:y", "Leader", "Elsewhere", "like")
        choosing._read_store()
        assert choosing.taste.weight(track(shelf, "First 2")) > 1


def test_a_like_in_a_presented_playlist_is_kept(mine):  # noqa: F811
    """Nothing was offered by the radio there: the like used to be lost."""
    (one, *_) = program(live.default_folder())["tracks"]
    found = radio_notes.known(one["id"])
    assert found and (found.artist, found.title) == (one["artist"], one["title"])
    assert radio_notes.known(one["uri"]) == found
    assert radio_notes.known("spotify:track:" + "z" * 22) is None


def test_the_app_is_told_what_follows_from_a_like(home, tmp_path):  # noqa: F811
    choice = Choice(track(shelf_of(), "First 1"), "start", "")
    live.save(tmp_path, [choice], {}, {}, 5)
    like = {"id": choice.track.recording, "says": "like"}

    def lost(identity, says):
        raise LookupError(identity)

    with serving(tmp_path, lambda *what: "Aimé") as ask:
        status, body = ask("POST", "/say", json.dumps(like), **MARK)
        assert (status, json.loads(body)) == (200, {"told": "Aimé"})
        none = json.dumps(like | {"says": "none"})
        assert ask("POST", "/say", none, **MARK)[0] == 200
    with serving(tmp_path, lost) as ask:  # never "Aimé" for a like that is lost
        assert ask("POST", "/say", json.dumps(like), **MARK)[0] == 400


# --- What the owner writes


def test_a_remark_is_kept_shown_and_taken_back(mine):  # noqa: F811
    done = do({"do": "note", "track": 1, "text": "Entendu  à Lisbonne."})
    assert "Noté sur" in str(done)
    tracks = program(live.default_folder())["tracks"]
    radio_notes.mark(tracks)
    (note,) = tracks[0]["notes"]
    assert note["text"] == "Entendu à Lisbonne." and not tracks[1]["notes"]
    do({"do": "like", "track": 1})
    radio_notes.mark(tracks)
    assert tracks[0]["opinion"] == "like"
    do({"do": "unlike", "track": 1}, {"do": "erase", "note": note["id"]})
    radio_notes.mark(tracks)
    assert (tracks[0]["opinion"], tracks[0]["notes"]) == ("", [])
    with RadioStore() as store:  # taken back, not deleted
        assert store.conn.execute("SELECT COUNT(*) FROM remarks").fetchone()[0] == 1
        with pytest.raises(Exception, match="never deleted"):
            store.conn.execute("DELETE FROM remarks")


def test_a_remark_goes_to_the_note_in_markdown(home, vault, monkeypatch):  # noqa: F811
    path = album(vault, "First (1965)", title="First", albumartist="Leader")
    mine_before = path.read_text()
    one = track(shelf_of(), "First 1")
    with RadioStore() as store:
        known = radio_notes.known(one.path)
        assert known
        kept = radio_notes.keep(store, known, "Mon père l'écoutait en voiture.")
    config = radio_commands.ConfigManager()
    config.set("notes", "dir", str(vault))
    config.save_config()
    assert radio_notes.write() == []
    text = path.read_text()
    assert "# mes notes" in text and "Mon père l'écoutait en voiture." in text
    assert "Mine." in text and text.startswith(mine_before.split("# notes")[0][:20])
    with RadioStore() as store:
        gone = store.unremark(int(time.time()), kept.number)
        assert gone
    radio_notes.write([gone])
    assert "Mon père" not in path.read_text()


def test_the_host_reads_what_was_written(home, studio, monkeypatch):  # noqa: F811
    prompts = []

    def writer(prompt):
        prompts.append(prompt)
        return "[]"

    monkeypatch.setattr(radio_commands, "by_agy", lambda model: writer)
    shelf = shelf_of()
    first, second = track(shelf, "First 1"), track(shelf, "Second 1")
    with RadioStore() as store:
        store.remark(
            Remark(0, 1, "x", second.artist, "", "", "", None, second.title, "Lisbonne")
        )
        choices = [Choice(first, "start", ""), Choice(second, "tune", "Same.")]
        radio_commands._present(
            shelf, choices, store, studio / "v", "x", 3, beside={0}, again={1: ""}
        )
    assert "Lisbonne" in prompts[0] and "last in" not in prompts[0]


def test_a_compilation_is_chosen_once():
    names = iter("abcde")

    class Same:
        def first(self, start):
            return self.after(None)

        def after(self, track):
            name = next(names)
            one = type("T", (), {"artist": name, "album": "Box"})()
            return type("C", (), {"track": one})()

    whole = [Entry(f"T{n}", "Various", "Box", 2000, 60) for n in range(6)]
    alone = radio_albums.chosen(
        Same(),
        None,
        1,
        lambda t: whole,
    )
    names = iter("abcdefghijklmnopqrstuvwxyz")
    assert radio_albums.chosen(Same(), None, 2, lambda t: whole) == alone


def test_the_phone_writes_a_note(tmp_path):
    noted = []
    with serving(tmp_path) as ask:
        good = {"id": "x", "text": " Un  mot "}
        assert ask("POST", "/note", json.dumps(good), **MARK)[0] == 404
        ask.running.note = lambda *what: noted.append(what) or {"told": "Noté"}
        assert ask("POST", "/note", json.dumps(good))[0] == 404
        status, body = ask("POST", "/note", json.dumps(good), **MARK)
        assert (status, json.loads(body)) == (200, {"told": "Noté"})
        for bad in ({"id": "x"}, {"id": "x", "text": " "}, [], "x"):
            assert ask("POST", "/note", json.dumps(bad), **MARK)[0] == 400
        forget = {"id": "x", "forget": 3}
        assert ask("POST", "/note", json.dumps(forget), **MARK)[0] == 200
    assert noted == [("x", "Un mot", None), ("x", "", 3)]


# --- A word on one track


def test_the_host_speaks_of_one_track_of_a_silent_playlist(mine):  # noqa: F811
    do({"do": "silence"})
    assert not any(t["voice"] for t in program(live.default_folder())["tracks"])
    do({"do": "retell", "track": 3})
    voices = [bool(t["voice"]) for t in program(live.default_folder())["tracks"]]
    assert voices[2] and sum(voices) == 1
    do({"do": "remove", "track": 1})  # and they do not come back everywhere for it
    assert sum(bool(t["voice"]) for t in program(live.default_folder())["tracks"]) == 1


def test_the_same_in_the_files_of_the_owner(mine_at_home):  # noqa: F811
    act(mine_at_home, {"do": "silence"})
    act(mine_at_home, {"do": "retell", "track": 2})
    for one in act.slow:
        one()
    items = shown(mine_at_home)["items"]
    assert [i["host"] for i in items].count(True) == 1 and items[1]["host"]


def test_the_app_names_tracks_by_their_address(mine_at_home):  # noqa: F811
    local = mine_at_home
    ids = [t["id"] for t in shown(local)["items"] if not t["host"]]
    wanted = [*ids[2:], *ids[:2]]
    act(local, {"do": "order", "tracks": wanted})
    assert [t["id"] for t in shown(local)["items"] if not t["host"]] == wanted
    act(local, {"do": "remove", "track": ids[0]}, {"do": "remove", "track": ids[1]})
    assert [t["id"] for t in shown(local)["items"] if not t["host"]] == ids[2:]
    with pytest.raises(TalkError, match="changé"):
        act(local, {"do": "remove", "track": ids[0]})


# --- Albums


def of_album(name: str, count: int) -> list[Choice]:
    one = track(shelf_of(), "First 1")
    return [
        Choice(replace(one, album=name, album_id=name, title=f"{name}{n}"), "", "")
        for n in range(count)
    ]


def test_the_host_opens_each_album_and_lets_it_play(home):  # noqa: F811
    whole = [*of_album("A", 5), *of_album("B", 4)]
    assert albums(whole) == [range(5), range(5, 9)]
    assert openings(whole) == [0, 5]
    assert openings([*of_album("A", 9)]) == []  # one album is no list of albums
    mixed = [*of_album("A", 4), *(c for n in "BCDEFGHI" for c in of_album(n, 1))]
    assert openings(mixed) == []


def test_a_playlist_of_whole_albums(studio, monkeypatch):  # noqa: F811
    monkeypatch.setattr(radio_albums, "LEAST", 2)
    said = radio_albums.make(True, count=2, name="Deux", host=False)
    lines = (studio / "Deux.m3u").read_text().splitlines()
    files = [line for line in lines if not line.startswith("#")]
    assert len(files) == 4 and "2 «" not in said["answer"]
    for one, two in (files[:2], files[2:]):
        assert "/1 é" in one and "/2 é" in two
        assert one.rpartition("/")[0] == two.rpartition("/")[0]
    # The same name again is another playlist.
    radio_albums.make(True, count=1, name="Deux", host=False)
    assert (studio / "Deux 2.m3u").exists()


def test_the_albums_that_are_named(studio):  # noqa: F811
    named = [{"artist": "Singer", "title": "Second"}, {"artist": "No", "title": "One"}]
    said = radio_albums.make(True, name="Mine", host=False, named=named)
    assert said["missing"] == ["One, No"] and "« Second »" in said["answer"]
    with pytest.raises(TalkError):
        radio_albums.make(True, name="None", host=False, named=named[1:])


def test_an_album_on_spotify_is_asked_whole():
    from linernodes.radio.spotify import Spotify

    def item(n):
        artist = {"id": "a", "name": "Miles"}
        return {
            "id": f"{n}",
            "uri": f"spotify:track:{n}",
            "name": f"T{n}",
            "artists": [artist],
            "duration_ms": 1000,
            "type": "track",
        }

    asked = []
    one = Spotify.__new__(Spotify)

    def call(method, path, body=None):
        asked.append((method, path, body))
        if path.startswith("/tracks/"):
            return {"album": {"id": "al", "name": "Tutu", "album_type": "album"}}
        if path.startswith("/search"):
            miles = [{"name": "Miles"}]
            return {
                "albums": {
                    "items": [
                        {"id": "no", "name": "Tutu", "artists": [{"name": "X"}]},
                        {"id": "live", "name": "Tutu Live", "artists": miles},
                        {"id": "al", "name": "Tutu", "artists": miles},
                    ]
                }
            }
        more = "offset=0" in path
        return {"items": [item(1 if more else 2)], "next": "x" if more else None}

    one._call = call  # type: ignore[method-assign]
    found = one.album("spotify:track:1")
    assert [(t.title, t.album) for t in found] == [("T1", "Tutu"), ("T2", "Tutu")]
    assert [t.title for t in one.named_album("Miles", "Tutu")] == ["T1", "T2"]
    assert "/albums/al/" in asked[-1][1]
    one.play(LINK, "spotify:track:2")
    method, path, body = asked[-1]
    assert (method, path) == ("PUT", "/me/player/play")
    assert body["offset"] == {"uri": "spotify:track:2"}


def test_albums_are_an_action():
    named = {"do": "albums", "albums": [{"artist": "a", "title": "b"}]}
    assert checked(named, 0)["albums"] == [{"artist": "a", "title": "b"}]
    assert checked({"do": "albums"}, 0)["count"] == 6
    for bad in ({"count": 99}, {"albums": ["x"]}, {"mood": "sad"}):
        with pytest.raises(TalkError):
            checked({"do": "albums", **bad}, 0)


# --- The radio that never stops


@pytest.fixture
def station(studio, tmp_path, monkeypatch):  # noqa: F811
    music = tmp_path / "music here"
    for one in shelf_of().tracks:
        (music / one.path).parent.mkdir(parents=True, exist_ok=True)
        (music / one.path).write_bytes(b"sound")
    monkeypatch.setattr(radio_live, "_file", lambda path: music / path)
    made = radio_live.Station(print)
    yield made
    made._voices.shutdown(wait=True)


def test_the_clock_goes_on_and_nothing_runs(home):  # noqa: F811
    shelf, made = shelf_of(), []

    with RadioStore() as store:

        def choosers(known):
            made.append(len(known))
            choosing = Chooser(shelf, store)
            choosing.resume(shelf.by_path[one.path] for one in known)
            return choosing

        there = on_air(store, choosers, 1_000_000)
        assert len(there) == AHEAD + 1
        assert there[0].starts_at <= 1_000_000 < there[0].ends_at
        assert all(a.ends_at == b.starts_at for a, b in pairwise(there))
        # Asked again at once: the same, and the library is not looked at.
        assert on_air(store, choosers, 1_000_010) == there and len(made) == 1
        # What was planned is what plays later.
        later = on_air(store, choosers, there[2].starts_at + 5)
        assert later[0] == there[2]
        # After a week without anybody, only the last hours are imagined.
        week = 1_000_000 + 7 * 86_400
        there = on_air(store, choosers, week)
        assert there[0].starts_at <= week < there[0].ends_at
        count = store.conn.execute("SELECT COUNT(*) FROM aired").fetchone()[0]
        assert count < 2 * (LATE / 200 + AHEAD) + 9


def test_the_clock_follows_who_listens(station):
    items = [i for i in station.shown()["items"] if not i["host"]]
    third = items[2]
    now = station.begins(third["number"], 20)
    first = next(i for i in now["items"] if not i["host"])
    assert first["number"] == third["number"] and 19 <= now["position"] <= 22
    # A track that is no longer planned changes nothing.
    assert station.begins(10_000)["items"][0]["number"] == third["number"]


def test_the_phone_gets_the_sounds_that_are_on(station):
    shown_ = station.shown()["items"]
    ids = {item.id for item in station.items()}
    assert {i["id"] for i in shown_} <= ids


def test_an_opinion_changes_what_was_planned(station):
    before = [i["number"] for i in station.shown()["items"] if not i["host"]]
    with RadioStore() as store:
        gone = store.aired(int(time.time()))[4]
        store.say(1, gone.recording, gone.artist, gone.title, "ban")
        starts = [one.starts_at for one in store.aired(int(time.time()), 2)]
    station.think_again()
    items = [i for i in station.shown()["items"] if not i["host"]]
    assert [i["starts_at"] for i in items[:2]] == starts  # those may play already
    assert gone.title not in [i["title"] for i in items[2:]]
    assert len(items) == len(before)


def test_the_host_speaks_on_the_air_only_for_a_listener(station, monkeypatch):
    monkeypatch.setattr(radio_live, "every", lambda: 2)
    monkeypatch.setattr(radio_commands, "by_agy", lambda model: two_parts)
    said = [i for i in station.shown()["items"] if i["host"]]
    with RadioStore() as store:
        assert not said and store.spent(0) == 0
        first = store.aired(int(time.time()), 1)[0]
        station.begins(first.number)
        station._voices.shutdown(wait=True)
        assert store.spent(0) > 0
    items = station.shown()["items"]
    voices = [n for n, i in enumerate(items) if i["host"]]
    assert voices and all(items[n + 1]["number"] % 2 == 0 for n in voices[-1:])
    assert {items[n]["id"] for n in voices} <= {i.id for i in station.items()}


def test_the_air_is_served(tmp_path):
    begun = []

    class Fake:
        def shown(self):
            return {"items": []}

        def begins(self, number, position=0):
            begun.append((number, position))
            return {"items": [number]}

    with serving(tmp_path) as ask:
        assert ask("GET", "/live.json")[0] == 404
        ask.running.station = Fake()
        assert json.loads(ask("GET", "/live.json")[1]) == {"items": []}
        said = json.dumps({"begins": 4, "position": 9})
        assert ask("POST", "/live", said)[0] == 404
        assert json.loads(ask("POST", "/live", said, **MARK)[1]) == {"items": [4]}
        assert ask("POST", "/live", "{}", **MARK)[0] == 400
    assert begun == [(4, 9)]


def test_going_past_a_track_shortens_it(isolated_home):
    def one(at):
        return Aired(0, at, 100, "r", "p", "a", "t", "al", "k", "w")

    with RadioStore() as store:
        store.air([one(0), one(100), one(200)])
        store.begins(3, 50)
        found = store.last_aired(3)
        assert [(a.starts_at, a.seconds) for a in found] == [
            (0, 50),
            (50, 0),
            (50, 100),
        ]


def test_the_own_names_are_read_without_the_library(home, monkeypatch):  # noqa: F811
    one = track(shelf_of(), "First 1")
    monkeypatch.setattr(radio_commands, "_shelf", None)
    found = radio_live.owned(one.path)
    assert found and (found.recording, found.title) == (one.recording, one.title)
    assert radio_live.album_of(one.path) == "First" and not radio_live.album_of("x")


def test_the_app_reads_what_the_host_says_in_the_files(mine_at_home):  # noqa: F811
    assert all("text" not in item for item in shown(mine_at_home)["items"])
    files = [i.file.stem for i in mine_at_home.items(mine_at_home.folder / "Mine.m3u")]
    mine_at_home.words = lambda: {name: f"Words of {name}" for name in files}
    items = shown(mine_at_home)["items"]
    for name, item in zip(files, items, strict=True):
        assert item.get("text") == (f"Words of {name}" if item["host"] else None)
    assert any(item["host"] for item in items)


def test_a_voice_is_known_by_its_words(home):  # noqa: F811
    with RadioStore() as store:
        store.spoke(1, "x", "r", "Bonjour", 0)
    assert radio_live.words() == {voice_name("Bonjour"): "Bonjour"}
