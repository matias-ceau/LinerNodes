import json
import math
import sqlite3

import pytest

from linernodes.cli import radio_commands, radio_covers
from linernodes.radio import live
from linernodes.radio.chooser import Choice
from linernodes.radio.cover import (
    REACH,
    Cover,
    CoverError,
    drawn,
    prompt,
    stale,
    understood,
)
from linernodes.radio.host import HostError
from linernodes.radio.store import RadioStore

from .test_radio import home, run, shelf_of, track  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_live import serving
from .test_radio_local import local  # noqa: F401
from .test_radio_navidrome import server  # noqa: F401

HOME = "https://open.spotify.com/playlist/" + "p" * 22


def answer(idea="a volcano", **more) -> str:
    picture = {"idea": idea, "strokes": ["M10 80L50 20L90 80Z"], "holes": [[50, 19]]}
    said = {"summary": "Du feu.", "description": "Un long feu.", "picture": picture}
    return f"```json\n{json.dumps({**said, **more})}\n```"


def points(picture) -> list[tuple[float, float]]:
    found = []
    for stroke in picture.strokes:
        numbers = stroke
        for letter in "MLQCZ":
            numbers = numbers.replace(letter, " ")
        values = [float(n) for n in numbers.split()]
        found += list(zip(values[::2], values[1::2], strict=True))
    return found


@pytest.mark.parametrize("size", [0.1, 1, 9])
def test_every_picture_has_the_same_size_and_place(size):
    strokes = [f"M{0 * size} 0L{40 * size:g} {60 * size:g}", f"M0,{60 * size:g}L0 0"]
    found = points(drawn("x", strokes, []))
    assert max(math.dist(p, (50, 50)) for p in found) == pytest.approx(REACH, abs=0.2)
    for axis in zip(*found, strict=True):
        assert (min(axis) + max(axis)) / 2 == pytest.approx(50, abs=0.2)


def test_a_curve_is_measured_where_it_goes_not_by_its_handles():
    # Its lowest point is halfway to the handle, at 64.7: the middle is at 50.
    (curve,) = drawn("x", ["M0 0Q50 100 100 0"], []).strokes
    assert curve == "M20.5 35.2Q50 94.3 79.5 35.2"


def test_holes_are_brought_onto_the_line_and_kept_apart():
    picture = drawn("x", ["M0 0L100 0"], [[0, 30], [1, 0], [100, -9]])
    assert picture.holes == [(17, 50), (83, 50)]


@pytest.mark.parametrize(
    "strokes",
    [
        [],
        ["M1 1"],
        ["L1 1L2 2"],
        ["M1 1L2"],
        ["M1 1A5 5 0 0 1 9 9"],
        ["m1 1l5 5"],
        ['M1 1L9 9"/><script>'],
        ["M1 1L9999 1"],
        ["M5 5L5 5"],
        ["M0 0L9 9"] * 8,
        ["M0 0" + "L9 9" * 70],
    ],
)
def test_what_is_no_drawing_is_refused(strokes):
    with pytest.raises(CoverError):
        drawn("x", strokes, [])


def test_the_texts_are_kept_without_a_picture_that_cannot_be_drawn():
    assert understood(answer()).picture.idea == "a volcano"
    for bad in (None, {"strokes": ["M1"]}, {"strokes": 4}, "x"):
        assert understood(answer(picture=bad)) == Cover("Du feu.", "Un long feu.", None)
    for bad in ("no", "{}", answer(summary=""), answer(summary="x" * 500)):
        with pytest.raises(CoverError):
            understood(bad)


def test_a_cover_holds_until_a_third_changed():
    assert not stale(list("abcdefgh"), list("hgfedcba"))
    assert not stale(list("abcdefgh"), list("abcdefgx"))
    assert stale(list("abcdef"), list("abcdxy"))
    assert not stale([], [])


def test_the_writer_gets_the_tracks_and_the_ideas_already_taken():
    asked = prompt("Night", [{"title": "One {x}"}], "French", ["a volcano"])
    assert "One {x}" in asked and '["a volcano"]' in asked and "in French" in asked


@pytest.fixture
def writer(studio, monkeypatch):  # noqa: F811
    asked = []

    def write(prompt):
        asked.append(prompt)
        return answer(f"idea {len(asked)}")

    monkeypatch.setattr(radio_commands, "by_agy", lambda model: write)
    return asked


def saved(*titles: str) -> None:
    shelf = shelf_of()
    choices = [Choice(track(shelf, t), "genre", "Both.") for t in titles]
    live.save(live.default_folder(), choices, {}, {}, 5, HOME, "Night")


def test_each_playlist_gets_its_cover_once(writer):
    saved("First 1", "Second 1")
    assert "Night\n1 covers made, 1 playlists" in run("covers")
    assert "0 covers made" in run("covers")
    saved("Second 1", "First 1")
    assert "0 covers made" in run("covers")
    saved("Second 1", "Third 1")
    assert "1 covers made" in run("covers")
    assert "1 covers made" in run("covers", "--again", "Night")
    assert len(writer) == 3
    assert "Both." in writer[0] and '["idea 2"]' in writer[2]
    one = radio_covers.shown()[HOME]
    assert one["summary"] == "Du feu." and one["picture"]["idea"] == "idea 3"
    assert one["created_at"] == one["changed_at"] == 5


def test_the_own_files_get_one_too(writer, local):  # noqa: F811
    with RadioStore() as store:
        assert radio_covers.make(store, radio_covers.playlists(local)) == ["My radio"]
    (radio,) = local.catalog()["radios"]
    assert set(radio_covers.shown()) == {radio["id"]}
    assert "Radio: A, One" not in writer[0]  # the host is no track


def test_no_writer_is_told(writer, monkeypatch):
    saved("First 1")

    def refuse(self, prompt):
        raise HostError("no money")

    monkeypatch.setattr(radio_commands.Purse, "write", refuse)
    assert "no money" in run("covers", code=1)
    assert "summary" not in radio_covers.shown()[HOME]


def test_a_playlist_is_as_old_as_the_first_word_said_in_it(isolated_home):
    with RadioStore() as store:
        store.spoke(3, "Night", "a", "text", 0.01)
        store.see(9, HOME, "Night", ["a"])
        store.see(12, HOME, "Night", ["a"])
        assert store.dates() == {HOME: (3, 9)}
        store.see(15, HOME, "Night", ["b"])
        assert store.dates() == {HOME: (3, 15)}
        store.cover(9, HOME, ["a"], Cover("s", "d", None))
        with pytest.raises(sqlite3.IntegrityError):
            store.conn.execute("DELETE FROM covers")


def test_the_app_and_the_page_get_the_covers(writer):
    saved("First 1")
    run("covers")
    folder = live.default_folder()
    with serving(folder) as ask:
        assert b"summary" not in ask("GET", "/program.json")[1]
    before = live.server
    try:
        live.server = lambda *a, **k: _covered(before(*a, **k))
        with serving(folder) as ask:
            (one,) = json.loads(ask("GET", "/program.json")[1])["playlists"]
            assert (one["name"], one["address"]) == ("Night", HOME)
            assert one["summary"] == "Du feu." and one["picture"]["strokes"]
            assert b'class="own"' in ask("GET", "/")[1]
    finally:
        live.server = before


def _covered(server):  # noqa: F811
    server.covers = radio_covers.shown
    return server
