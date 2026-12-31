"""The playlists of the owner's own files, changed in place and spoken of."""

import base64
import json
import time
from pathlib import Path

import pytest

from linernodes.cli import radio_commands, radio_maker, radio_talk
from linernodes.radio import live
from linernodes.radio.local import Local
from linernodes.radio.store import RadioStore
from linernodes.radio.talk import TalkError

from .test_radio import home, run, shelf_of  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_live import program, serving
from .test_radio_navidrome import SERVED, server  # noqa: F401
from .test_radio_picked import LINK
from .test_radio_spotify import listened, uri, web  # noqa: F401
from .test_radio_talk import do, mine  # noqa: F401

JPEG = b"\xff\xd8\xff a photo"


@pytest.fixture
def mine_at_home(studio, tmp_path, monkeypatch):  # noqa: F811
    """A playlist of the owner's files, with its host before each second track."""
    music = tmp_path / "music here"
    for track in shelf_of().tracks:
        (music / track.path).parent.mkdir(parents=True, exist_ok=True)
        (music / track.path).write_bytes(b"sound")
    local = Local(studio, SERVED, [music], tmp_path / "cache")
    monkeypatch.setattr(radio_commands, "_local", lambda config: local)
    run("navidrome", "--name", "Mine", "--host", "--every", 2, "--tracks", 5)
    return local


def shown(local: Local) -> dict:
    (radio,) = local.catalog()["radios"]
    return radio


def titles(local: Local) -> list[str]:
    return [t["title"] for t in shown(local)["items"] if not t["host"]]


def voices(local: Local) -> dict[tuple[str, str], str]:
    """The sound of the host between two tracks."""
    found, before, voice = {}, "", ""
    for item in local.items(local.folder / "Mine.m3u"):
        if not item.path:
            voice = item.file.name
            continue
        if voice:
            found[before, item.path] = voice
        before, voice = item.path, ""
    return found


def act(local: Local, *actions, uri: str = "") -> list[str]:
    """What the app asks, without the voices made afterwards."""
    with RadioStore() as store:
        _, _, done, slow = radio_talk.discuss(
            store, "x", shown(local)["id"], uri, list(actions)
        )
    act.slow = slow
    return done


def test_the_files_the_playlist_and_the_host_change_together(mine_at_home):
    local = mine_at_home
    before, said = titles(local), voices(local)
    assert len(said) > 1
    done = act(local, {"do": "move", "track": 1, "after": 5})
    assert done == ["Ordre changé"]
    assert titles(local) == [*before[1:], before[0]]
    # A piece names the track before: only those that still follow it are left.
    left = voices(local)
    assert left and all(said[k] == v for k, v in left.items()) and len(left) < len(said)
    for one in act.slow:
        one()
    now = voices(local)
    assert left.items() < now.items()
    assert titles(local) == [*before[1:], before[0]]
    assert act(local, {"do": "undo"}) == ["Playlist remise comme avant"]
    assert titles(local) == before
    # Said again as it was, not paid for again.
    assert said.items() <= voices(local).items()


def test_only_what_is_owned_is_added(mine_at_home):
    local = mine_at_home
    before = titles(local)
    other = next(t for t in shelf_of().tracks if t.title not in before)
    done = act(
        local,
        {"do": "add", "artist": other.artist, "title": other.title, "after": 0},
        {"do": "add", "artist": "Nobody", "title": "Lost"},
        {"do": "queue", "artist": other.artist, "title": other.title},
    )
    assert f"Ajouté : « {other.title} »" in done
    assert "Introuvable : Lost, Nobody" in done
    assert any(line.startswith("Pas mis à la suite") for line in done)
    assert titles(local) == [other.title, *before]


def test_a_button_is_about_the_track_the_phone_names(mine_at_home):
    local = mine_at_home
    tracks = [t for t in shown(local)["items"] if not t["host"]]
    act(local, {"do": "remove", "track": "this"}, uri=tracks[2]["id"])
    assert titles(local) == [t["title"] for t in tracks if t != tracks[2]]
    with pytest.raises(TalkError, match="plus dans"):
        act(local, {"do": "remove", "track": "this"}, uri=tracks[2]["id"])


def test_a_passage_refused_loses_its_reason_and_its_words(mine_at_home):
    local = mine_at_home
    order = [i.path for i in local.items(local.folder / "Mine.m3u") if i.path]
    said = voices(local)
    number = next(n for n in range(2, 6) if (order[n - 2], order[n - 1]) in said)
    act(local, {"do": "judge", "track": number, "verdict": "bad"})
    assert (order[number - 2], order[number - 1]) not in voices(local)
    tracks = [t for t in shown(local)["items"] if not t["host"]]
    assert tracks[number - 1]["why"] == ""


def test_a_disk_that_is_away_never_empties_a_playlist(mine_at_home):
    local = mine_at_home
    path = local.folder / "Mine.m3u"
    kept = path.read_text()
    items = [i for i in local.items(path) if i.path]
    items[0].file.unlink()
    with pytest.raises(TalkError, match="introuvables"):
        act(local, {"do": "remove", "track": 1})
    assert path.read_text() == kept


def test_the_words_go_to_the_ai_with_what_is_owned(mine_at_home, monkeypatch):
    local, asked = mine_at_home, []

    def write(self, prompt, pictures=()):
        asked.append((prompt, list(pictures)))
        return json.dumps({"answer": "Parce que.", "actions": []})

    monkeypatch.setattr(radio_commands.Purse, "write", write)
    desk, radio = radio_talk.Desk(), shown(local)
    track = next(t for t in radio["items"] if not t["host"])
    photo = {"picture": base64.b64encode(JPEG).decode()}
    folder = live.default_folder()
    folder.mkdir(parents=True, exist_ok=True)

    make = live.server
    monkeypatch.setattr(live, "server", lambda *a, **k: with_desk(make(*a, **k), desk))
    body = {"text": "Pourquoi ?", "playlist": radio["id"], "uri": track["id"]}
    mark = {live.MARK: "1"}
    with serving(folder, local=local) as ask:
        bad = body | {"files": [{"picture": "no"}]}
        assert ask("POST", "/talk", json.dumps(bad).encode(), **mark)[0] == 400
        big = body | {"files": [photo, {"name": "x" * 30_000, "text": "One"}]}
        assert ask("POST", "/talk", json.dumps(big).encode(), **mark)[0] == 200
        desk.quick.shutdown()
        said = json.loads(ask("GET", "/talks.json")[1])
    (talk,) = said["talks"]
    assert said["radios_at"] == radio["made_at"]
    assert (talk["playlist"], talk["about"]) == (radio["id"], track["title"])
    assert talk["asked"].endswith("+ Photo") and talk["answer"] == "Parce que."
    ((prompt, pictures),) = asked
    assert pictures == [JPEG]
    assert '"artists_they_own": [' in prompt and "track_they_speak_of" in prompt


def with_desk(running, desk):
    running.talk, running.talks = desk.talk, desk.talks
    return running


# --- By hand, from a list that the phone sends back


def finished(maker, **asked) -> dict:
    number = maker.start({"do": "change"} | asked)
    for _ in range(500):
        report = maker.report(number)
        if report["state"] != "working":
            return report
        time.sleep(0.01)
    raise AssertionError("still working")


def test_a_playlist_of_files_is_changed_by_hand(mine_at_home):
    local, maker = mine_at_home, radio_maker.Maker()
    link = shown(local)["id"]
    now = maker.opened(link)
    assert now["name"] == "Mine"
    tracks = now["tracks"]
    assert [t["title"] for t in tracks] == titles(local)
    was = [t["own"] for t in tracks]
    asked = {"playlist": link, "was": was}
    wanted = [tracks[2], tracks[0], *tracks[3:]]
    report = finished(maker, name="À moi", tracks=wanted, **asked)
    assert report["state"] == "done"
    lines = report["answer"].splitlines()
    assert lines[0] == f"Retiré : « {tracks[1]['title']} »"
    assert lines[1:] == ["Ordre changé", "Nom changé : « À moi »"]
    # The same file: the app and Navidrome know it as the same playlist.
    assert (shown(local)["id"], shown(local)["name"]) == (link, "À moi")
    assert titles(local) == [t["title"] for t in wanted]
    late = finished(maker, name="À moi", tracks=tracks, **asked)
    assert late["state"] == "failed" and "entre-temps" in late["answer"]
    maker._slow.shutdown(wait=True)
    assert titles(local) == [t["title"] for t in wanted]


def test_a_playlist_of_spotify_is_changed_by_hand(mine):  # noqa: F811
    maker = radio_maker.Maker()
    tracks = maker.opened(LINK)["tracks"]
    was = [t["uri"] for t in tracks]
    new = {"title": "Fifth", "artist": "The Band"}
    wanted = [tracks[1], tracks[0], new]
    report = finished(maker, playlist=LINK, name="Autre", tracks=wanted, was=was)
    assert "Ajouté : « Fifth »" in report["answer"]
    assert "Nom changé : « Autre »" in report["answer"]
    assert mine.lists[LINK] == [uri(n) for n in (71, 2, 74)]
    maker._slow.shutdown(wait=True)
    known = program(live.default_folder())
    assert known["playlists"][0]["name"] == "Autre"
    assert [t["title"] for t in known["tracks"]] == ["Poison", "Heard 2", "Fifth"]
    assert do({"do": "undo"})["done"] == ["Playlist remise comme avant"]
    assert mine.lists[LINK] == was


def test_nothing_changes_when_nothing_was_changed(mine):  # noqa: F811
    maker = radio_maker.Maker()
    tracks = maker.opened(LINK)["tracks"]
    mine.asked.clear()
    was = [t["uri"] for t in tracks]
    report = finished(maker, playlist=LINK, name="Mine", tracks=tracks, was=was)
    assert report["answer"] == "Rien à changer"
    assert not {"DELETE", "PUT", "POST"} & {method for method, _ in mine.asked}


def test_the_phone_opens_a_playlist_to_change_it(mine, monkeypatch):  # noqa: F811
    maker, make = radio_maker.Maker(), live.server

    def served(*a, **k):
        running = make(*a, **k)
        running.maker = maker
        return running

    monkeypatch.setattr(live, "server", served)
    with serving(live.default_folder()) as ask:
        status, said = ask("GET", f"/playlist.json?of={LINK}")
        assert status == 200 and len(json.loads(said)["tracks"]) == 4
        assert ask("GET", "/playlist.json?of=" + "0" * 16)[0] == 502
        assert ask("GET", "/playlist.json?of=nothing")[0] == 502


def test_voices_out_of_use_leave_the_folder_of_navidrome(mine_at_home):
    local = mine_at_home
    act(local, {"do": "order", "tracks": [5, 4, 3, 2, 1]})
    there = {p.name for p in (local.folder / "Mine voices").glob("*.mp3")}
    assert there == set(voices(local).values())
    assert list((live.default_folder() / live.KEPT).glob("*.mp3"))
    assert Path(local.folder / "Mine.m3u").exists()
