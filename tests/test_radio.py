import random
import signal
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from click.testing import CliRunner
from mpd import CommandError
from mpd import ConnectionError as MPDConnectionError

from linernodes.backend.database.database import LinerDatabase
from linernodes.backend.database.models import DatabaseManager
from linernodes.cli import radio_commands
from linernodes.cli.commands import cli
from linernodes.config.config_manager import ConfigManager
from linernodes.history import HistoryStore
from linernodes.knowledge_graph.graph_db import GraphData, KnowledgeGraphDB
from linernodes.knowledge_graph.musicbrainz_credits import release_graph
from linernodes.radio.chooser import Chooser, NothingToPlay
from linernodes.radio.player import Radio, RadioError
from linernodes.radio.playlist import MARK, write_playlist
from linernodes.radio.shelf import Shelf
from linernodes.radio.store import RadioStore
from linernodes.sources.beets_source import _ALBUM_COLUMNS, _ITEM_COLUMNS
from linernodes.sources.source_manager import SourceManager

from .fake_listens import plays, remember
from .test_beets_source import SEP, add
from .test_credits import credit, person
from .test_note_credits import answer, mbid, tune

RON = person("Ron Carter")
MUSIC = Path("/srv/music")
NOW = 1_700_000_000
DAY = 86_400

# number, artist, album, year, genres, what MusicBrainz says of each track
RECORDS = (
    (1, "Leader", "First", 1965, "Jazz", [
        [credit("instrument", RON, "double bass"), tune(1, "Shared", RON)],
        [credit("instrument", person("Leader"), "drums (drum set)")],
    ]),
    (2, "Singer", "Second", 1966, "Soul", [
        [credit("instrument", RON, "electric bass guitar")],
        [tune(1, "Shared", RON)],
    ]),
    (3, "Writer", "Third", 1990, "Folk", [
        [tune(2, "Another", RON)],
        [],
    ]),
    (4, "Stranger", "Fourth", 1964, "Jazz", [[], []]),
)  # fmt: skip


@pytest.fixture
def home(isolated_home, tmp_path):
    """Four albums of two tracks, imported from beets, with their credits."""
    path = tmp_path / "library.db"
    conn = sqlite3.connect(path)
    for table, columns in (("items", _ITEM_COLUMNS), ("albums", _ALBUM_COLUMNS)):
        conn.execute(f"CREATE TABLE {table} ({', '.join(columns)})")
    graph = GraphData()
    for number, artist, album, year, genre, found in RECORDS:
        add(
            conn,
            "albums",
            id=number,
            album=album,
            albumartist=artist,
            mb_albumartistids=f"id-{artist}",
            mb_albumid=mbid(number),
            genres=genre,
            original_year=year,
        )
        for track, _ in enumerate(found, 1):
            add(
                conn,
                "items",
                id=number * 10 + track,
                album_id=number,
                path=f"{album}/{track} é#.flac".encode(),
                title=f"{album} {track}",
                artist=artist,
                artists=artist,
                mb_artistids=f"id-{artist}",
                mb_trackid=f"rec{number}{track}",
                mb_releasetrackid=f"rt{number}{track}",
                track=track,
                disc=1,
                length=200.0,
                original_year=year,
                genres=SEP.join([genre]),
            )
        release_graph(mbid(number), answer(number, album, *found, artist=artist), graph)
    conn.commit()
    conn.close()
    config = ConfigManager()
    config.config["sources"] = {
        "beets": {"main": {"library": str(path), "directory": str(MUSIC)}}
    }
    config.save_config()
    manager = DatabaseManager()
    SourceManager(config, manager).sync_source("beets")
    db = KnowledgeGraphDB(manager.db.db_path)
    db.replace_origin("musicbrainz", graph)
    db.close()
    return tmp_path


def heard(title: str, times: int, at: int) -> None:
    """Say that a track was heard, as the matching of the listens does."""
    listens = plays(times, at, title=title)
    remember(*listens)
    with LinerDatabase().connection() as conn:
        conn.execute(
            "INSERT INTO listen_tracks SELECT ?, id FROM tracks WHERE title = ?",
            (listens[0].recording_msid, title),
        )


def shelf_of(longest: int = 900) -> Shelf:
    with HistoryStore() as history:
        return Shelf(LinerDatabase(), history, MUSIC, longest)


def track(shelf: Shelf, title: str):
    return next(t for t in shelf.tracks if t.title == title)


def reasons(shelf: Shelf, title: str) -> dict[str, set[str]]:
    """What a track leads to, with why."""
    before, found = track(shelf, title), {}
    for link in shelf.links(before):
        for after in link.tracks:
            if after is not before:
                found.setdefault(after.title, set()).add(shelf.why(link, before, after))
    return found


# --- The shelf


def test_a_track_is_named_as_the_player_names_it(home):
    assert sorted(shelf_of().by_path)[:2] == ["First/1 é#.flac", "First/2 é#.flac"]


def test_what_is_not_in_the_music_folder_is_left_out(home):
    with HistoryStore() as history:
        assert not Shelf(LinerDatabase(), history, Path("/srv/mus")).tracks


def test_a_missing_file_is_left_out(home):
    with LinerDatabase().connection() as conn:
        conn.execute("UPDATE sources SET availability = 'missing' WHERE id = 1")
    assert len(shelf_of().tracks) == 7


def test_a_track_too_long_is_not_played_but_still_known(home):
    shelf = shelf_of(longest=199)
    assert (len(shelf.tracks), len(shelf.by_path)) == (0, 8)


def test_the_reasons_are_said_in_words(home):
    found = reasons(shelf_of(), "First 1")
    assert (
        "Ron Carter, who plays double bass on the one before, plays electric bass guitar here."
        in found["Second 1"]
    )
    assert found["Second 2"] == {'The same tune, "Shared".'}
    assert found["Third 1"] == {"Ron Carter wrote both."}
    assert found["Fourth 1"] == {"Both are Jazz."}
    assert "Third 2" not in found


def test_the_listens_make_a_track_known(home):
    heard("First 1", 3, 1_710_000_000)
    shelf = shelf_of()
    assert track(shelf, "First 1").known and not track(shelf, "First 2").known
    assert shelf.about(track(shelf, "First 1")) == [
        "Heard 3 times, last in March 2024.",
        "With Ron Carter (double bass).",
    ]
    assert shelf.about(track(shelf, "First 2")) == ["On your shelf, never heard."]


def test_a_name_is_an_artist_then_an_album_then_a_title(home):
    shelf = shelf_of()
    for name, count in (("LEADER", 2), ("second", 2), ("Third 1", 1), ("nobody", 0)):
        assert len(shelf.find(name)) == count, name
    assert len(shelf.genre("jazz")) == 4


# --- The choices


def chooser(shelf: Shelf, store: RadioStore | None = None, seed: int = 1, **options):
    return Chooser(shelf, store, rng=random.Random(seed), clock=lambda: NOW, **options)


@pytest.mark.parametrize("seed", range(20))
def test_nothing_is_played_twice_and_everything_has_a_reason(home, seed):
    shelf = shelf_of()
    choose = chooser(shelf, seed=seed)
    choices = [choose.first()]
    with pytest.raises(NothingToPlay):
        while True:
            choices.append(choose.after(choices[-1].track))
    assert len({c.track.recording for c in choices}) == len(choices) == 8
    assert all(c.why for c in choices)


def test_the_same_seed_gives_the_same_choices(home):
    def titles(seed: int) -> list[str]:
        choose = chooser(shelf_of(), seed=seed)
        choices = [choose.first()]
        for _ in range(5):
            choices.append(choose.after(choices[-1].track))
        return [c.track.title for c in choices]

    assert titles(3) == titles(3)
    assert len({tuple(titles(seed)) for seed in range(8)}) > 1


@pytest.mark.parametrize("seed", range(20))
def test_explore_says_how_much_is_new(home, seed):
    heard("Second 1", 5, NOW - 400 * DAY)
    shelf = shelf_of()
    start = [track(shelf, "First 1")]
    known = chooser(shelf, explore=0, seed=seed)
    assert known.after(known.first(start).track).track.title == "Second 1"
    new = [chooser(shelf, explore=1, seed=n) for n in range(20)]
    found = {c.after(c.first(start).track).track.known for c in new}
    assert False in found


@pytest.mark.parametrize("seed", range(20))
def test_a_ban_and_what_was_just_played_are_left_out(home, seed):
    shelf = shelf_of()
    with RadioStore() as store:
        for name in ("Second 1", "Second 2", "Third 1"):
            store.say(NOW, track(shelf, name).recording, "", name, "ban")
        store.played(
            NOW - DAY,
            track(shelf, "Fourth 1").recording,
            "",
            "",
            "genre",
            "",
            200,
            False,
        )
        choose = chooser(shelf, store, seed=seed)
        after = choose.after(choose.first([track(shelf, "First 1")]).track)
        assert after.track.title == "Fourth 2"


def test_a_like_and_a_skip_weigh(home):
    shelf = shelf_of()
    one = track(shelf, "First 1")
    with RadioStore() as store:
        choose = chooser(shelf, store)

        def weight() -> float:
            choose._read_store()
            return choose._weight(one)

        assert weight() == 1
        store.say(NOW, one.recording, "", "", "like")
        assert weight() == 3
        store.played(NOW, one.recording, "", "", "genre", "", 5, True)
        assert weight() == 1.5
        store.say(NOW, one.recording, "", "", "none")
        assert weight() == 0.5


def test_nothing_is_ever_deleted_from_the_store(home):
    with RadioStore() as store:
        store.say(NOW, "rec", "", "", "like")
        store.played(NOW, "rec", "", "", "genre", "", 5, True)
        for table in ("plays", "opinions"):
            with pytest.raises(sqlite3.IntegrityError, match="never deleted"):
                store.conn.execute(f"DELETE FROM {table}")


# --- The player


class FakeMPD:
    """A queue, a current song and a clock: what the radio sees of MPD."""

    def __init__(self, *queue: str, missing: tuple[str, ...] = ()) -> None:
        self.queue = [(str(n), path) for n, path in enumerate(queue)]
        self.missing, self.modes = missing, {}
        self.current: str | None = None
        self.stopped = False
        self.elapsed, self.last, self.closed = 0.0, len(queue), False

    def status(self) -> dict[str, str]:
        if self.current is None:
            return {"state": "stop", **self.modes}
        if self.stopped:
            return {"state": "stop", "songid": self.current}
        elapsed = str(self.elapsed)
        return {"state": "play", "songid": self.current, "elapsed": elapsed}

    def addid(self, path: str, place: str = "") -> str:
        if path in self.missing:
            raise CommandError("[50@0] {addid} No such directory")
        song, self.last = str(self.last), self.last + 1
        at = self._at() + 1 if place == "+0" else len(self.queue)
        self.queue.insert(at, (song, path))
        return song

    def deleteid(self, song: str) -> None:
        if song not in [s for s, _ in self.queue]:
            raise CommandError("[50@0] {deleteid} No such song")
        assert song != self.current
        self.queue = [(s, p) for s, p in self.queue if s != song]

    def playlistid(self) -> list[dict[str, str]]:
        return [{"id": song, "file": path} for song, path in self.queue]

    def playid(self, song: str) -> None:
        self.current, self.elapsed = song, 0.0

    def currentsong(self) -> dict[str, str]:
        return {"file": self.queue[self._at()][1]} if self.current else {}

    def _at(self) -> int:
        return [s for s, _ in self.queue].index(self.current)

    def next(self) -> None:
        at = self._at() + 1
        self.current = self.queue[at][0] if at < len(self.queue) else None
        self.elapsed = 0.0

    def close(self) -> None:
        self.closed = True

    @property
    def paths(self) -> list[str]:
        return [path for _, path in self.queue]


class Evening:
    """The radio on a fake player, and what the owner does at each look it takes."""

    def __init__(self, shelf: Shelf, mpd: FakeMPD, store: RadioStore, **options):
        self.mpd, self.store, self.said = mpd, store, []
        self.acts: list[Callable[[], None]] = []
        self.radio = Radio(
            mpd,
            chooser(shelf, store, **options),
            store,
            self.said.append,
            clock=lambda: NOW,
            sleep=lambda _: self.acts.pop(0)(),
        )

    def listen(self, seconds: float) -> None:
        self.mpd.elapsed = seconds

    def plays(self) -> list[tuple[str, int, int]]:
        rows = self.store.conn.execute("SELECT title, seconds, skipped FROM plays")
        return rows.fetchall()


@pytest.fixture
def evening(home):
    with RadioStore() as store:
        yield lambda mpd, shelf=None, **options: Evening(
            shelf or shelf_of(), mpd, store, **options
        )


def interrupt() -> None:
    raise KeyboardInterrupt


def test_a_track_played_and_a_track_skipped(evening):
    mpd = FakeMPD("mine.flac")
    e = evening(mpd)
    e.acts = [lambda: e.listen(199), mpd.next, lambda: e.listen(20), mpd.next]
    e.acts += [lambda: e.listen(30), interrupt]
    with pytest.raises(KeyboardInterrupt):
        e.radio.run()
    titles = [c.track.title for c in e.said]
    assert e.plays() == [(titles[0], 199, 0), (titles[1], 20, 1), (titles[2], 30, 0)]
    # Left: the owner's track, the one before, which one can go back to, and the current.
    assert mpd.paths == ["mine.flac", *(c.track.path for c in e.said[1:])]
    assert mpd.current == mpd.queue[-1][0]


def test_the_next_track_is_queued_ahead(evening):
    mpd = FakeMPD()
    e = evening(mpd)
    seen = []
    e.acts = [lambda: seen.append(len(mpd.queue)), interrupt]
    with pytest.raises(KeyboardInterrupt):
        e.radio.run()
    assert (seen, len(mpd.queue)) == ([2], 1)


def test_the_owner_plays_something_else(evening):
    mpd = FakeMPD("mine.flac", "yours.flac")
    e = evening(mpd)
    e.acts = [lambda: e.listen(10), lambda: mpd.playid("0")]
    assert e.radio.run() == "something else is playing"
    assert mpd.paths[:2] == ["mine.flac", "yours.flac"]
    assert (len(mpd.queue), mpd.current) == (3, "0")
    assert e.plays() == [(e.said[0].track.title, 10, 0)]


def test_the_owner_stops_or_empties_the_queue(evening):
    mpd = FakeMPD()
    e = evening(mpd)

    def clear() -> None:
        mpd.queue, mpd.current = [], None

    e.acts = [clear]
    assert e.radio.run() == "the player was stopped"


def test_the_owner_presses_stop(evening):
    mpd = FakeMPD()
    e = evening(mpd)
    e.acts = [lambda: setattr(mpd, "stopped", True)]
    assert e.radio.run() == "the player was stopped"


def test_two_skips_between_two_looks(evening):
    mpd = FakeMPD("mine.flac")
    e = evening(mpd)
    e.acts = [lambda: (mpd.next(), mpd.next()), lambda: e.listen(9), interrupt]
    with pytest.raises(KeyboardInterrupt):
        e.radio.run()
    assert [skipped for _, _, skipped in e.plays()] == [1, 1, 0]
    assert (len(e.said), mpd.elapsed) == (2, 9)
    assert mpd.paths[0] == "mine.flac"


def test_going_back_does_not_queue_twice(evening):
    mpd = FakeMPD()
    e = evening(mpd)
    e.acts = [mpd.next, lambda: mpd.playid("0"), lambda: None, interrupt]
    with pytest.raises(KeyboardInterrupt):
        e.radio.run()
    assert e.said[0].track is e.said[2].track
    assert len(e.said) == 3


def test_the_last_track_plays_to_its_end(evening):
    mpd = FakeMPD()
    shelf = shelf_of()
    e = evening(mpd, shelf=shelf, among=[track(shelf, "First 1")])
    e.acts = [lambda: e.listen(199), mpd.next]
    assert e.radio.run() == "nothing is left to play"
    assert e.plays() == [("First 1", 199, 0)]


def test_a_file_the_player_lacks_is_passed_over(evening):
    lacks = tuple(
        f"{a}/{n} é#.flac" for a in ("First", "Second", "Third") for n in "12"
    )
    mpd = FakeMPD(missing=lacks)
    e = evening(mpd)
    e.acts = [interrupt]
    with pytest.raises(KeyboardInterrupt):
        e.radio.run()
    assert mpd.paths[0].startswith("Fourth/")


@pytest.mark.parametrize("mode", ["random", "single"])
def test_the_settings_of_the_owner_are_not_changed(evening, mode):
    mpd = FakeMPD()
    mpd.modes = {mode: "1"}
    with pytest.raises(RadioError, match=f"mpc {mode} off"):
        evening(mpd).radio.run()
    assert not mpd.queue


def test_the_player_goes_away(evening):
    mpd = FakeMPD()
    e = evening(mpd)

    def gone(*_: object) -> None:
        raise MPDConnectionError("Connection lost")

    def die() -> None:
        mpd.status = mpd.deleteid = gone

    e.acts = [lambda: e.listen(50), lambda: None, die]
    with pytest.raises(RadioError, match="stopped answering"):
        e.radio.run()
    assert [seconds for _, seconds, _ in e.plays()] == [50]


# --- The playlist


def test_a_playlist_in_the_music_folder_is_relative(home, tmp_path):
    shelf = shelf_of()
    choices = [chooser(shelf).first([track(shelf, "First 1")])]
    music = tmp_path / "music"
    (music / "lists").mkdir(parents=True)
    for path, named in (
        (music / "lists/radio.m3u", "../First/1 é#.flac"),
        (tmp_path / "radio.m3u", f"{music}/First/1 é#.flac"),
    ):
        write_playlist(path, choices, music)
        write_playlist(path, choices, music)  # its own file is written again
        assert path.read_text().splitlines() == [
            "#EXTM3U",
            MARK,
            "#EXTINF:200,Leader - First 1",
            "# To start with, as you asked.",
            named,
        ]


@pytest.mark.parametrize("text", ["", "#EXTM3U\nmine.flac\n"])
def test_a_playlist_of_the_owner_is_left_alone(home, tmp_path, text):
    mine = tmp_path / "mine.m3u"
    mine.write_text(text)
    with pytest.raises(FileExistsError):
        write_playlist(mine, [], tmp_path)
    assert mine.read_text() == text


# --- The commands


def run(*args: object, code: int = 0) -> str:
    result = CliRunner().invoke(cli, ["radio", *map(str, args)], env={"COLUMNS": "200"})
    assert result.exit_code == code, result.output
    return result.output


def test_plan_plays_nothing_and_keeps_nothing(home):
    said = run("plan", "--from", "leader", "--tracks", 3, "--seed", 1)
    assert said.startswith("First ")
    assert "To start with, as you asked." in said
    assert said.count("On your shelf, never heard.") == 3
    with RadioStore() as store:
        assert not store.last_played()


def test_plan_stops_when_nothing_is_left(home):
    assert run("plan", "--genre", "folk").count("never heard") == 2


def test_playlist_command(home, tmp_path):
    said = run("playlist", tmp_path / "radio.m3u", "--tracks", 4)
    assert said.startswith("4 tracks, 0 h 13")
    assert str(MUSIC) in (tmp_path / "radio.m3u").read_text()


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (("plan", "--from", "nobody"), "Nothing named 'nobody'"),
        (("plan", "--genre", "polka"), "No track of the genre 'polka'"),
        (("plan", "--genre", "folk", "--from", "leader"), "nothing by that name"),
    ],
)
def test_what_does_not_exist_is_said(home, args, said):
    assert said in run(*args, code=1)


def test_an_empty_library_is_said(isolated_home):
    assert "linernodes sync" in run("plan", code=1)


def test_no_player_is_said(home, monkeypatch):
    monkeypatch.setenv("LINERNODES_MPD_PORT", "1")
    assert "no MPD answers" in run("now", code=1)


def test_like_ban_forget(home, monkeypatch):
    mpd = FakeMPD("First/1 é#.flac", "mine.flac")
    monkeypatch.setattr(radio_commands, "_player", lambda: mpd)
    assert "Nothing is playing" in run("like", code=1)
    mpd.playid("0")
    assert run("now").startswith("First 1 – Leader (First, 1965)")

    def opinion() -> str:
        with RadioStore() as store:
            return store.opinions()["rec11"]

    assert "Liked: First 1 – Leader" in run("like")
    assert opinion() == "like"
    run("forget")
    assert opinion() == "none"
    run("ban")
    assert (opinion(), mpd.current) == ("ban", "1")
    assert "does not know mine.flac" in run("like", code=1)


@pytest.fixture
def signals():
    """The radio changes what these signals do: put it back."""
    kept = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    yield
    for number, handler in kept.items():
        signal.signal(number, handler)


@pytest.mark.parametrize("ending", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_play_until_ctrl_c_or_a_closed_terminal(home, monkeypatch, signals, ending):
    def end(_: float) -> None:
        signal.raise_signal(signal.Signals[ending])

    mpd = FakeMPD()
    monkeypatch.setattr(radio_commands, "_player", lambda: mpd)
    monkeypatch.setattr(Radio.__init__, "__kwdefaults__", {
        "clock": time.time, "sleep": end,
    })  # fmt: skip
    said = run("play", "--from", "First 1")
    assert "First 1 – Leader" in said
    assert "The radio is over: what plays goes on to its end." in said
    assert (mpd.paths, mpd.closed) == (["First/1 é#.flac"], True)
