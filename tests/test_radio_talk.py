import json
import random
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from linernodes.cli import radio_commands, radio_talk
from linernodes.radio import live
from linernodes.radio.chooser import Choice, Chooser, trust
from linernodes.radio.french import french
from linernodes.radio.host import gaps
from linernodes.radio.spotify import Found, Spotify, SpotifyError, steps
from linernodes.radio.store import RadioStore, Verdict
from linernodes.radio.talk import TalkError, checked, edited, understood

from .test_radio import home, run, shelf_of, track  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_live import program, serving
from .test_radio_navidrome import server  # noqa: F401
from .test_radio_picked import LINK, WHO, WORKS, FakeWikidata
from .test_radio_spotify import listened, uri, web  # noqa: F401

NAMES = {2: "Heard 2", 71: "Poison", 72: "Echo", 73: "Fourth", 74: "Fifth"}


def played(now: list, made: list[tuple[str, dict]]) -> list:
    """What Spotify does of these requests."""
    now = list(now)
    for method, body in made:
        if method == "POST":
            now[body["position"] : body["position"]] = body["uris"]
        else:
            old, before = body["range_start"], body["insert_before"]
            one = now.pop(old)
            now.insert(before - (before > old), one)
    return now


@pytest.mark.parametrize(
    ("now", "wanted", "most"),
    [
        ("abcdef", "abcdef", 0),
        ("abcdef", "bcdefa", 1),
        ("abcdef", "fabcde", 1),
        ("abcdef", "acdbef", 1),
        ("abcdef", "abcxdef", 1),
        ("abcdef", "fedcba", 6),
        ("abc", "xaybzc", 3),
        ("", "ab", 2),
    ],
)
def test_a_playlist_is_changed_by_the_fewest_requests(now, wanted, most):
    made = steps(list(now), list(wanted))
    assert played(list(now), made) == list(wanted)
    assert len(made) <= most


def test_the_numbers_are_those_before_any_change():
    asked = [
        {"do": "remove", "track": 1},
        {"do": "add", "artist": "x", "title": "y", "after": 1},
        {"do": "add", "artist": "x", "title": "z", "after": 1},
        {"do": "add", "artist": "x", "title": "lost", "after": 0},
        {"do": "move", "track": 4, "after": 2},
    ]
    found = {"y": "Y", "z": "Z"}
    made = edited("abcd", asked, lambda artist, title: found.get(title))
    assert "".join(made) == "YZbdc"
    order = [{"do": "order", "tracks": [3, 1, 2]}, {"do": "ban", "track": 1}]
    assert edited("abc", order, lambda *a: None) == ["c", "b"]


@pytest.mark.parametrize(
    "bad",
    [
        {"do": "remove", "track": 4},
        {"do": "remove", "track": 0},
        {"do": "remove", "track": True},
        {"do": "remove", "track": "1"},
        {"do": "move", "track": 1},
        {"do": "order", "tracks": [1, 2]},
        {"do": "order", "tracks": [1, 2, 2]},
        {"do": "judge", "track": 1, "verdict": "maybe"},
        {"do": "advise", "says": "more", "kind": "host", "name": "x"},
        {"do": "add", "artist": "x"},
        {"do": "create", "name": "x", "tracks": ["y"]},
        {"do": "create", "name": "x", "tracks": []},
        {"do": "make", "mood": "sad"},
        {"do": "erase the disk"},
        "remove",
    ],
)
def test_an_action_that_does_not_hold_is_refused(bad):
    with pytest.raises(TalkError):
        checked(bad, 3)
    said = json.dumps({"answer": "Fine.", "actions": [bad, {"do": "undo", "x": 1}]})
    answer = understood(f"```json\n{said}\n```", 3)
    assert answer.actions == [{"do": "undo"}] and len(answer.refused) == 1


def test_what_the_ai_answers_must_be_read():
    for said in ("", "no", '{"actions": []}', '{"answer": "x", "actions": 3}'):
        with pytest.raises(TalkError):
            understood(said, 3)


def test_the_host_is_missed_only_far_from_what_they_say(home):  # noqa: F811
    some = [Choice(track(shelf_of(), "First 1"), "", "")] * 12
    assert gaps(some, {0, 4, 8}, 4, lambda c: 0) == []
    assert gaps(some, {0, 9}, 4, lambda c: 0) == [4]
    assert gaps(some, set(), 4, lambda c: 0) == [0, 4, 8]


def test_a_passage_judged_bad_is_not_made_again(home):  # noqa: F811
    shelf = shelf_of()
    first = track(shelf, "First 1")

    def after(store: RadioStore) -> list[Choice]:
        return [
            Chooser(shelf, store, rng=random.Random(n)).after(first) for n in range(60)
        ]

    with RadioStore() as store:
        before = {c.track.recording for c in after(store) if c.kind != "favourite"}
        gone = min(before)
        pair = (first.recording, gone)
        store.judge(1, Verdict(LINK, *pair, "genre", "Same.", "bad"))
        assert gone not in {
            c.track.recording for c in after(store) if c.kind != "favourite"
        }
        store.judge(2, Verdict(LINK, *pair, "genre", "Same.", "good"))
        assert gone in {c.track.recording for c in after(store)}


def test_trust_goes_from_half_to_twice():
    assert trust([("genre", "good")] * 500)["genre"] == pytest.approx(2, abs=0.02)
    assert trust([("genre", "bad")] * 500)["genre"] == pytest.approx(0.5, abs=0.01)
    assert trust([("genre", "bad"), ("genre", "good")])["genre"] == 1


# --- With an account


class Home:
    """A playlist of the owner on Spotify."""

    def __init__(self, *numbers: int) -> None:
        self.lists = {LINK: [uri(n) for n in numbers]}
        self.playing, self.asked = None, []
        self.other = False  # holds something else than tracks

    def found(self, one: str) -> Found:
        title = NAMES[int(one.rpartition(":")[2])]
        return Found(one, title, ((WHO, "The Band"),), "Poison", 2018, 200)

    def call(self, method, path, body=None):
        place, _, query = path.partition("?")
        self.asked.append((method, place))
        if place == "/me/player/currently-playing":
            if not self.playing:
                return {}
            home_ = {"uri": f"spotify:playlist:{LINK[-22:]}"}
            return {
                "is_playing": True,
                "item": {"uri": self.playing},
                "context": home_,
            }
        if place.startswith("/me/player"):
            return {}
        if place == "/search":
            wanted = parse_qs(query)["q"][0]
            some = [n for n, t in NAMES.items() if f'track:"{t}"' in wanted]
            return {"tracks": {"items": [self.item(uri(n)) for n in some]}}
        if place == "/me/playlists":
            self.lists["https://open.spotify.com/playlist/" + "n" * 22] = []
            return {"id": "n" * 22}
        address = "https://open.spotify.com/playlist/" + place.split("/")[2]
        tracks = self.lists[address]
        if not place.endswith("/items"):
            return {"name": "Mine" if address == LINK else "New"}
        if method == "GET":
            at = int(parse_qs(query)["offset"][0])
            items = [{"item": self.item(u)} for u in tracks[at : at + 50]]
            if self.other:
                items.append({"item": {"type": "episode", "id": "x"}})
            return {"items": items, "next": None}
        if method == "DELETE":
            gone = {one["uri"] for one in body["items"]}
            tracks[:] = [u for u in tracks if u not in gone]
        elif "position" in body or method == "PUT":
            tracks[:] = played(tracks, [(method, body)])
        else:
            tracks += body["uris"]
        return {"snapshot_id": "s"}

    def item(self, one: str) -> dict:
        found = self.found(one)
        return {
            "type": "track",
            "id": one[-22:],
            "uri": one,
            "name": found.title,
            "artists": [{"id": WHO, "name": "The Band"}],
            "album": {"name": "Poison", "release_date": "2018"},
            "duration_ms": 200_000,
        }


@pytest.fixture
def mine(listened, studio, monkeypatch):  # noqa: F811
    """A playlist of the owner, presented by the host."""
    theirs = Home(2, 71, 72, 73)
    monkeypatch.setattr(Spotify, "_call", lambda self, *a: theirs.call(*a))
    monkeypatch.setattr(
        radio_commands, "PoliteClient", lambda *a, **k: FakeWikidata(*WORKS)
    )
    run("present", LINK, "--every", 2)
    theirs.asked.clear()
    return theirs


def do(*actions, code=0) -> dict:
    said = run("do", json.dumps(actions), "--json", code=code)
    return json.loads(said[said.index("{") :].splitlines()[0])


def titles() -> list[str]:
    return [t["title"] for t in program(live.default_folder())["tracks"]]


def test_the_playlist_the_program_and_the_host_change_together(mine):
    before = program(live.default_folder())["tracks"]
    assert before[0]["voice"] and before[2]["voice"]
    said = do(
        {"do": "remove", "track": 2},
        {"do": "add", "artist": "The Band", "title": "Fifth", "after": 4},
    )
    assert said["state"] == "done"
    assert said["done"] == ["Retiré : « Poison »", "Ajouté : « Fifth »"]
    assert mine.lists[LINK] == [uri(n) for n in (2, 72, 73, 74)]
    after = program(live.default_folder())["tracks"]
    assert [t["title"] for t in after] == ["Heard 2", "Echo", "Fourth", "Fifth"]
    assert after[0]["voice"] == before[0]["voice"]
    # It named the track before, which is gone.
    assert after[1]["voice"] != before[2]["voice"]
    assert do({"do": "undo"})["done"] == ["Playlist remise comme avant"]
    assert mine.lists[LINK] == [uri(n) for n in (2, 71, 72, 73)]
    # What was said there is said again, not paid for again.
    again = program(live.default_folder())["tracks"]
    assert [(t["uri"], t["voice"]) for t in again] == [
        (t["uri"], t["voice"]) for t in before
    ]
    voices = live.default_folder() / "voices"
    assert all((voices / t["voice"]).exists() for t in again if t["voice"])


def test_the_host_speaks_where_a_changed_playlist_misses_them(mine):
    mine.lists[LINK] += [uri(74)]  # by hand, on the phone
    mine.lists[LINK].remove(uri(72))
    folder = live.default_folder()
    do({"do": "judge", "verdict": "good"})
    assert titles() == ["Heard 2", "Poison", "Fourth", "Fifth"]
    voices = [t["voice"] for t in program(folder)["tracks"]]
    assert voices[0] and all((folder / "voices" / v).exists() for v in voices if v)


def test_never_an_empty_playlist_nor_one_with_podcasts(mine):
    every = [{"do": "remove", "track": n} for n in range(1, 5)]
    assert "serait vide" in do(*every)["done"][0]
    assert not {"DELETE", "PUT", "POST"} & {method for method, _ in mine.asked}
    mine.other = True
    said = do(every[0], code=1)
    assert said["state"] == "failed" and "something else" in said["done"][0]
    assert len(mine.lists[LINK]) == 4


def test_a_track_not_found_is_told(mine):
    said = do(
        {"do": "add", "artist": "Somebody", "title": "Fifth"},
        {"do": "add", "artist": "The Band", "title": "Nothing"},
        {"do": "add", "artist": "The Band", "title": "Echo"},
    )
    assert [one.split(" :")[0] for one in said["done"]] == [
        "Introuvable",
        "Introuvable",
        "Déjà là",
    ]


def test_a_track_stays_when_what_replaces_it_is_not_found(mine):
    before = titles()
    lost = {"do": "add", "artist": "The Band", "title": "Nothing"}
    said = do({"do": "remove", "track": 2}, lost)
    assert said["done"] == [
        "Introuvable : Nothing, The Band",
        "Rien n'est retiré, faute de remplaçant",
    ]
    assert titles() == before
    do({"do": "ban", "track": 2}, lost)
    assert len(titles()) == len(before) - 1


def test_the_track_that_plays_is_skipped_when_taken_off(mine):
    mine.playing = uri(71)
    do({"do": "ban", "track": 2})
    assert ("POST", "/me/player/next") in mine.asked
    with RadioStore() as store:
        assert "ban" in store.opinions().values()
    assert titles() == ["Heard 2", "Echo", "Fourth"]


def test_a_verdict_is_kept_with_its_reason(mine):
    folder = live.default_folder()
    data = program(folder)
    data["tracks"][2] |= {"why": "Same bass player.", "kind": "musician"}
    (folder / live.PROGRAM).write_text(json.dumps(data))
    do({"do": "judge", "track": 3, "verdict": "bad", "note": "Not the same mood"})
    with RadioStore() as store:
        (one,) = store.verdicts().values()
    assert one.note == "Not the same mood"
    assert (one.kind, one.why) == ("musician", "Same bass player.")
    now = program(folder)["tracks"][2]
    assert now["why"] == "" and now["voice"] != data["tracks"][2]["voice"]


def test_a_verdict_is_taken_back(mine):
    for verdict in ("bad", "none"):
        do({"do": "judge", "track": 3, "verdict": verdict})
    with RadioStore() as store:
        assert store.verdicts() == {}


def test_the_words_go_to_the_ai_with_what_is_known(mine, monkeypatch):
    prompts = []

    def answer(self, prompt):
        prompts.append(prompt)
        return json.dumps(
            {"answer": "Parce que.", "actions": [{"do": "remove", "track": 99}]}
        )

    monkeypatch.setattr(radio_commands.Purse, "write", answer)
    mine.playing = uri(72)
    said = json.loads(run("talk", "Pourquoi Echo ?", "--json"))
    assert said["answer"] == "Parce que." and "99" in said["done"][0]
    data = json.loads(prompts[0].split("DATA: ", 2)[2].split("\n\nTHEY SAY")[0])
    assert data["track_that_plays"] == data["track_they_speak_of"] == 3
    assert data["tracks"][2]["title"] == "Echo"
    run("talk", "Et après ?")
    assert '"they": "Pourquoi Echo ?"' in prompts[1]


def test_a_new_playlist_is_made_and_presented(mine):
    tracks = [{"artist": "The Band", "title": t} for t in ("Fifth", "Echo", "Lost")]
    said = do({"do": "create", "name": "New", "tracks": tracks})
    assert "Playlist créée" in said["done"][0] and "Lost" in said["done"][1]
    new = "https://open.spotify.com/playlist/" + "n" * 22
    assert mine.lists[new] == [uri(74), uri(72)]
    known = program(live.default_folder())
    assert {p["address"] for p in known["playlists"]} == {LINK, new}


def test_show_tells_why(mine):
    mine.playing = uri(71)
    said = json.loads(run("show", "--json"))
    assert (said["name"], said["playing"], said["host"]) == ("Mine", 2, True)
    assert [t["number"] for t in said["tracks"]] == [1, 2, 3, 4]
    assert "Echo" in run("show")


def test_the_app_talks_and_reads_the_answer(mine):
    folder, desk = live.default_folder(), radio_talk.Desk()
    body = {
        "text": "Bien vu",
        "playlist": LINK,
        "uri": uri(71),
        "actions": [{"do": "judge", "track": "this", "verdict": "good"}],
    }
    mark = {live.MARK: "1"}
    with serving(folder) as ask:
        assert ask("POST", "/talk", json.dumps(body).encode(), **mark)[0] == 400
    from linernodes.radio.live import server as made

    served = made(folder, 0, lambda *a: None)
    served.server_close()
    assert served.talk is None and served.talks() == []
    number = desk.talk(body["text"], LINK, uri(71), body["actions"])
    until = time.time() + 10
    while time.time() < until:
        (said,) = desk.talks()
        if said["state"] == "done":
            break
        time.sleep(0.02)
    assert (said["number"], said["state"], said["about"]) == (number, "done", "Poison")
    assert "validé" in said["done"][0]
    desk.quick.shutdown()
    desk.slow.shutdown()


def test_a_button_never_takes_one_track_for_another(mine):
    mine.playing = uri(71)
    take = [{"do": "remove", "track": "this"}]
    with RadioStore() as store, pytest.raises(TalkError, match="plus dans"):
        radio_talk.discuss(store, "Retirer", LINK, uri(74), take)
    with RadioStore() as store:
        radio_talk.discuss(store, "Retirer", LINK, uri(72), take)
    assert mine.lists[LINK] == [uri(n) for n in (2, 71, 73)]


def test_a_talk_that_got_lost_is_not_waited_for(isolated_home):
    with RadioStore() as store:
        store.ask(int(time.time()) - 10_000, "", "", "Hello?")
    (said,) = radio_talk.Desk().talks()
    assert said["state"] == "failed"


def test_nothing_said_is_ever_deleted(isolated_home):
    with RadioStore() as store:
        store.ask(1, "", "", "x")
        store.judge(1, Verdict("", "a", "b", "", "", "bad"))
        store.changed(1, "x", ["a"])
        for table in ("talks", "judged", "revisions"):
            with pytest.raises(Exception, match="never deleted"):
                store.conn.execute(f"DELETE FROM {table}")


def test_what_plays_is_asked_in_the_words_of_spotify(isolated_home, monkeypatch):
    said = {
        "is_playing": True,
        "item": {"uri": uri(1)},
        "context": {"uri": "spotify:album:x"},
    }
    monkeypatch.setattr(Spotify, "_call", lambda *a: said)
    assert Spotify().playing() == (uri(1), "")
    said["is_playing"] = False
    assert Spotify().playing() is None
    assert urlsplit(LINK).path.startswith("/playlist/")
    assert issubclass(SpotifyError, RuntimeError)


@pytest.mark.parametrize(
    ("why", "said"),
    [
        (
            "Marcus Miller, who arranged on the one before, leads here.",
            (
                "Marcus Miller a fait les arrangements sur le titre d'avant, et est en tête "
                "d'affiche ici."
            ),
        ),
        (
            "Ron Carter plays double bass on both.",
            "Sur les deux titres, Ron Carter joue de la contrebasse.",
        ),
        (
            "Both are Jazz and Jazz Fusion.",
            "Les mêmes genres : Jazz et Jazz Fusion.",
        ),
        ("Both came out on Blue Note.", "Tous deux parus chez Blue Note."),
        ("Something else.", "Something else."),
        ("", ""),
    ],
)
def test_the_reasons_in_french(why, said):
    assert french(why) == said


def test_the_actions_of_an_agent_are_not_shown_as_words(isolated_home):
    with RadioStore() as store:
        store.ask(1, "", "", '[{"do": "undo"}]')
        store.ask(1, "", "", "Undo that")
    asked = [one["asked"] for one in radio_talk.Desk().talks()]
    assert asked == ["Demandé par un agent", "Undo that"]
