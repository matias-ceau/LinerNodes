import json
import subprocess

import pytest

from linernodes.radio import live
from linernodes.radio.local import Local
from linernodes.radio.playlist import MARK

from .test_radio_live import serving

LIST = f"""#EXTM3U
{MARK}
#PLAYLIST:My radio
#EXTINF:9,Radio: A, One
./radio voices/0123456789abcdef.mp3
#EXTINF:200,A - One - Live
# To start with, one of yours.
/library/beets/A/one #1.mp3
#EXTINF:3,B - Two
# Both are Jazz.
/library/beets/B/two.flac
#EXTINF:3,Gone - Three
/library/beets/B/gone.flac
#EXTINF:3,No - Four
/library/beets/../secret.mp3
"""


@pytest.fixture
def local(tmp_path):
    lists, music = tmp_path / "lists", tmp_path / "music"
    for folder in (lists / "radio voices", music / "A", music / "B"):
        folder.mkdir(parents=True)
    (lists / "radio.m3u").write_text(LIST)
    (lists / "other.m3u").write_text("#EXTM3U\n/library/beets/A/one #1.mp3\n")
    (lists / "radio voices" / "0123456789abcdef.mp3").write_bytes(b"voice")
    (music / "A" / "one #1.mp3").write_bytes(b"0123456789")
    (music / "B" / "two.flac").write_bytes(b"big")
    (tmp_path / "secret.mp3").write_bytes(b"no")
    return Local(lists, "/library/beets", [tmp_path / "x", music], tmp_path / "cache")


def items(local) -> list[dict]:
    (radio,) = local.catalog()["radios"]
    assert radio["name"] == "My radio"
    return radio["items"]


def test_the_app_is_told_what_the_playlist_holds(local):
    voice, one, two = items(local)
    assert voice["host"] and voice["title"] == "Radio: A, One"
    assert not one["host"]
    assert (one["artist"], one["title"]) == ("A", "One - Live")
    assert one["why"] == "To start with, one of yours."
    assert (two["title"], two["why"], two["seconds"]) == ("Two", "Both are Jazz.", 3)


def test_a_sound_is_given_whole_or_in_part(local, tmp_path):
    voice, one, _ = items(local)
    with serving(tmp_path, local=local) as ask:
        assert ask("GET", f"/sounds/{voice['id']}") == (200, b"voice")
        place = f"/sounds/{one['id']}"
        assert ask("GET", place) == (200, b"0123456789")
        assert ask("GET", place, Range="bytes=4-") == (206, b"456789")
        assert ask("GET", place, Range="bytes=2-3") == (206, b"23")
        assert ask("GET", place, Range="bytes=8-99") == (206, b"89")
        assert ask("GET", place, Range="bytes=10-")[0] == 416
        assert ask("GET", "/sounds/" + "0" * 16)[0] == 404
        assert ask("GET", f"/covers/{one['id']}")[0] == 404
        assert json.loads(ask("GET", "/radios.json")[1]) == local.catalog()
    with serving(tmp_path) as ask:
        assert json.loads(ask("GET", "/radios.json")[1]) == {"radios": []}
        assert ask("GET", place)[0] == 404


def test_the_phone_gets_the_file_of_the_owner(local, tmp_path, monkeypatch):
    def never(call, **_):
        raise AssertionError(call)

    monkeypatch.setattr(subprocess, "run", never)
    two = items(local)[2]
    with serving(tmp_path, local=local) as ask:
        assert ask("GET", f"/sounds/{two['id']}") == (200, b"big")
    assert local.sound(local.find(two["id"]))[1] == "audio/flac"


@pytest.mark.parametrize(
    ("ending", "codec", "kind"),
    [("m4a", "aac", None), ("m4a", "alac", "flac"), ("ape", "", "flac")],
)
def test_only_what_android_cannot_read_becomes_flac(
    local, tmp_path, monkeypatch, ending, codec, kind
):
    made = []

    def run(call, **_):
        if call[0] == "ffprobe":
            return subprocess.CompletedProcess(call, 0, stdout=f"{codec}\n")
        made.append(call)
        with open(call[-1].removeprefix("file:"), "wb") as out:
            out.write(b"flac")

    monkeypatch.setattr(subprocess, "run", run)
    name = f"two.{ending}"
    (tmp_path / "music" / "B" / name).write_bytes(b"own")
    lists = tmp_path / "lists" / "radio.m3u"
    lists.write_text(LIST.replace("two.flac", name))
    two = items(local)[2]
    with serving(tmp_path, local=local) as ask:
        for _ in range(2):
            got = ask("GET", f"/sounds/{two['id']}")
            assert got == (200, b"flac" if kind else b"own")
    assert len(made) == (1 if kind else 0)
    if kind:
        assert made[0][made[0].index("-c:a") + 1] == "flac"


def test_a_cover_is_made_small_once(local, tmp_path, monkeypatch):
    calls = []

    def ffmpeg(call, **_):
        calls.append(call)
        with open(call[-1].removeprefix("file:"), "wb") as out:
            out.write(b"light")

    monkeypatch.setattr(subprocess, "run", ffmpeg)
    local.cache.mkdir()
    old = local.cache / f"{'f' * 16}-1.opus"
    old.write_bytes(b"of a playlist before")
    two = items(local)[2]
    with serving(tmp_path, local=local) as ask:
        (tmp_path / "music" / "B" / "cover.png").write_bytes(b"picture")
        for _ in range(2):
            assert ask("GET", f"/covers/{two['id']}") == (200, b"light")
    assert len(calls) == 1
    assert not old.exists()


def test_a_file_that_cannot_be_read_is_an_error_and_not_the_end(
    local, tmp_path, monkeypatch
):
    def ffmpeg(call, **_):
        raise subprocess.CalledProcessError(1, call)

    monkeypatch.setattr(subprocess, "run", ffmpeg)
    (tmp_path / "music" / "B" / "two.ape").write_bytes(b"own")
    lists = tmp_path / "lists" / "radio.m3u"
    lists.write_text(LIST.replace("two.flac", "two.ape"))
    lines = []
    with serving(tmp_path, local=local, tell=lines.append) as ask:
        two = items(local)[2]["id"]
        assert ask("GET", f"/sounds/{two}")[0] == 500
        assert ask("GET", "/radios.json")[0] == 200
    assert two in lines[0]


def test_what_is_heard_and_said_comes_back(local, tmp_path):
    voice, one, _ = items(local)
    said, heard = [], []
    mark = {live.MARK: "1"}
    with serving(
        tmp_path,
        lambda *what: said.append(what),
        local=local,
        heard=lambda item, *how: heard.append((item.path, *how)),
    ) as ask:
        good = {"id": one["id"], "at": 5, "seconds": 7, "skipped": True}
        assert ask("POST", "/heard", json.dumps(good))[0] == 404
        assert ask("POST", "/heard", json.dumps(good), **mark)[0] == 200
        for bad in ({"id": voice["id"]}, {"seconds": -1}, {"at": "x"}, {"id": "z"}):
            assert ask("POST", "/heard", json.dumps(good | bad), **mark)[0] == 400
        like = {"id": one["id"], "says": "like"}
        assert ask("POST", "/say", json.dumps(like), **mark)[0] == 200
        assert ask("POST", "/say", json.dumps(like | {"says": "x"}), **mark)[0] == 400
    assert heard == [("A/one #1.mp3", 5, 7, True)]
    assert said == [("A/one #1.mp3", "like")]
