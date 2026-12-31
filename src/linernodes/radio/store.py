"""What the radio played and what the owner thinks of it. This file can never be rebuilt."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Literal, NamedTuple, Self

from ..backend.database.database import default_db_path
from ..text import normalize_name, normalize_title
from .cover import Cover, Picture

Opinion = Literal["like", "ban", "none"]


class Advice(NamedTuple):
    kind: str  # "artist", "album" or "genre", else "host": how to speak
    name: str  # for the host, what they were told
    says: str  # "more", "less", "never", "so" for the host, "none" once taken back
    until: int | None = None
    at: int = 0


class Verdict(NamedTuple):
    """What the owner thinks of a passage, or of a whole playlist without recordings."""

    playlist: str
    before: str
    recording: str
    kind: str  # of the link
    why: str
    verdict: str  # "good" or "bad", "none" once taken back
    note: str = ""


class Talk(NamedTuple):
    number: int
    at: int
    playlist: str
    about: str  # the track it was said about
    asked: str
    state: str  # "waiting", "working", "done" or "failed"
    answer: str
    done: list[str]  # what was done, a line each


class Told(NamedTuple):
    """A story the host told, and what it is about."""

    at: int
    recording: str
    artist: str
    artist_id: str  # MusicBrainz IDs, or nothing
    album: str
    album_id: str  # of the release group
    year: int | None
    title: str
    text: str  # as it was said
    sources: list[str]  # addresses of articles
    story: str | None = None  # what lasts of it, None until somebody looked


class Comment(NamedTuple):
    """What the host says of a track, whatever was played before."""

    voice: str  # its file
    text: str
    playlist: str  # the one it was made for


# "awaited" until all they say is made, "there" then, "silent" when sent away.
Presence = Literal["awaited", "there", "silent"]


class Remark(NamedTuple):
    """What the owner wrote of a track, in their own words."""

    number: int
    at: int
    recording: str
    artist: str
    artist_id: str  # MusicBrainz IDs, or nothing
    album: str
    album_id: str  # of the release group
    year: int | None
    title: str
    text: str

    @property
    def song(self) -> tuple[str, str]:
        return normalize_name(self.artist), normalize_title(self.title)


class Aired(NamedTuple):
    """A track of a radio that never stops, heard or not."""

    number: int
    starts_at: int
    seconds: int
    recording: str
    path: str
    artist: str
    title: str
    album: str
    kind: str
    why: str
    station: str = "live"
    lead: int = 0  # seconds during which the host speaks first
    voices: str = ""  # the files of what they say, and the seconds of each, as JSON

    @property
    def ends_at(self) -> int:
        return self.starts_at + self.lead + self.seconds


class Fact(NamedTuple):
    """What the owner corrected or taught: it comes before every other source."""

    number: int
    at: int
    kind: str  # "same", one of the ties, or "note"
    names: list[str]
    text: str


# Numbered steps that only add.
MIGRATIONS = (
    """
    CREATE TABLE plays (
        id INTEGER PRIMARY KEY,
        played_at INTEGER NOT NULL,
        recording TEXT NOT NULL,
        artist TEXT NOT NULL,
        title TEXT NOT NULL,
        kind TEXT NOT NULL,
        why TEXT NOT NULL,
        seconds INTEGER NOT NULL,
        skipped INTEGER NOT NULL
    );
    CREATE INDEX idx_plays_recording ON plays(recording);
    CREATE TABLE opinions (
        id INTEGER PRIMARY KEY,
        given_at INTEGER NOT NULL,
        recording TEXT NOT NULL,
        artist TEXT NOT NULL,
        title TEXT NOT NULL,
        opinion TEXT NOT NULL
    );
    CREATE TRIGGER plays_are_kept BEFORE DELETE ON plays
    BEGIN SELECT RAISE(ABORT, 'plays are never deleted'); END;
    CREATE TRIGGER opinions_are_kept BEFORE DELETE ON opinions
    BEGIN SELECT RAISE(ABORT, 'opinions are never deleted'); END;
    """,
    """
    CREATE TABLE offered (
        id INTEGER PRIMARY KEY,
        offered_at INTEGER NOT NULL,
        recording TEXT NOT NULL,
        artist TEXT NOT NULL,
        title TEXT NOT NULL,
        kind TEXT NOT NULL,
        why TEXT NOT NULL
    );
    CREATE INDEX idx_offered_recording ON offered(recording);
    CREATE TRIGGER offered_is_kept BEFORE DELETE ON offered
    BEGIN SELECT RAISE(ABORT, 'what was offered is never deleted'); END;
    """,
    """
    CREATE TABLE advice (
        id INTEGER PRIMARY KEY,
        given_at INTEGER NOT NULL,
        until INTEGER,
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        says TEXT NOT NULL
    );
    CREATE TRIGGER advice_is_kept BEFORE DELETE ON advice
    BEGIN SELECT RAISE(ABORT, 'advice is never deleted'); END;
    CREATE TABLE said (
        id INTEGER PRIMARY KEY,
        said_at INTEGER NOT NULL,
        playlist TEXT NOT NULL,
        recording TEXT NOT NULL,
        text TEXT NOT NULL,
        cost REAL NOT NULL
    );
    CREATE TRIGGER said_is_kept BEFORE DELETE ON said
    BEGIN SELECT RAISE(ABORT, 'what the host said is never deleted'); END;
    """,
    """
    CREATE TABLE talks (
        id INTEGER PRIMARY KEY,
        asked_at INTEGER NOT NULL,
        playlist TEXT NOT NULL,
        about TEXT NOT NULL,
        asked TEXT NOT NULL,
        state TEXT NOT NULL,
        answer TEXT NOT NULL,
        done TEXT NOT NULL
    );
    CREATE TRIGGER talks_are_kept BEFORE DELETE ON talks
    BEGIN SELECT RAISE(ABORT, 'talks are never deleted'); END;
    CREATE TABLE judged (
        id INTEGER PRIMARY KEY,
        judged_at INTEGER NOT NULL,
        playlist TEXT NOT NULL,
        before TEXT NOT NULL,
        recording TEXT NOT NULL,
        kind TEXT NOT NULL,
        why TEXT NOT NULL,
        verdict TEXT NOT NULL,
        note TEXT NOT NULL
    );
    CREATE TRIGGER judged_is_kept BEFORE DELETE ON judged
    BEGIN SELECT RAISE(ABORT, 'verdicts are never deleted'); END;
    CREATE TABLE revisions (
        id INTEGER PRIMARY KEY,
        changed_at INTEGER NOT NULL,
        playlist TEXT NOT NULL,
        uris TEXT NOT NULL
    );
    CREATE TRIGGER revisions_are_kept BEFORE DELETE ON revisions
    BEGIN SELECT RAISE(ABORT, 'revisions are never deleted'); END;
    """,
    """
    CREATE TABLE told (
        id INTEGER PRIMARY KEY,
        told_at INTEGER NOT NULL,
        recording TEXT NOT NULL,
        artist TEXT NOT NULL,
        artist_id TEXT NOT NULL,
        album TEXT NOT NULL,
        album_id TEXT NOT NULL,
        year INTEGER,
        title TEXT NOT NULL,
        text TEXT NOT NULL,
        sources TEXT NOT NULL,
        story TEXT
    );
    CREATE TRIGGER told_is_kept BEFORE DELETE ON told
    BEGIN SELECT RAISE(ABORT, 'what was told is never deleted'); END;
    """,
    """
    CREATE TABLE seen (
        id INTEGER PRIMARY KEY,
        seen_at INTEGER NOT NULL,
        playlist TEXT NOT NULL,
        tracks TEXT NOT NULL
    );
    CREATE INDEX idx_seen_playlist ON seen(playlist);
    CREATE TABLE covers (
        id INTEGER PRIMARY KEY,
        made_at INTEGER NOT NULL,
        playlist TEXT NOT NULL,
        tracks TEXT NOT NULL,
        summary TEXT NOT NULL,
        description TEXT NOT NULL,
        picture TEXT
    );
    CREATE TRIGGER covers_are_kept BEFORE DELETE ON covers
    BEGIN SELECT RAISE(ABORT, 'covers are never deleted'); END;
    """,
    """
    CREATE TABLE facts (
        id INTEGER PRIMARY KEY,
        learned_at INTEGER NOT NULL,
        kind TEXT NOT NULL,
        names TEXT NOT NULL,
        text TEXT NOT NULL,
        withdrawn_at INTEGER
    );
    CREATE TRIGGER facts_are_kept BEFORE DELETE ON facts
    BEGIN SELECT RAISE(ABORT, 'what was taught is never deleted'); END;
    """,
    # Whether the host is wanted in a playlist, so that an order outlives a restart.
    """
    CREATE TABLE presence (
        playlist TEXT PRIMARY KEY,
        state TEXT NOT NULL,
        changed_at INTEGER NOT NULL,
        trouble TEXT NOT NULL
    );
    """,
    # What the host says of a track holds in any order; what ties it to another, only there.
    """
    CREATE TABLE comments (
        voice TEXT PRIMARY KEY,
        recording TEXT NOT NULL,
        playlist TEXT NOT NULL,
        text TEXT NOT NULL,
        made_at INTEGER NOT NULL,
        withdrawn_at INTEGER
    );
    CREATE TABLE links (
        id INTEGER PRIMARY KEY,
        playlist TEXT NOT NULL,
        before TEXT NOT NULL,
        recording TEXT NOT NULL,
        voice TEXT NOT NULL,
        text TEXT NOT NULL,
        made_at INTEGER NOT NULL
    );
    """,
    # What the owner wrote of a track, and what the radio that never stops gave.
    """
    CREATE TABLE remarks (
        id INTEGER PRIMARY KEY,
        written_at INTEGER NOT NULL,
        recording TEXT NOT NULL,
        artist TEXT NOT NULL,
        artist_id TEXT NOT NULL,
        album TEXT NOT NULL,
        album_id TEXT NOT NULL,
        year INTEGER,
        title TEXT NOT NULL,
        text TEXT NOT NULL,
        withdrawn_at INTEGER
    );
    CREATE INDEX idx_remarks_recording ON remarks(recording);
    CREATE TRIGGER remarks_are_kept BEFORE DELETE ON remarks
    BEGIN SELECT RAISE(ABORT, 'what the owner wrote is never deleted'); END;
    CREATE TABLE aired (
        id INTEGER PRIMARY KEY,
        starts_at INTEGER NOT NULL,
        seconds INTEGER NOT NULL,
        recording TEXT NOT NULL,
        path TEXT NOT NULL,
        artist TEXT NOT NULL,
        title TEXT NOT NULL,
        album TEXT NOT NULL,
        kind TEXT NOT NULL,
        why TEXT NOT NULL
    );
    CREATE INDEX idx_aired_starts_at ON aired(starts_at);
    """,
    # Several stations, and the host has their time on the air.
    """
    ALTER TABLE aired ADD COLUMN station TEXT NOT NULL DEFAULT 'live';
    ALTER TABLE aired ADD COLUMN lead INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE aired ADD COLUMN voices TEXT NOT NULL DEFAULT '';
    """,
)


def default_radio_path() -> Path:
    return default_db_path().with_name("radio.db")


_AIRED = (
    "id, starts_at, seconds, recording, path, artist, title, album, kind, why, "
    "station, lead, voices"
)


class RadioStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or default_radio_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30.0)
        try:
            self._migrate()
        except BaseException:
            self.conn.close()
            raise

    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError(
                f"{self.path} was written by a newer version of LinerNodes"
            )
        for number, script in enumerate(MIGRATIONS[version:], version + 1):
            self.conn.executescript(
                f"BEGIN; {script} PRAGMA user_version = {number}; COMMIT;"
            )

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def played(
        self,
        at: int,
        recording: str,
        artist: str,
        title: str,
        kind: str,
        why: str,
        seconds: int,
        skipped: bool,
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO plays (played_at, recording, artist, title, kind, why, seconds, skipped) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (at, recording, artist, title, kind, why, seconds, skipped),
            )

    def say(
        self, at: int, recording: str, artist: str, title: str, opinion: Opinion
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO opinions (given_at, recording, artist, title, opinion) "
                "VALUES (?, ?, ?, ?, ?)",
                (at, recording, artist, title, opinion),
            )

    def opinions(self) -> dict[str, str]:
        """The last opinion given on each recording."""
        rows = self.conn.execute("SELECT recording, opinion FROM opinions ORDER BY id")
        return dict(rows.fetchall())

    def named_opinions(self) -> dict[str, tuple[str, str, str]]:
        """The same with the artist and title, for a track known by another ID elsewhere."""
        rows = self.conn.execute(
            "SELECT recording, opinion, artist, title FROM opinions ORDER BY id"
        )
        found: dict[str, tuple[str, str, str]] = {}
        for recording, *one in rows:
            found.pop(recording, None)  # the last one said comes last
            found[recording] = tuple(one)
        return found

    def skips(self) -> Counter[str]:
        rows = self.conn.execute(
            "SELECT recording, COUNT(*) FROM plays WHERE skipped GROUP BY recording"
        )
        return Counter(dict(rows.fetchall()))

    def offered(self, at: int, given: Iterable[tuple[str, str, str, str, str]]) -> None:
        """Remember a playlist: recording, artist, title, kind and why of each track."""
        with self.conn:
            self.conn.executemany(
                "INSERT INTO offered (offered_at, recording, artist, title, kind, why) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ((at, *one) for one in given),
            )

    def advise(self, advice: Advice) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO advice (kind, name, says, until, given_at) "
                "VALUES (?, ?, ?, ?, ?)",
                advice,
            )

    def advice(self, now: float) -> list[Advice]:
        """What holds now: the last word on each subject."""
        rows = self.conn.execute(
            "SELECT kind, name, says, until, given_at FROM advice ORDER BY id"
        )
        last: dict[tuple[str, str], Advice] = {}
        for one in map(Advice._make, rows):
            # Some days of "less" pause what was said before, they do not replace it.
            if one.until is None or one.until > now:
                last[one.kind, normalize_name(one.name)] = one
        return [one for one in last.values() if one.says != "none"]

    def learn(self, at: int, kind: str, names: list[str], text: str) -> Fact:
        """Keep what the owner taught, once."""
        for one in self.facts():
            if (one.kind, one.names, one.text) == (kind, names, text):
                return one
        with self.conn:
            row = self.conn.execute(
                "INSERT INTO facts (learned_at, kind, names, text) VALUES (?, ?, ?, ?)",
                (at, kind, json.dumps(names, ensure_ascii=False), text),
            )
        return Fact(int(row.lastrowid or 0), at, kind, names, text)

    def unlearn(self, at: int, number: int) -> Fact | None:
        """Take back a fact. It is kept, and no longer holds."""
        found = next((one for one in self.facts() if one.number == number), None)
        if found:
            with self.conn:
                self.conn.execute(
                    "UPDATE facts SET withdrawn_at = ? WHERE id = ?", (at, number)
                )
        return found

    def attend(
        self, at: int, playlist: str, state: Presence, trouble: str = ""
    ) -> None:
        """Note where the host stands in a playlist, by its address or its ID."""
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO presence VALUES (?, ?, ?, ?)",
                (playlist, state, at, trouble),
            )

    def presence(self) -> dict[str, tuple[Presence, str]]:
        """Where the host stands, and what stopped them, by playlist."""
        rows = self.conn.execute("SELECT playlist, state, trouble FROM presence")
        return {one: (state, trouble) for one, state, trouble in rows}

    def comment(
        self, at: int, recording: str, one: Comment, instead: bool = False
    ) -> None:
        """Attach a comment to a track, or put it in place of the others of its playlist."""
        with self.conn:
            if instead:
                self.conn.execute(
                    "UPDATE comments SET withdrawn_at = ? WHERE recording = ? "
                    "AND playlist = ? AND withdrawn_at IS NULL",
                    (at, recording, one.playlist),
                )
            self.conn.execute(
                "INSERT OR REPLACE INTO comments VALUES (?, ?, ?, ?, ?, NULL)",
                (one.voice, recording, one.playlist, one.text, at),
            )

    def comments(self) -> dict[str, list[Comment]]:
        """The comments of each recording, the last one first."""
        rows = self.conn.execute(
            "SELECT recording, voice, text, playlist FROM comments "
            "WHERE withdrawn_at IS NULL ORDER BY made_at DESC, rowid DESC"
        )
        found: dict[str, list[Comment]] = {}
        for recording, *one in rows:
            found.setdefault(recording, []).append(Comment(*one))
        return found

    def link(
        self, at: int, playlist: str, before: str, recording: str, voice: str, text: str
    ) -> None:
        """Keep what ties a track to the one before, empty when nothing does.

        Without a track before, it opens this playlist.
        """
        with self.conn:
            self.conn.execute(
                "INSERT INTO links (playlist, before, recording, voice, text, made_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (playlist, before, recording, voice, text, at),
            )

    def links(self) -> dict[tuple[str, str], tuple[str, str]]:
        """The voice and text of the last link by its recordings, or playlist and opening."""
        rows = self.conn.execute(
            "SELECT playlist, before, recording, voice, text FROM links ORDER BY id"
        )
        return {(b or p, r): (voice, text) for p, b, r, voice, text in rows}

    def facts(self) -> list[Fact]:
        rows = self.conn.execute(
            "SELECT id, learned_at, kind, names, text FROM facts "
            "WHERE withdrawn_at IS NULL ORDER BY id"
        )
        return [
            Fact(number, at, kind, json.loads(names), text)
            for number, at, kind, names, text in rows
        ]

    # --- What the owner wrote of a track

    def remark(self, one: Remark) -> Remark:
        """Keep a remark, and return it with its number."""
        with self.conn:
            row = self.conn.execute(
                "INSERT INTO remarks (written_at, recording, artist, artist_id, album, "
                "album_id, year, title, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                one[1:],
            )
        return one._replace(number=int(row.lastrowid or 0))

    def place(
        self, number: int, artist_id: str, album: str, album_id: str, year: int | None
    ) -> None:
        """Say which note a remark belongs to, once it is known."""
        with self.conn:
            self.conn.execute(
                "UPDATE remarks SET artist_id = ?, album = ?, album_id = ?, year = ? "
                "WHERE id = ?",
                (artist_id, album, album_id, year, number),
            )

    def unremark(self, at: int, number: int) -> Remark | None:
        """Take a remark back. It is kept, and shown nowhere."""
        found = next((one for one in self.remarks() if one.number == number), None)
        if found:
            with self.conn:
                self.conn.execute(
                    "UPDATE remarks SET withdrawn_at = ? WHERE id = ?", (at, number)
                )
        return found

    def remarks(self) -> list[Remark]:
        """All that hold, the oldest first."""
        rows = self.conn.execute(
            "SELECT id, written_at, recording, artist, artist_id, album, album_id, "
            "year, title, text FROM remarks WHERE withdrawn_at IS NULL ORDER BY id"
        )
        return list(map(Remark._make, rows))

    # --- The radios that never stop

    def air(self, tracks: Iterable[Aired]) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT INTO aired (starts_at, seconds, recording, path, artist, title, "
                "album, kind, why, station, lead, voices) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (one[1:] for one in tracks),
            )

    def aired(self, since: int, count: int = -1, station: str = "live") -> list[Aired]:
        """What ends after a moment, in order."""
        rows = self.conn.execute(
            f"SELECT {_AIRED} FROM aired WHERE station = ? "
            "AND starts_at + lead + seconds > ? ORDER BY id LIMIT ?",
            (station, since, count),
        )
        return list(map(Aired._make, rows))

    def last_aired(
        self, count: int, station: str = "live", until: int | None = None
    ) -> list[Aired]:
        """The last ones planned, in order, up to one of them when it is given."""
        rows = self.conn.execute(
            f"SELECT {_AIRED} FROM aired WHERE station = ? AND id <= ? "
            "ORDER BY id DESC LIMIT ?",
            (station, 2**62 if until is None else until, count),
        ).fetchall()
        return list(map(Aired._make, reversed(rows)))

    def speaks(self, number: int, voices: str, lead: int, station: str) -> None:
        """The host speaks before this track: it and those after it wait for them."""
        with self.conn:
            self.conn.execute(
                "UPDATE aired SET starts_at = starts_at + ? "
                "WHERE station = ? AND id > ?",
                (lead, station, number),
            )
            self.conn.execute(
                "UPDATE aired SET voices = ?, lead = ? WHERE id = ?",
                (voices, lead, number),
            )

    def unplan(self, after: int, station: str = "live") -> None:
        """Drop what was planned after this one: nobody heard it, and it is chosen again."""
        with self.conn:
            self.conn.execute(
                "DELETE FROM aired WHERE station = ? AND id > ?", (station, after)
            )

    def spoke(
        self, at: int, playlist: str, recording: str, text: str, cost: float
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO said (said_at, playlist, recording, text, cost) "
                "VALUES (?, ?, ?, ?, ?)",
                (at, playlist, recording, text, cost),
            )

    def tell(self, one: Told) -> None:
        """Keep a story with what it is about, for the notes."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO told (told_at, recording, artist, artist_id, album, album_id, "
                "year, title, text, sources, story) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                one._replace(sources=json.dumps(one.sources)),  # type: ignore[arg-type]
            )

    def told(self) -> dict[int, Told]:
        """Every story by its number, the oldest first."""
        rows = self.conn.execute(
            "SELECT id, told_at, recording, artist, artist_id, album, album_id, year, "
            "title, text, sources, story FROM told ORDER BY id"
        )
        return {
            row[0]: Told._make((*row[1:10], json.loads(row[10]), row[11]))
            for row in rows
        }

    def lasts(self, number: int, story: str) -> None:
        """What is worth keeping of a story, nothing at all when it is empty."""
        with self.conn:
            self.conn.execute("UPDATE told SET story = ? WHERE id = ?", (story, number))

    # --- What is said to the radio

    def ask(self, at: int, playlist: str, about: str, asked: str) -> int:
        with self.conn:
            row = self.conn.execute(
                "INSERT INTO talks (asked_at, playlist, about, asked, state, answer, done) "
                "VALUES (?, ?, ?, ?, 'waiting', '', '[]')",
                (at, playlist, about, asked),
            )
        return int(row.lastrowid or 0)

    def answer(
        self, number: int, state: str, answer: str, done: Iterable[str], playlist: str
    ) -> None:
        said = json.dumps(list(done), ensure_ascii=False)
        with self.conn:
            self.conn.execute(
                "UPDATE talks SET state = ?, answer = ?, done = ?, playlist = ? "
                "WHERE id = ?",
                (state, answer, said, playlist, number),
            )

    def talks(self, count: int) -> list[Talk]:
        """The last ones, the oldest first."""
        rows = self.conn.execute(
            "SELECT id, asked_at, playlist, about, asked, state, answer, done "
            "FROM talks ORDER BY id DESC LIMIT ?",
            (count,),
        ).fetchall()
        return [Talk._make((*row[:-1], json.loads(row[-1]))) for row in reversed(rows)]

    def judge(self, at: int, one: Verdict) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO judged (playlist, before, recording, kind, why, verdict, "
                "note, judged_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (*one, at),
            )

    def verdicts(self) -> dict[tuple[str, str], Verdict]:
        """The last word on each passage, by the recordings before and after."""
        rows = self.conn.execute(
            "SELECT playlist, before, recording, kind, why, verdict, note "
            "FROM judged WHERE recording != '' ORDER BY id"
        )
        last = {(one.before, one.recording): one for one in map(Verdict._make, rows)}
        return {passage: one for passage, one in last.items() if one.verdict != "none"}

    def judged(self, playlist: str) -> list[Verdict]:
        """What was thought of a whole playlist."""
        rows = self.conn.execute(
            "SELECT playlist, before, recording, kind, why, verdict, note "
            "FROM judged WHERE recording = '' AND playlist = ? ORDER BY id",
            (playlist,),
        )
        return list(map(Verdict._make, rows))

    def changed(self, at: int, playlist: str, uris: Iterable[str]) -> None:
        """Keep the order a playlist had before a change."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO revisions (changed_at, playlist, uris) VALUES (?, ?, ?)",
                (at, playlist, json.dumps(list(uris))),
            )

    def before(self, playlist: str) -> list[str] | None:
        """The order before the last change."""
        row = self.conn.execute(
            "SELECT uris FROM revisions WHERE playlist = ? ORDER BY id DESC LIMIT 1",
            (playlist,),
        ).fetchone()
        return json.loads(row[0]) if row else None

    # --- What a playlist shows of itself

    def see(self, at: int, playlist: str, name: str, tracks: list[str]) -> None:
        """Note the tracks of a playlist when they are no longer those of the last time."""
        row = self.conn.execute(
            "SELECT tracks FROM seen WHERE playlist = ? ORDER BY id DESC LIMIT 1",
            (playlist,),
        ).fetchone()
        if row and json.loads(row[0]) == tracks:
            return
        rows = [(at, playlist, json.dumps(tracks))]
        if row is None:  # it may be older than the first time it is looked at
            first = self.conn.execute(
                "SELECT MIN(at) FROM (SELECT changed_at AS at FROM revisions "
                "WHERE playlist = ? UNION ALL SELECT said_at FROM said WHERE playlist = ?)",
                (playlist, name),
            ).fetchone()[0]
            if first is not None and first < at:
                rows.insert(0, (first, playlist, "[]"))
        with self.conn:
            self.conn.executemany(
                "INSERT INTO seen (seen_at, playlist, tracks) VALUES (?, ?, ?)", rows
            )

    def dates(self) -> dict[str, tuple[int, int]]:
        """When each playlist was first seen, and last changed."""
        rows = self.conn.execute(
            "SELECT playlist, MIN(seen_at), MAX(seen_at) FROM seen GROUP BY playlist"
        )
        return {playlist: (first, last) for playlist, first, last in rows}

    def cover(self, at: int, playlist: str, tracks: list[str], one: Cover) -> None:
        picture = json.dumps(one.picture._asdict()) if one.picture else None
        with self.conn:
            self.conn.execute(
                "INSERT INTO covers (made_at, playlist, tracks, summary, description, "
                "picture) VALUES (?, ?, ?, ?, ?, ?)",
                (at, playlist, json.dumps(tracks), *one[:2], picture),
            )

    def covers(self) -> dict[str, tuple[list[str], Cover]]:
        """The last cover of each playlist, with the tracks it was made from."""
        rows = self.conn.execute(
            "SELECT playlist, tracks, summary, description, picture "
            "FROM covers ORDER BY id"
        )
        return {
            playlist: (
                json.loads(tracks),
                Cover(
                    summary,
                    description,
                    Picture(**json.loads(picture)) if picture else None,
                ),
            )
            for playlist, tracks, summary, description, picture in rows
        }

    def spent(self, since: int) -> float:
        """What the host cost, in dollars."""
        return self.conn.execute(
            "SELECT TOTAL(cost) FROM said WHERE said_at >= ?", (since,)
        ).fetchone()[0]

    def last_said(self, count: int) -> list[str]:
        rows = self.conn.execute(
            "SELECT text FROM said WHERE text != '' ORDER BY id DESC LIMIT ?", (count,)
        )
        return [text for (text,) in rows]

    def said_in(self, playlist: str) -> dict[str, str]:
        """The last words before each recording, those of this playlist first."""
        rows = self.conn.execute(
            "SELECT recording, text FROM said ORDER BY playlist = ?, id", (playlist,)
        )
        return dict(rows.fetchall())

    def texts(self) -> list[str]:
        """All that was ever recorded."""
        return [text for (text,) in self.conn.execute("SELECT text FROM said")]

    def reason(self, recording: str) -> tuple[str, str]:
        """The kind and words of the last link that gave a recording."""
        row = self.conn.execute(
            "SELECT kind, why FROM offered WHERE recording = ? ORDER BY id DESC LIMIT 1",
            (recording,),
        ).fetchone()
        return row or ("", "")

    def given(self, recording: str) -> tuple[str, str] | None:
        """The artist and title of a recording played or put in a playlist before."""
        return self.conn.execute(
            "SELECT artist, title FROM offered WHERE recording = ? "
            "UNION ALL SELECT artist, title FROM plays WHERE recording = ? LIMIT 1",
            (recording, recording),
        ).fetchone()

    def last_given(self) -> dict[str, int]:
        """When each recording was last played, or put in a playlist on Spotify."""
        rows = self.conn.execute(
            "SELECT recording, MAX(at) FROM "
            "(SELECT recording, played_at AS at FROM plays "
            "UNION ALL SELECT recording, offered_at FROM offered) GROUP BY recording"
        )
        return dict(rows.fetchall())
