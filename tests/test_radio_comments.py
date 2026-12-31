"""What is said of a track goes with it; what ties two tracks holds only between them."""

import json

import pytest

from linernodes.cli import radio_commands, radio_talk
from linernodes.radio import live
from linernodes.radio.host import Piece, write
from linernodes.radio.store import Comment, RadioStore

from .test_radio import home, run  # noqa: F401
from .test_radio_files import act, mine_at_home, shown  # noqa: F401
from .test_radio_host import studio  # noqa: F401
from .test_radio_live import program, serving
from .test_radio_navidrome import server  # noqa: F401
from .test_radio_picked import LINK
from .test_radio_spotify import listened, uri, web  # noqa: F401
from .test_radio_talk import do, mine  # noqa: F401


def two_parts(prompt: str) -> str:
    """A writer that tells the link from the comment."""
    facts = json.loads(prompt[prompt.rindex("MATERIAL: ") + 10 :])
    return json.dumps(
        [
            {"place": f["place"], "link": f"Tie {n}.", "text": f"Of {f['place']}."}
            for n, f in enumerate(facts)
        ]
    )


@pytest.fixture
def told(mine, monkeypatch):  # noqa: F811
    """The playlist of `mine`, said again in two parts: before Heard 2 and Echo."""
    monkeypatch.setattr(radio_commands, "by_agy", lambda model: two_parts)
    run("present", LINK, "--every", 2)
    return mine


def served() -> list[dict]:
    """The tracks as the phone gets them."""
    tracks = program(live.default_folder())["tracks"]
    radio_talk.dress(tracks)
    return tracks


def track(title: str) -> dict:
    return next(t for t in served() if t["title"] == title)


def test_the_two_parts_are_read_and_kept_apart():
    given = [{"place": 1, "next": {"title": "x"}}]
    said = '[{"place": 1, "link": "Since 1959.", "text": "A tune."}]'
    # A date that nobody gave takes the link away, not the comment.
    assert write(lambda prompt: said, given, "French") == [Piece(1, "A tune.", "")]
    whole = '[{"place": 1, "text": "A tune."}]'
    assert write(lambda prompt: whole, given, "French") == [Piece(1, "A tune.")]


def test_a_comment_follows_its_track_and_a_link_does_not(told):
    echo = track("Echo")
    assert echo["comments"] == [echo["voice"]] and echo["link"] != echo["voice"]
    assert echo["text"] == "Tie 1. Of 2."
    do({"do": "remove", "track": 2})
    moved = track("Echo")
    assert (moved["voice"], moved["comments"]) == (echo["voice"], echo["comments"])
    assert "link" not in moved and moved["text"] == "Of 2."
    do({"do": "undo"})
    assert track("Echo") == echo


def test_the_opening_is_for_its_playlist_only(told):
    first = track("Heard 2")
    assert first["text"] == "Tie 0. Of 0."
    with RadioStore() as store:
        assert (LINK, first["id"]) in store.links()


def test_a_piece_told_again_replaces_the_comment(told):
    old = track("Echo")
    do({"do": "retell", "track": 3})
    new = track("Echo")
    assert new["comments"] == [new["voice"]] and new["voice"] != old["voice"]
    assert new["link"] != old["link"]


def test_a_link_refused_is_not_said(told):
    do({"do": "judge", "track": 3, "verdict": "bad"})
    assert "link" not in track("Echo")


def test_the_comments_of_other_playlists_are_shared(told, monkeypatch):
    echo = track("Echo")
    with RadioStore() as store:
        store.comment(1, echo["id"], Comment("e" * 16 + ".mp3", "Older.", "other"))
        assert track("Echo")["comments"] == [echo["voice"], "e" * 16 + ".mp3"]
        # Enough are there: another playlist pays for the link only.
        for one in store.comments()[echo["id"]]:
            (live.default_folder() / "voices" / one.voice).write_bytes(b"sound")
        before = store.conn.execute("SELECT COUNT(*) FROM said").fetchone()[0]
        tracks = [{"artist": "The Band", "title": t} for t in ("Echo", "Fifth")]
        do({"do": "create", "name": "New", "tracks": tracks})
        rows = store.conn.execute(
            "SELECT text FROM said WHERE id > ? AND text != ''", (before,)
        )
        assert [text for (text,) in rows] == ["Tie 0."]
    new = next(t for t in served() if t["playlist"].endswith("n" * 22))
    assert new["voice"] == echo["voice"] and new["text"] == "Tie 0. Of 2."


def test_a_piece_of_before_stays_with_its_order(mine):  # noqa: F811
    echo = track("Echo")  # its writer made one text of all
    assert echo["voice"] and "comments" not in echo and "link" not in echo


def test_the_files_keep_one_piece(mine_at_home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(radio_commands, "by_agy", lambda model: two_parts)
    act(mine_at_home, {"do": "retell", "track": 1})
    for one in act.slow:
        one()
    with RadioStore() as store:
        texts = [t for (t,) in store.conn.execute("SELECT text FROM said")]
        assert "Tie 0. Of 0." in texts and store.comments() == {}


def test_the_ai_reads_both_parts(told):
    said = json.loads(run("show", "--json"))["tracks"]
    assert said[2]["host_says"] == "Tie 1. Of 2."


def test_a_voice_put_aside_is_still_given(tmp_path):
    name = "a" * 16 + ".mp3"
    (tmp_path / live.KEPT).mkdir()
    (tmp_path / live.KEPT / name).write_bytes(b"kept")
    with serving(tmp_path) as ask:
        assert ask("GET", f"/voices/{name}")[1] == b"kept"
