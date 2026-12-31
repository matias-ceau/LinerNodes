"""What the host knows, what they are taught, and what they repair by themselves."""

import json
import sqlite3
from itertools import pairwise

import pytest

from linernodes.backend.database.database import LinerDatabase
from linernodes.cli import radio_commands, radio_covers, radio_talk
from linernodes.config.config_manager import ConfigManager
from linernodes.radio import live
from linernodes.radio.atlas import Atlas
from linernodes.radio.french import french
from linernodes.radio.knowing import Heard, Knowing, said, touching
from linernodes.radio.picked import tie
from linernodes.radio.store import Fact, RadioStore
from linernodes.radio.talk import TalkError, checked, understood

from .test_radio import home, reasons, run, shelf_of, track  # noqa: F401
from .test_radio_files import act, mine_at_home, shown  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_journal import book, someone, vault  # noqa: F401
from .test_radio_live import program
from .test_radio_navidrome import server  # noqa: F401
from .test_radio_picked import LINK
from .test_radio_spotify import listened, web  # noqa: F401
from .test_radio_talk import do, mine  # noqa: F401


def one_person(*names: str) -> Fact:
    return Fact(1, 1, "same", list(names), "")


def listens(**times: int) -> None:
    """How often each artist was heard, by their ID."""
    with LinerDatabase().connection() as conn:
        for artist, count in times.items():
            conn.execute(
                "INSERT OR REPLACE INTO entity_listens (entity_id, listens, first_at, last_at) "
                "VALUES (?, ?, 1, 1)",
                (f"artist:id-{artist}", count),
            )


# --- What is taught


def test_what_is_taught_is_kept_once_and_never_deleted(isolated_home):
    with RadioStore() as store:
        first = store.learn(1, "same", ["AFX", "Aphex Twin"], "")
        assert store.learn(2, "same", ["AFX", "Aphex Twin"], "") == first
        assert store.facts() == [first]
        assert store.unlearn(3, first.number) == first
        assert store.unlearn(4, first.number) is None and store.facts() == []
        with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
            store.conn.execute("DELETE FROM facts")
        # Taught again after it was taken back.
        assert store.learn(5, "same", ["AFX", "Aphex Twin"], "") in store.facts()


def test_a_correction_is_told_where_it_matters():
    facts = [
        one_person("AFX", "Aphex Twin"),
        Fact(2, 1, "taught_by", ["Leader", "Singer"], ""),
        Fact(3, 1, "genres", ["Moondog", "minimalism", "jazz"], ""),
        Fact(4, 1, "note", [], "They hate fade-outs."),
    ]
    assert touching(facts, ["aphex twin"]) == [
        "AFX, Aphex Twin are the same person or band.",
        "They hate fade-outs.",
    ]
    assert said(facts[1]) == "Singer taught Leader."
    assert said(facts[2]) == "The genres of Moondog are minimalism, jazz."


def test_two_names_of_one_person_are_linked(home):  # noqa: F811
    shelf = shelf_of()
    before, after = track(shelf, "Second 1"), track(shelf, "Fourth 1")
    assert tie(shelf, before, after) == ("", "")
    shelf.learn([["Singer", "Stranger", "Not on the shelf"]])
    why = "Singer and Stranger are one and the same."
    assert tie(shelf, before, after) == ("tie", why)
    assert why in reasons(shelf, "Second 1")["Fourth 1"]
    assert "Singer is also known as" in " ".join(shelf.about(before))
    assert tie(shelf, before, track(shelf, "Second 2"))[0]


def test_what_musicbrainz_says_of_a_name_is_used(home):  # noqa: F811
    with LinerDatabase().connection() as conn:
        for name in ("Singer", "Stranger"):
            conn.execute(
                "INSERT INTO relationships "
                "(id, source_id, target_id, relationship_type, role, origin, created_at) "
                "VALUES (?, ?, 'artist:id-Leader', 'related_to', 'is person', "
                "'musicbrainz', 'now')",
                (name, f"artist:id-{name}"),
            )
        atlas = Atlas(conn)
    assert atlas.notes["artist:id-Singer"].same == {"artist:id-Leader"}
    shelf = shelf_of()
    found = tie(shelf, track(shelf, "Second 1"), track(shelf, "Fourth 1"))
    assert found == ("tie", "Singer and Stranger are both Leader.")


def test_two_tracks_of_one_artist_say_so(home):  # noqa: F811
    shelf = shelf_of()
    first, second = track(shelf, "Fourth 1"), track(shelf, "Fourth 2")
    assert tie(shelf, first, second) == ("artist", "Both are by Stranger.")


def test_a_name_is_enough_only_when_it_is_sure(home):  # noqa: F811
    shelf = shelf_of()
    assert shelf.called("leader") == "artist:id-Leader"
    assert shelf.called("Nobody") == ""

    def namesakes(**times: int) -> str:
        listens(**times)
        two = shelf_of()
        two._bearers["leader"] = {"artist:id-Leader", "artist:id-Singer"}
        return two.called("Leader")

    assert namesakes(Leader=0, Singer=0) == ""
    assert namesakes(Leader=50, Singer=50) == ""
    assert namesakes(Leader=95, Singer=5) == "artist:id-Leader"


def test_the_genres_they_give_replace_the_others(home):  # noqa: F811
    shelf = shelf_of()
    assert "Fourth 1" in reasons(shelf, "First 1")
    shelf.learn(genres=[["Stranger", "folk", "drone"]])
    names = {shelf.genre_names[g] for g in track(shelf, "Fourth 1").genres}
    assert names == {"Folk", "Drone"}
    assert "Fourth 1" not in reasons(shelf, "First 1")
    assert "Fourth 1" in reasons(shelf, "Third 1")


@pytest.mark.parametrize(
    ("why", "told"),
    [
        ("Both are by Aphex Twin.", "Deux titres signés Aphex Twin."),
        ("AFX and Aphex Twin are one and the same.", "ne font qu'un"),
        ("AFX and Polygon Window are both Richard D. James.", "Richard D. James"),
    ],
)
def test_one_person_in_french(why, told):
    assert told in french(why) and french(why) != why


# --- What is asked of the host


@pytest.mark.parametrize(
    "bad",
    [
        {"do": "know", "kind": "same", "names": ["AFX"]},
        {"do": "know", "kind": "same", "names": "AFX"},
        {"do": "know", "kind": "taught_by", "names": ["a", "b", "c"]},
        {"do": "know", "kind": "note", "names": ["a"]},
        {"do": "know", "kind": "married_to", "names": ["a", "b"]},
        {"do": "forget"},
        {"do": "forget", "fact": True},
        {"do": "retell", "track": 9},
        {"do": "set"},
        {"do": "set", "month": 100},
        {"do": "set", "every": 4, "month": 100},
    ],
)
def test_what_does_not_hold_is_refused(bad):
    with pytest.raises(TalkError):
        checked(bad, 3)


def test_the_host_may_look_before_they_answer():
    asked = json.dumps({"look": ["a", "b", *"cdefgh"]})
    assert understood(asked, 3).look == ["a", "b", "c", "d", "e", "f"]
    both = json.dumps({"answer": "Yes.", "actions": [], "look": ["a"]})
    assert understood(both, 3).look == [] and understood(both, 3).text == "Yes."


def test_a_correction_repairs_the_playlist(mine):  # noqa: F811
    before = program(live.default_folder())["tracks"]
    told = do(
        {"do": "know", "kind": "same", "names": ["The Band", "Leader"]},
        {"do": "retell", "track": 3, "why": "The Band is Leader.", "text": "Say it."},
    )["done"]
    assert told == [
        "Retenu : The Band et Leader ne font qu'un",
        "Le passage vers « Echo » va être redit",
    ]
    after = program(live.default_folder())["tracks"]
    assert after[2]["why"] == "The Band is Leader."
    assert after[2]["voice"] and after[2]["voice"] != before[2]["voice"]
    assert after[0]["voice"] == before[0]["voice"]
    # What was said is put aside, not thrown away.
    assert (live.default_folder() / live.KEPT / before[2]["voice"]).exists()
    assert do({"do": "forget", "fact": 1})["done"][0].startswith("Oublié")
    assert do({"do": "forget", "fact": 1})["done"] == ["Rien à oublier"]


def test_a_passage_of_their_files_is_told_again(mine_at_home):  # noqa: F811
    local = mine_at_home
    order = [i.path for i in local.items(local.folder / "Mine.m3u") if i.path]
    items = local.items(local.folder / "Mine.m3u")
    number = next(
        order.index(after.path) + 1
        for one, after in pairwise(items)
        if not one.path and after.path != order[0]
    )
    old = {i.file.name for i in items if not i.path}
    why = "It is the same night."
    done = act(local, {"do": "retell", "track": number, "why": why})
    assert done and "va être redit" in done[0]
    for one in act.slow:
        one()
    now = {i.file.name for i in local.items(local.folder / "Mine.m3u") if not i.path}
    assert len(now) == len(old) and len(now - old) == 1
    tracks = [t for t in shown(local)["items"] if not t["host"]]
    assert tracks[number - 1]["why"] == why


def test_the_host_changes_how_they_speak_but_not_what_they_cost(mine):  # noqa: F811
    assert len(do({"do": "set", "every": 6, "length": "short"})["done"]) == 2
    held = ConfigManager().config["host"]
    assert (held["every"], held["length"]) == (6, "short")
    assert do({"do": "set", "every": 600})["done"][0].startswith("Pas réglé")
    do({"do": "set", "month": 100}, code=1)
    assert "month" not in ConfigManager().config["host"]


def test_the_correction_reaches_who_writes(mine, monkeypatch):  # noqa: F811
    given, make = [], radio_commands.material

    def material(*args):
        given.extend(made := make(*args))
        return made

    monkeypatch.setattr(radio_commands, "material", material)
    do(
        {"do": "know", "kind": "note", "names": ["The Band"], "text": "From Gent."},
        {"do": "retell", "track": 3, "text": "Tell where they are from."},
    )
    (one,) = [m for m in given if "Tell where they" in json.dumps(m)]
    assert "The Band: From Gent." in json.dumps(one)


# --- What they know


def test_the_host_looks_then_answers(mine, monkeypatch):  # noqa: F811
    prompts = []

    def write(self, prompt, pictures=()):
        prompts.append(prompt)
        look = {"look": ["Ron Carter", "Leader"]}
        done = {"answer": "Voilà.", "actions": []}
        return json.dumps(look if len(prompts) == 1 else done)

    monkeypatch.setattr(radio_commands.Purse, "write", write)
    assert json.loads(run("talk", "Qui joue ?", "--json"))["answer"] == "Voilà."
    assert len(prompts) == 2
    assert '"asked": "Leader"' not in prompts[0] and '"asked": "Leader"' in prompts[1]
    assert '"albums_they_own": 4' in prompts[0]


def test_the_host_does_not_look_for_ever(mine, monkeypatch):  # noqa: F811
    asked = []

    def write(self, prompt, pictures=()):
        asked.append(prompt)
        return json.dumps({"look": [f"name {len(asked)}"]})

    monkeypatch.setattr(radio_commands.Purse, "write", write)
    run("talk", "Qui ?", code=1)
    assert len(asked) == radio_talk.ROUNDS
    assert "answer now" in asked[-1] and "answer now" not in asked[0]


def test_a_sheet_says_all_that_is_known_under_a_name(home):  # noqa: F811
    listens(Leader=7)
    with LinerDatabase().connection() as conn:
        atlas = Atlas(conn)
    heard = [Heard("Leader", "First 1", 6, 9, 2), Heard("Lost", "Away", 1, 9, 0)]
    facts = [one_person("Leader", "Boss")]
    knowing = Knowing(atlas, heard, facts, lambda n: "Born.", lambda n: "Great.")
    sheet = knowing.sheet("leader")
    (note,) = sheet["in_the_library"]
    assert note["albums"] == ["First"] and note["article"] == "Born."
    assert note["they_wrote"] == "Great." and note["listens"] == 7
    assert sheet["heard_by_them"]["most_heard"] == {"First 1": 6}
    assert sheet["they_corrected"] == ["Leader, Boss are the same person or band."]
    assert knowing.sheet("Away")["titles_heard"][0]["artist"] == "Lost"
    assert knowing.sheet("Zzz") == {"asked": "Zzz", "nothing_is_known_here": True}
    assert knowing.named_in("Pourquoi Leader, et pas les autres ?") == ["Leader"]
    whole = knowing.whole()
    assert whole["most_heard_artists"] == {"Leader": 6, "Lost": 1}
    assert whole["most_heard_in_the_last_3_months"] == {"Leader": 2}


def test_who_recommended_an_album_stays_out_of_the_sheets(
    home,  # noqa: F811
    vault,  # noqa: F811
    monkeypatch,
):
    body = "recommended_by:: [[Aunt Jo]]\n\nA true giant of the drums.\n"
    someone(vault, "Leader", "", body)
    monkeypatch.setattr(radio_commands, "_notebook", lambda config: book(vault))
    monkeypatch.setattr(radio_talk.stories, "ask", lambda *a: None)
    with RadioStore() as store:
        sheet = json.dumps(radio_talk._knowing(store, ConfigManager()).sheet("Leader"))
    assert "A true giant" in sheet and "Aunt Jo" not in sheet


def test_the_host_never_gets_who_recommended_an_album(home):  # noqa: F811
    with LinerDatabase().connection() as conn:
        (album,) = conn.execute(
            "SELECT entity_id FROM albums WHERE title = 'First'"
        ).fetchone()
        conn.execute(
            "INSERT INTO entities (id, entity_type, name) "
            "VALUES ('person:jo', 'person', 'Aunt Jo')"
        )
        conn.execute(
            "INSERT INTO relationships (id, source_id, target_id, relationship_type, "
            "origin, created_at) VALUES ('r', ?, 'person:jo', 'recommended_by', 'note', '')",
            (album,),
        )
        conn.commit()
        assert "Aunt Jo" in Atlas(conn).notes[album].says  # the owner sees it
    with RadioStore() as store:
        knowing = radio_talk._knowing(store, ConfigManager())
    known = [knowing.whole(), knowing.sheet("First"), knowing.sheet("Aunt")]
    assert knowing.sheet("First")["in_the_library"]
    assert "Jo" not in json.dumps(known) and "ecommand" not in json.dumps(known)
    assert knowing.named_in("Et Aunt Jo ?") == []


# --- What was asked of the host outlives a restart


def held(title: str) -> dict:
    tracks = program(live.default_folder())["tracks"]
    return next(t for t in tracks if t["title"] == title)


def state(link: str = LINK) -> tuple[str, str]:
    with RadioStore() as store:
        return store.presence()[link]


def test_the_host_goes_on_after_a_restart(mine, monkeypatch):  # noqa: F811
    assert state() == ("there", "")
    do({"do": "silence"})
    assert state()[0] == "silent" and not held("Heard 2")["voice"]
    # A change does not bring back whoever was sent away.
    do({"do": "move", "track": 1, "after": 2}, {"do": "like", "track": 1})
    do({"do": "undo"})
    assert not any(t["voice"] for t in program(live.default_folder())["tracks"])

    calls, record = [], radio_commands.record

    def killed(*args):
        calls.append(args)
        raise SystemExit  # as when the service is stopped

    monkeypatch.setattr(radio_commands, "record", killed)
    with RadioStore() as store:
        store.attend(1, LINK, "awaited")
        # Nothing said before may come back: it would hide that nothing is made.
        monkeypatch.setattr(live, "said_before", lambda folder: {})
    with pytest.raises(SystemExit):
        radio_talk.bring(LINK)
    assert calls and state() == ("awaited", "") and not held("Heard 2")["voice"]

    monkeypatch.setattr(radio_commands, "record", record)
    desk = radio_talk.Desk()
    desk.resume()
    desk.slow.shutdown(wait=True)
    assert state() == ("there", "") and held("Heard 2")["voice"]
    desk = radio_talk.Desk()
    desk.resume()  # nothing is left to do
    assert desk.slow._work_queue.empty()


def test_the_pieces_come_as_they_are_made(mine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(radio_commands, "AT_ONCE", 1)
    monkeypatch.setattr(live, "said_before", lambda folder: {})
    do({"do": "silence"}, {"do": "set", "every": 3})
    seen, add = [], live.add_voices

    def added(folder, playlist, made, at):
        add(folder, playlist, made, at)
        seen.append((len(made), state()[0]))

    monkeypatch.setattr(live, "add_voices", added)
    assert do({"do": "speak"})["done"] == ["Interventions en préparation"]
    assert seen == [(1, "awaited"), (1, "there")]


def test_what_stopped_the_host_is_told(mine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(live, "said_before", lambda folder: {})
    do({"do": "silence"})

    def refused(self):
        raise radio_commands.HostError("2.00 dollars this month")

    monkeypatch.setattr(radio_commands.Purse, "open", refused)
    do({"do": "speak"})
    assert state() == ("awaited", "2.00 dollars this month")
    assert radio_covers.shown()[LINK]["speaking"] == "cut"
    with RadioStore() as store:
        place = radio_talk.InSpotify(store).look(LINK)
        assert "2.00 dollars" in radio_talk._speaks(store, place)


def test_the_host_comes_and_goes_in_their_files(mine_at_home):  # noqa: F811
    local = mine_at_home

    def pieces() -> list[str]:
        items = local.items(local.folder / "Mine.m3u")
        return [i.file.name for i in items if not i.path]

    before, link = pieces(), shown(local)["id"]
    act(local, {"do": "silence"})
    assert pieces() == [] and act.slow == [] and state(link)[0] == "silent"
    act(local, {"do": "speak"})
    assert state(link)[0] == "awaited"
    for one in act.slow:
        one()
    # Brought back, not paid for again.
    assert pieces() == before and state(link) == ("there", "")


def test_no_playlist_is_written_while_its_disk_is_away(mine_at_home):  # noqa: F811
    local = mine_at_home
    path = local.folder / "Mine.m3u"
    before = path.read_text()
    for one in local.items(path):
        if one.path:
            one.file.unlink()
    with pytest.raises(TalkError, match="introuvables"):
        act(local, {"do": "speak"})
    assert path.read_text() == before
