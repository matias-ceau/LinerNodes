"""Talk to the radio: change the playlist that plays, question it, ask for something."""

from __future__ import annotations

import base64
import binascii
import fcntl
import json
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, redirect_stdout, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, NamedTuple, Protocol

import click

from ..backend.database.database import LinerDatabase
from ..config.config_manager import ConfigManager
from ..history.store import HistoryStore, default_history_path
from ..knowledge_graph import wikidata
from ..knowledge_graph.lookups import LookupStore, default_lookups_path
from ..knowledge_graph.polite_client import PoliteClient, ServiceError
from ..radio import journal, live, settings, stories
from ..radio.atlas import Atlas, Note
from ..radio.host import HostError
from ..radio.knowing import RECENT, Heard, Knowing, said
from ..radio.openrouter import OpenRouterError
from ..radio.playlist import Spoken
from ..radio.spotify import Found, Spotify, SpotifyError
from ..radio.store import Advice, Fact, RadioStore, Remark, Verdict
from ..radio.talk import (
    LAST,
    Action,
    Answer,
    TalkError,
    checked,
    edited,
    prompt,
    understood,
)
from ..text import normalize_name
from . import radio_commands
from .radio_commands import Purse, _clear_errors, _json, _stories_of, every, radio
from .radio_notes import Known, keep, mark, write
from .radio_settings import Settings

TOLD = 20_000  # characters of the articles given to answer
FILES, PICTURE, TEXT = 4, 4_000_000, 20_000  # at most: files, bytes, characters
ARTICLE = 2500  # characters of an article, or of a note, on a sheet
SHEETS = 40_000  # bytes of all the sheets read for an answer
MIND = "gemini-4-neon-medium"  # who answers: it thinks more than who writes
ROUNDS = 3  # answers of the AI for one talk, the last one without looking further
LOST = 900  # seconds after which a talk without an answer will have none
CHANGES = ("remove", "ban", "move", "add", "order", "undo")
LONG = ("make", "create", "albums")  # they take minutes, and make another playlist
OWN = re.compile(r"[0-9a-f]{16}")  # the ID of a playlist of the owner's files
Later = Callable[[], list[str]]  # what takes minutes, and the lines that tell it


class Fix(NamedTuple):
    """How a passage is to be told again."""

    why: str | None  # the true link, None when it was right
    text: str  # what to tell


Again = Mapping[tuple[str, str], Fix]  # by the recordings of the passage


@dataclass
class Place:
    """A playlist as it is on Spotify, with what the program says of it."""

    name: str
    address: str
    found: list[Found]
    tracks: list[dict[str, Any]]  # of the program, in the order of `found`
    now: int | None  # the number of the track that plays, from 1
    hosted: bool
    followed: bool  # the program knows it as it is

    @property
    def uris(self) -> list[str]:
        return [one.uri for one in self.found]

    def pair(self, number: int) -> tuple[str, str]:
        """The recordings of a passage, by the number of its second track."""
        before = self.tracks[number - 2]["id"] if number > 1 else ""
        return before, self.tracks[number - 1]["id"]


class Where(Protocol):
    """Where a playlist lives, and what can be done with it there."""

    def look(self, link: str, uri: str = "") -> Place: ...
    def number(self, place: Place, uri: str) -> int | None: ...
    def again(self, place: Place) -> Place: ...
    def find(self, artist: str, title: str) -> Found | None: ...
    def told(self, asked: str) -> dict[str, Any]: ...
    def queue(self, uri: str) -> None: ...
    def skip(self) -> None: ...
    def put(self, place: Place, wanted: list[str], name: str = "") -> None: ...
    def follow(
        self, place: Place, again: Again | None = None, host: bool | None = None
    ) -> Later | None: ...


class InSpotify:
    def __init__(self, store: RadioStore) -> None:
        self.spotify, self.store = Spotify(), store
        self.queue, self.skip = self.spotify.queue, self.spotify.skip

    def look(self, link: str, uri: str = "") -> Place:
        return look(self.spotify, self.store, link, uri)

    def number(self, place: Place, uri: str) -> int | None:
        return place.uris.index(uri) + 1 if uri in place.uris else None

    def again(self, place: Place) -> Place:
        playing = (place.uris[place.now - 1], "") if place.now else None
        return _placed(
            self.spotify, self.store, place.name, place.address, place.found, playing
        )

    def find(self, artist: str, title: str) -> Found | None:
        return find(self.spotify, artist, title)

    def told(self, asked: str) -> dict[str, Any]:
        return {}

    def put(self, place: Place, wanted: list[str], name: str = "") -> None:
        try:
            if name and name != place.name:
                self.spotify.rename(place.address, name)
            if wanted != place.uris:
                self.spotify.change(place.address, wanted)
        finally:  # what Spotify holds now, even when it stopped in the middle
            place.name, _, place.found = self.spotify.playlist(place.address)
        # It may tell the old name for a while.
        place.name = name or place.name

    def follow(
        self, place: Place, again: Again | None = None, host: bool | None = None
    ) -> Later | None:
        return follow(place, self.store, again, host)


def where(store: RadioStore, link: str) -> Where:
    """The owner's files have an ID, and Spotify a link, or nothing for what plays."""
    if OWN.fullmatch(link):
        from .radio_files import InFiles  # it is made of what is here

        return InFiles(store)
    return InSpotify(store)


def look(spotify: Spotify, store: RadioStore, link: str = "", uri: str = "") -> Place:
    """The playlist asked for, else the one that plays, else the last one presented."""
    program = live.read(live.default_folder())
    hosted = [one["address"] for one in program["playlists"] if one["address"]]
    playing = None
    with suppress(SpotifyError):  # an access given before it could be asked
        playing = spotify.playing()
    if not link:
        heard, home = playing or ("", "")
        of = {t["uri"]: t.get("playlist") for t in reversed(program["tracks"])}
        link = home if home in hosted else of.get(uri or heard) or ""
        if not link and not hosted:
            raise TalkError(
                "no playlist is known: give its link, or `linernodes radio spotify`"
            )
        link = link or hosted[0]
    name, address, found = spotify.playlist(link)
    return _placed(spotify, store, name, address, found, playing)


def _placed(
    spotify: Spotify,
    store: RadioStore,
    name: str,
    address: str,
    found: list[Found],
    playing: tuple[str, str] | None,
) -> Place:
    known = {
        (t["uri"], t["after"]): t
        for t in live.read(live.default_folder())["tracks"]
        if t.get("playlist") == address
    }
    attached = {one.voice for some in store.comments().values() for one in some}
    alone = {uri: t for (uri, _), t in reversed(known.items())}
    tracks, before = [], None
    for one in found:
        same = known.get((one.uri, before))
        old = alone.get(one.uri, {})
        track = dict(same or {"id": old.get("id", one.uri)})
        if not same and old.get("voice") in attached:  # it follows its track
            track |= {"voice": old["voice"], "text": old.get("text")}
        if same and "why" not in same:  # a program of before
            track["kind"], track["why"] = store.reason(same["id"])
        tracks.append(track)
        before = one.uri
    uris = [one.uri for one in found]
    now = None
    if playing and playing[1] in ("", address) and playing[0] in uris:
        now = uris.index(playing[0]) + 1
    order = [t["uri"] for t in known.values()]
    return Place(name, address, found, tracks, now, bool(known), order == uris)


def follow(
    place: Place,
    store: RadioStore,
    again: Again | None = None,
    host: bool | None = None,  # to bring them, or to send them away
) -> Later | None:
    """Bring the program to the playlist as it is. What is said wrongly now is dropped.

    Returns what makes the missing voices, if the host presents this playlist.
    """
    folder, now = live.default_folder(), int(time.time())
    state = store.presence().get(place.address, ("", ""))[0]
    silent = not host if host is not None else state == "silent"
    # Asked for a word on one track where they are silent: that one, and no other.
    alone = silent and host is None and bool(again)
    shelf, choices = radio_commands._picked(place.found)
    verdicts, kept = store.verdicts(), live.said_before(folder)
    pieces: dict[int, Spoken] = {}
    texts: dict[int, str] = {}
    anew: dict[int, str] = {}  # to say again, with what to tell
    before = ""
    for number, choice in enumerate(choices):
        was = place.tracks[number]
        why, recording = was.get("why") or "", choice.track.recording
        judged = verdicts.get((before, recording))
        refused = judged is not None and judged.verdict == "bad"
        # Refused after it was said: what was said may lean on it.
        voice, text = was.get("voice"), was.get("text") or ""
        fix = (again or {}).get((before, recording))
        if fix:
            voice, anew[number] = None, fix.text
            if fix.why is not None:
                kind = "tie" if fix.why else ""
                choices[number] = replace(choice, kind=kind, why=fix.why)
        elif refused and why or host is False:
            voice = None
        elif not voice and not refused and not silent:
            uri = choice.track.uri
            last = choices[number - 1].track.uri if number else ""
            voice, text = kept.get((uri, last), (None, ""))
        if voice:
            pieces[number], texts[number] = Spoken(f"voices/{voice}", "", 0), text
        if fix:
            pass
        elif refused:
            choices[number] = replace(choice, kind="", why="")
        elif why:
            choices[number] = replace(choice, kind=was.get("kind") or "", why=why)
        before = recording
    speaks = any(
        t.get("voice")
        for t in live.read(folder)["tracks"]
        if t.get("playlist") == place.address
    )
    speaks = (
        alone or not silent and (speaks or bool(host or again) or state == "awaited")
    )
    about = _stories_of(shelf, choices)
    live.save(folder, choices, pieces, texts, now, place.address, place.name, about)
    if silent:
        store.attend(now, place.address, "silent")
    if not speaks:
        return None
    if not alone:
        store.attend(now, place.address, "awaited")

    def later() -> list[str]:
        ways = [
            (c.track.uri, choices[n - 1].track.uri if n else None)
            for n, c in enumerate(choices)
        ]
        with attending(place.address) as own:  # another thread may do it
            there = {
                (t["uri"], t["after"])
                for t in live.read(folder)["tracks"]
                if t.get("playlist") == place.address and t.get("voice")
            }

            def ready(
                made: Mapping[int, Spoken],
                said: Mapping[int, str],
                more: bool,
                trouble: str,
            ) -> None:
                if not more:
                    attended(own, place.address, trouble)
                if sent_away(own, place.address) and not alone:
                    return
                voices = {
                    ways[n]: (Path(p.file).name, said[n]) for n, p in made.items()
                }
                live.add_voices(folder, place.address, voices, int(time.time()))

            radio_commands._present(
                shelf,
                choices,
                own,
                folder / "voices",
                place.name,
                every(),
                beside={n for n, way in enumerate(ways) if alone or way in there},
                again=anew,
                ready=ready,
                home=place.address,
            )
        return []

    return later


@contextmanager
def attending(playlist: str) -> Iterator[RadioStore]:
    """One host at a time, whoever asked: two would say, and cost, the same twice."""
    folder = live.default_folder()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".speaking").open("w") as lock, RadioStore() as store:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield store
        except TalkError:  # it is gone: nobody is awaited there
            attended(store, playlist)
            raise
        except Exception as error:
            attended(store, playlist, str(error) or type(error).__name__)
            raise


def attended(store: RadioStore, playlist: str, trouble: str = "") -> None:
    """All is said, or something stopped the host: then they are still awaited."""
    if not sent_away(store, playlist):
        state = "awaited" if trouble else "there"
        store.attend(int(time.time()), playlist, state, trouble)


def sent_away(store: RadioStore, playlist: str) -> bool:
    return store.presence().get(playlist, ("", ""))[0] == "silent"


def bring(link: str, name: str = "") -> list[str]:
    """Have the host speak in a playlist, wherever they are missed."""
    try:
        with RadioStore() as store:
            there = where(store, link)
            with _in_turn():
                place = there.look(link)
                place.name = place.name or name
                later = there.follow(place, host=True)
    except Exception as error:
        gone = isinstance(error, TalkError)
        with RadioStore() as store:
            attended(store, link, "" if gone else str(error) or type(error).__name__)
        raise
    return later() if later else []


def find(spotify: Spotify, artist: str, title: str) -> Found | None:
    """A track by its names, never one of somebody else."""
    who, what = normalize_name(artist), normalize_name(title)
    near = []
    for one in spotify.search(artist, title):
        names = [normalize_name(name) for _, name in one.artists]
        same = normalize_name(one.title)
        if not any(who == n or who in n.split(" & ") for n in names):
            continue
        if same == what:
            return one
        if same.startswith(what) or what.startswith(same):
            near.append(one)
    return near[0] if near else None


@contextmanager
def _in_turn() -> Iterator[None]:
    """One talk at a time, from the app as from a command."""
    folder = live.default_folder()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".talk").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def dress(tracks: Sequence[dict[str, Any]]) -> None:
    """Give the tracks of a program all that may be said there, in any order.

    `comments` are voices that hold after any track, `link` one for the track before only.
    """
    with RadioStore() as store:
        comments, links = store.comments(), store.links()
        verdicts = store.verdicts()
    last: dict[str, str] = {}
    for track in tracks:
        home = track.get("playlist") or ""
        before = last.get(home, "")
        last[home] = track["id"]
        some = comments.get(track["id"], [])
        if track.get("voice") not in {one.voice for one in some}:
            continue  # silent, or a piece of before, that names the track before
        voices = [track["voice"], *(one.voice for one in some)]
        track["comments"] = list(dict.fromkeys(voices))
        track["says"] = track.get("text") or ""  # of the track alone
        voice, text = links.get((before or home, track["id"]), ("", ""))
        judged = verdicts.get((before, track["id"]))
        if voice and not (judged and judged.verdict == "bad"):
            track["link"], track["link_says"] = voice, text
            track["text"] = f"{text} {track.get('text') or ''}".strip()


def facts(place: Place, store: RadioStore) -> list[dict[str, Any]]:
    """Each track, why it is there and what is said of it."""
    verdicts = store.verdicts()
    links, before = store.links(), place.address
    made = []
    for number, (one, track) in enumerate(
        zip(place.found, place.tracks, strict=True), 1
    ):
        judged = verdicts.get(place.pair(number))
        link = (
            links.get((before, track["id"]), ("", ""))[1] if track.get("voice") else ""
        )
        before = track["id"]
        own: dict[str, Any] = {"artist": one.artists[0][1], "title": one.title}
        mark([own])
        made.append(
            {
                "number": number,
                "id": track["id"],
                "uri": one.uri,
                "title": one.title,
                "artist": ", ".join(name for _, name in one.artists),
                "album": one.album,
                "year": one.year,
                "why": track.get("why") or "",
                "host_says": f"{link} {track.get('text') or ''}".strip(),
                "verdict": judged.verdict if judged else None,
                "opinion": own["opinion"] or None,
                "their_notes": [
                    {"note": n["id"], "text": n["text"]} for n in own["notes"]
                ],
            }
        )
    return made


def _told(place: Place, about: int | None, asked: str) -> dict[str, str]:
    """The articles of the track they speak of, and of those they name."""
    path = default_lookups_path()
    if not path.exists():
        return {}
    said = f" {normalize_name(asked)} "
    wanted = [about] if about else []
    for number, one in enumerate(place.found, 1):
        names = [one.title.partition(" - ")[0], *(name for _, name in one.artists)]
        if number != about and any(f" {normalize_name(n)} " in said for n in names):
            wanted.append(number)
    found: dict[str, str] = {}
    seen: set[str] = set()
    with LookupStore(path, create=False) as lookups:
        for number in wanted[:4]:
            for key in place.tracks[number - 1].get("about") or ():
                text = "" if key in seen else stories.text(lookups, key)
                seen.add(key)
                if text:
                    title = place.found[number - 1].title
                    share = TOLD // (3 * min(len(wanted), 4))
                    found[f"{title} ({len(found) + 1})"] = text[:share]
    return found


def _knowing(store: RadioStore, config: ConfigManager) -> Knowing:
    """All that the host may ask about, read from what is kept here."""
    library, since = LinerDatabase(), int(time.time()) - RECENT
    with library.connection() as conn:
        atlas = Atlas(conn, friends=False)  # an AI reads it
        groups = dict(
            conn.execute(
                "SELECT entity_id, release_group_mbid FROM albums "
                "WHERE release_group_mbid IS NOT NULL"
            )
        )
        credits = dict(conn.execute("SELECT entity_id, artist_credit FROM albums"))
    heard: list[Heard] = []
    if default_history_path().exists():
        with HistoryStore(default_history_path()) as history:
            rows = history.conn.execute(
                "SELECT artist, title, COUNT(*), MAX(listened_at), "
                "SUM(listened_at > ?) FROM listens GROUP BY artist, title",
                (since,),
            )
            heard = [Heard._make(row) for row in rows]
    books: list[journal.Notebook | None] = []

    def words(note: Note) -> str:
        if note.kind not in ("album", "artist", "person"):
            return ""
        if not books:  # read once, and only when somebody asks
            books.append(radio_commands._notebook(config))
        if books[0] is None:
            return ""
        if note.kind == "album":
            artist = credits.get(note.id) or ""
            found = books[0].album(groups.get(note.id, ""), artist, note.name)
        else:
            found = books[0].person(note.id.removeprefix("artist:"), note.name)
        return journal.own_words(found)[:ARTICLE] if found else ""

    def article(note: Note) -> str:
        key = groups.get(note.id, "") if note.kind == "album" else note.id
        key = key.removeprefix("artist:")
        if not wikidata.is_mbid(key):
            return ""
        contact = config.get("services", "contact")
        contact = contact or config.get("listenbrainz", "contact")
        with LookupStore(default_lookups_path()) as lookups:
            with suppress(ServiceError):  # what is kept already will do
                stories.ask(
                    lookups, [key], lambda host: PoliteClient(host, contact, 0.5)
                )
            return stories.text(lookups, key)[:ARTICLE]

    return Knowing(atlas, heard, store.facts(), article, words)


def _speaks(store: RadioStore, place: Place) -> str:
    state, trouble = store.presence().get(place.address, ("", ""))
    count = sum(bool(track.get("voice")) for track in place.tracks)
    said = f"yes, before {count} tracks" if count else "no"
    if state == "awaited" and trouble:
        return f"{said}. The rest could not be made: {trouble}"
    return (
        f"{said}. More is being made now, for some minutes"
        if state == "awaited"
        else said
    )


def _answer(
    store: RadioStore,
    config: ConfigManager,
    place: Place,
    asked: str,
    about: int | None,
    pictures: list[bytes],
    **more: Any,
) -> Answer:
    """What the host answers, once they read all they asked for."""
    knowing, now = _knowing(store, config), int(time.time())
    held = settings.shown(config.config.get("host") or {})
    shown = ("id", "uri")
    tracks = [
        {k: v for k, v in one.items() if v and k not in shown}
        for one in facts(place, store)
    ]
    names = knowing.named_in(asked)
    if about:
        names += [name for _, name in place.found[about - 1].artists]
    read = {normalize_name(name): name for name in reversed(names)}
    sheets = [knowing.sheet(name) for name in read.values()]
    purse = Purse(store, config, place.name)
    purse.mind = config.get("host", "mind", MIND)
    told = {
        "the_library_and_their_listens": knowing.whole(),
        "their_playlists": [
            one["name"] for one in live.read(live.default_folder())["playlists"]
        ],
        "you_speak_in_this_playlist": _speaks(store, place),
        "how_you_speak": {k: held[k] for k in ("every", "length", "tone", "language")},
        "they_taught": [{"fact": f.number, "says": said(f)} for f in store.facts()],
        "articles": _told(place, about, asked),
        "their_tastes": [a._asdict() for a in store.advice(now)],
        "what_they_thought_of_the_whole": [
            {"verdict": v.verdict, "note": v.note} for v in store.judged(place.address)
        ],
        "said_before": [
            {"they": t.asked, "you": t.answer, "done": t.done}
            for t in store.talks(LAST + 1)
            if t.answer or t.done
        ],
        **more,
    }
    for left in reversed(range(ROUNDS)):
        while len(sheets) > 1 and len(json.dumps(sheets).encode()) > SHEETS:
            sheets.pop(0)  # the first ones were guesses, or served already
        answer = understood(
            purse.write(
                prompt(
                    asked,
                    held["language"],
                    place.name,
                    tracks,
                    place.now,
                    about,
                    held["name"],
                    sheets,
                    not left,
                    **told,
                ),
                *([pictures] if pictures else []),
            ),
            len(place.found),
        )
        wanted = {normalize_name(one): one for one in answer.look}
        new = [name for key, name in wanted.items() if key not in read]
        if not answer.look:
            return answer
        read |= wanted
        sheets += [knowing.sheet(name) for name in new]
    raise TalkError("the host never answered")


def discuss(
    store: RadioStore,
    asked: str,
    link: str = "",
    uri: str = "",
    actions: list[Any] | None = None,
    files: Sequence[Any] = (),
) -> tuple[Place, Answer, list[str], list[Later]]:
    """Answer, do what is quick, and return what remains to do."""
    there, config = where(store, link), ConfigManager()
    texts, pictures = given(files)
    with _in_turn():
        place, later = there.look(link, uri), None
        if place.hosted and not place.followed:  # it was changed by hand
            later = there.follow(place)
            place = there.again(place)
        # A track named and no longer there is not to be taken for the one that plays.
        about = there.number(place, uri) if uri else place.now
        count = len(place.found)
        if actions is not None:
            answer = Answer(
                "",
                [
                    checked(
                        _this(one, about, lambda uri: there.number(place, uri)), count
                    )
                    for one in actions
                ],
            )
        else:
            answer = _answer(
                store,
                config,
                place,
                asked,
                about,
                pictures,
                **there.told(asked),
                **({"files": texts} if texts else {}),
            )
        done, new = _do(there, store, place, answer.actions)
        if new is not None:
            later = new
        elif later is None and place.hosted and _missing(place):
            later = there.follow(place)
    slow = [later] if later else []
    slow += [
        lambda one=one: _long(Spotify(), one, bool(OWN.fullmatch(link)))
        for one in answer.actions
        if one["do"] in LONG
    ]
    done += [f"Non compris : {one}" for one in answer.refused]
    return place, answer, done, slow


def _this(
    one: Any, about: int | None, number: Callable[[str], int | None] = lambda uri: None
) -> Any:
    """A button of the app names the track it shows: its number may have changed."""
    if not isinstance(one, dict):
        return one
    one = _numbered(one, number)
    if one.get("track") != "this":
        return one
    if one.get("do") == "undo":
        return {"do": "undo"}
    if about is None:
        raise TalkError("ce titre n'est plus dans la playlist")
    return {**one, "track": about}


def _numbered(one: dict[str, Any], number: Callable[[str], int | None]) -> Any:
    """The app names tracks by their address: the numbers may have changed meanwhile."""

    def of(named: Any) -> Any:
        if not isinstance(named, str) or named == "this":
            return named
        found = number(named)
        if found is None:
            raise TalkError("la playlist a changé entre-temps : ouvrez-la de nouveau")
        return found

    given = {k: of(one[k]) for k in ("track", "after") if k in one}
    if one.get("do") == "order" and isinstance(one.get("tracks"), list):
        given["tracks"] = [of(named) for named in one["tracks"]]
    return {**one, **given}


def _missing(place: Place) -> bool:
    """Whether the program was written before it told the reasons."""
    return any("about" not in track for track in place.tracks)


def _do(
    there: Where, store: RadioStore, place: Place, actions: list[Action]
) -> tuple[list[str], Later | None]:
    """Do what is quick. Return a line for each, and how to make the voices missed."""
    now, done = int(time.time()), []
    judged = learned = noted = False
    gone: list[Remark] = []
    host: bool | None = None
    again: dict[tuple[str, str], Fix] = {}
    for one in actions:
        number = one.get("track")
        what = place.found[number - 1] if number else None
        title = f"« {what.title} »" if what else ""
        match one["do"]:
            case "like" | "ban" as opinion if what and number:
                track = place.tracks[number - 1]["id"]
                store.say(now, track, what.artists[0][1], what.title, opinion)
                done.append(
                    f"{'Aimé' if opinion == 'like' else 'Plus jamais'} : {title}"
                )
            case "unlike" if what and number:
                track = place.tracks[number - 1]["id"]
                store.say(now, track, what.artists[0][1], what.title, "none")
                done.append(f"Avis retiré : {title}")
            case "note" if what and number:
                track, who = place.tracks[number - 1]["id"], what.artists[0][1]
                keep(store, Known(track, who, what.title, what.album), one["text"])
                noted = True
                done.append(f"Noté sur {title}")
            case "erase":
                taken = store.unremark(now, one["note"])
                gone += [taken] if taken else []
                done.append(f"Note retirée : {taken.title}" if taken else "Rien à ôter")
            case "judge":
                pair = place.pair(number) if number else ("", "")
                track = place.tracks[number - 1] if number else {}
                why = (track.get("kind") or "", track.get("why") or "")
                said = (one["verdict"], one["note"])
                store.judge(now, Verdict(place.address, *pair, *why, *said))
                judged = judged or bool(number and one["verdict"] != "good")
                subject = f"le passage vers {title}" if number else "l'ensemble"
                fair = {"good": "est validé", "bad": "est rejeté"}
                said_ = fair.get(one["verdict"], "n'est plus jugé")
                done.append(f"Noté, {subject} {said_}")
            case "advise":
                until = now + one["days"] * 86_400 if one["days"] else None
                store.advise(Advice(one["kind"], one["name"], one["says"], until, now))
                word = {"more": "Plus de", "less": "Moins de", "never": "Plus jamais"}
                during = f" pendant {one['days']} jours" if one["days"] else ""
                done.append(f"{word[one['says']]} : {one['name']}{during}")
            case "host":
                store.advise(Advice("host", one["text"], "so", None, now))
                done.append(f"Consigne pour l'animateur : {one['text']}")
            case "know":
                fact = store.learn(now, one["kind"], one["names"], one["text"])
                learned = True
                done.append(f"Retenu : {_french(fact)}")
            case "forget":
                fact = store.unlearn(now, one["fact"])
                learned = learned or fact is not None
                done.append(f"Oublié : {_french(fact)}" if fact else "Rien à oublier")
            case "retell" if number:
                again[place.pair(number)] = Fix(one["why"], one["text"])
                spoken = place.tracks[number - 1].get("voice")
                done.append(
                    f"Le passage vers {title} va être redit"
                    if spoken or one["why"] or one["text"]
                    else f"Un commentaire arrive pour {title}"
                )
            case "speak" | "silence" as asked_:
                host = asked_ == "speak"
                done.append(
                    "Interventions en préparation"
                    if host
                    else "Plus d'intervention dans cette playlist"
                )
            case "set":
                asked = {k: v for k, v in one.items() if k != "do"}
                try:
                    Settings().change(asked)
                    done += [f"Réglé, {_SET[k]} : {v}" for k, v in asked.items()]
                except ValueError as error:
                    done.append(f"Pas réglé : {error}")
            case "queue":
                same = there.find(one["artist"], one["title"])
                if same is None:
                    done.append(f"Introuvable : {one['title']}, {one['artist']}")
                    continue
                try:
                    there.queue(same.uri)
                    done.append(f"Juste après : « {same.title} »")
                except SpotifyError as error:
                    done.append(f"Pas mis à la suite, « {same.title} » : {error}")
    if noted or gone:
        _write_notes(gone)
    changes = [one for one in actions if one["do"] in CHANGES]
    if changes:
        told = _change(there, store, place, changes)
        done += told
        if told and (place.hosted or host or again):
            return done, there.follow(there.again(place), again, host)
    if host is not None or again or (judged or learned) and place.hosted:
        return done, there.follow(place, again, host)
    return done, None


def _write_notes(gone: Sequence[Remark]) -> None:
    """Meanwhile: the library has to be read, and nobody waits for it."""

    def work() -> None:
        try:
            for line in write(gone):
                click.echo(f"Not in the notes, {line}", err=True)
        except Exception as error:  # noqa: BLE001 - it is kept, and goes with the next one
            click.echo(f"Not in the notes: {type(error).__name__}: {error}", err=True)

    threading.Thread(target=work, name="notes").start()


_SET = {
    "every": "titres entre deux interventions",
    "length": "longueur",
    "tone": "ton",
    "voice": "voix",
    "name": "nom",
    "language": "langue",
}


def _french(fact: Fact) -> str:
    match fact.kind, fact.names:
        case "same", names:
            return f"{', '.join(names[:-1])} et {names[-1]} ne font qu'un"
        case "genres", [one, *genres]:
            return f"{one}, c'est : {', '.join(genres)}"
        case "member_of", [one, other]:
            return f"{one} a fait partie de {other}"
        case "influenced_by", [one, other]:
            return f"{other} a influencé {one}"
        case "taught_by", [one, other]:
            return f"{other} a été le professeur de {one}"
    return f"{', '.join(fact.names)} : {fact.text}" if fact.names else fact.text


def _change(
    there: Where, store: RadioStore, place: Place, changes: list[Action]
) -> list[str]:
    """Change the playlist, and `place` with it."""
    old, done = place.uris, []
    names = {one.uri: one.title for one in place.found}

    def search(artist: str, title: str) -> str | None:
        same = there.find(artist, title)
        if same is None:
            done.append(f"Introuvable : {title}, {artist}")
            return None
        names[same.uri] = same.title
        if same.uri in old:
            done.append(f"Déjà là : « {same.title} »")
        return same.uri

    undone = any(one["do"] == "undo" for one in changes)
    if undone:
        wanted = store.before(place.address)
        if wanted is None:
            return ["Rien à annuler dans cette playlist"]
    else:
        wanted = edited(old, changes, search)
        kinds = [one["do"] for one in changes]
        missing = sum(one.startswith("Introuvable") for one in done)
        if "remove" in kinds and 0 < kinds.count("add") == missing:
            done.append("Rien n'est retiré, faute de remplaçant")
    if not wanted:
        return [*done, "La playlist serait vide : rien n'est changé"]
    if wanted == old:
        return done
    done += _put(there, store, place, wanted, names)
    if undone:
        return ["Playlist remise comme avant"]
    if any(one["do"] in ("move", "order") for one in changes):
        done.append("Ordre changé")
    return done


def _put(
    there: Where,
    store: RadioStore,
    place: Place,
    wanted: list[str],
    names: dict[str, str],
    name: str = "",
) -> list[str]:
    """Give the playlist these tracks, and tell those that came and went."""
    old = place.uris
    playing = place.uris[place.now - 1] if place.now else ""
    if wanted != old:
        store.changed(int(time.time()), place.address, old)
    there.put(place, wanted, name)
    now = set(place.uris)
    names = {one.uri: one.title for one in place.found} | names
    done = [f"Retiré : « {names[u]} »" for u in old if u not in now]
    done += [f"Ajouté : « {names[u]} »" for u in place.uris if u not in set(old)]
    place.now = place.uris.index(playing) + 1 if playing in now else None
    if playing and playing not in now:
        with suppress(SpotifyError):
            there.skip()
    return done


def rewrite(
    store: RadioStore, link: str, was: list[str], wanted: list[str], name: str = ""
) -> tuple[list[str], Later | None]:
    """Give a playlist the tracks that were chosen by hand, from what it was then."""
    there = where(store, link)
    with _in_turn():
        place = there.look(link)
        if place.uris != was:
            raise TalkError("la playlist a changé entre-temps : ouvrez-la de nouveau")
        if not wanted:
            raise TalkError("une playlist garde au moins un titre")
        name = "" if name == place.name else name
        if wanted == was and not name:
            return [], None
        names = {one.uri: one.title for one in place.found}
        done = _put(there, store, place, wanted, names, name)
        kept = [uri for uri in was if uri in set(wanted)]
        if kept != [uri for uri in wanted if uri in set(was)]:
            done.append("Ordre changé")
        if name:
            done.append(f"Nom changé : « {name} »")
        return done, there.follow(there.again(place)) if place.hosted else None


def given(files: Sequence[Any]) -> tuple[list[dict[str, str]], list[bytes]]:
    """The texts, and the pictures that are ones. Raises TalkError."""
    texts, pictures = [], []
    if len(files) > FILES:
        raise TalkError(f"{FILES} files at most")
    for one in files:
        if not isinstance(one, dict):
            raise TalkError("not a file")
        if "text" in one:
            text = str(one["text"])[:TEXT]
            texts.append({"name": str(one.get("name") or "")[:100], "text": text})
            continue
        try:
            picture = base64.b64decode(str(one.get("picture") or ""), validate=True)
        except (binascii.Error, ValueError) as error:
            raise TalkError("not a picture") from error
        if not picture.startswith(b"\xff\xd8\xff") or len(picture) > PICTURE:
            raise TalkError("not a JPEG picture, or too large")
        pictures.append(picture)
    return texts, pictures


def _long(spotify: Spotify, one: Action, own: bool = False) -> list[str]:
    """What takes some minutes: another playlist, and its host."""
    if one["do"] == "make":
        discover = 25 if one["discover"] is None else one["discover"]
        _run(
            radio_commands.radio_spotify,
            tracks=one["tracks"],
            discover=discover,
            new=False,
            host=True,
            every=every(),
            start=one["from"],
            genre=one["genre"],
            mood=one["mood"],
            explore=40,
            surprise=20,
            longest=15,
            seed=None,
        )
        return ["La radio est refaite, avec son animateur"]
    if one["do"] == "albums":
        from .radio_albums import by_talk  # it is made of what is here

        return by_talk(one, own)
    uris, missing = [], []
    for track in one["tracks"]:
        same = find(spotify, track["artist"], track["title"])
        if same is None:
            missing.append(f"Introuvable : {track['title']}, {track['artist']}")
        elif same.uri not in uris:
            uris.append(same.uri)
    if not uris:
        raise TalkError("aucun de ces titres n'est sur Spotify")
    address = spotify.create(one["name"], uris)
    made = [f"Playlist créée, « {one['name']} », {len(uris)} titres : {address}"]
    with RadioStore() as store:
        store.attend(int(time.time()), address, "awaited")
    bring(address, one["name"])
    with RadioStore() as store:
        if trouble := store.presence()[address][1]:
            made.append(f"Interventions incomplètes : {trouble}")
    return made + missing


def _run(command: click.Command, **options: Any) -> None:
    assert command.callback is not None
    # What it prints on the way is not the answer of this one.
    with redirect_stdout(sys.stderr):
        command.callback(as_json=False, **options)


ERRORS = (TalkError, SpotifyError, HostError, OpenRouterError)


def hold(
    number: int,
    asked: str,
    link: str,
    uri: str,
    actions: list[Any] | None,
    files: Sequence[Any] = (),
) -> list[Later]:
    """Answer a talk of the store, and return what remains to do."""
    with RadioStore() as store:
        try:
            place, answer, done, slow = discuss(store, asked, link, uri, actions, files)
        except Exception as error:  # the app waits for an answer, whatever happened
            store.answer(number, "failed", "", [_plain(error)], link)
            if not isinstance(error, (*ERRORS, click.ClickException)):
                raise
            return []
        long = any(one["do"] in LONG for one in answer.actions)
        state = "working" if long else "done"
        store.answer(number, state, answer.text, done, place.address)
    if not long:
        return slow

    def finish() -> list[str]:
        lines, state = list(done), "done"
        try:
            for one in slow:
                lines += one()
        except Exception as error:
            lines, state = [*lines, _plain(error)], "failed"
            if not isinstance(error, (*ERRORS, click.ClickException)):
                raise
        finally:
            with RadioStore() as own:
                own.answer(number, state, answer.text, lines, place.address)
        return lines

    return [finish]


def _plain(error: Exception) -> str:
    said = error.message if isinstance(error, click.ClickException) else str(error)
    return f"Cela n'a pas marché : {said or type(error).__name__}"


def _watched(pool: ThreadPoolExecutor, work: Callable[..., Any], *given: Any) -> None:
    """Do it in its turn, and tell the journal what goes wrong."""

    def report(done: Future[Any]) -> None:
        if error := done.exception():
            click.echo(f"after a talk: {type(error).__name__}: {error}", err=True)

    pool.submit(work, *given).add_done_callback(report)


class Desk:
    """Takes what the app says, and answers later. The long work waits for nobody."""

    def __init__(self) -> None:
        self.quick, self.slow = ThreadPoolExecutor(1), ThreadPoolExecutor(1)

    def talk(
        self,
        text: str,
        link: str,
        uri: str,
        actions: list[dict[str, Any]] | None,
        files: Sequence[Any] = (),
    ) -> int:
        texts, pictures = given(files)
        if OWN.fullmatch(link):
            local = radio_commands._local(ConfigManager())
            item = local.find(uri) if local and uri else None
            about = item.name.partition(" - ")[2] if item else ""
        else:
            titles = {t["uri"]: t["title"] for t in _program()["tracks"]}
            about = titles.get(uri, "")
        joined = [one["name"] or "Texte" for one in texts] + ["Photo"] * len(pictures)
        shown = "\n".join([text, *(f"+ {name}" for name in joined)])
        with RadioStore() as store:
            number = store.ask(int(time.time()), link, about, shown)
        _watched(self.quick, self._hold, number, text, link, uri, actions, files)
        return number

    def resume(self) -> None:
        """Go on with what the host had to say when the service was stopped."""
        with RadioStore() as store:
            left = [
                k for k, (state, _) in store.presence().items() if state == "awaited"
            ]
        for playlist in left:
            _watched(self.slow, bring, playlist)

    def _hold(self, number: int, *said: Any) -> None:
        for one in hold(number, *said):
            _watched(self.slow, one)

    @staticmethod
    def talks() -> list[dict[str, Any]]:
        with RadioStore() as store:
            return [_shown(one) for one in store.talks(30)]


def _program() -> dict[str, Any]:
    return live.read(live.default_folder())


def _shown(one: Any) -> dict[str, Any]:
    said = one._asdict()
    if one.asked.lstrip()[:1] in ("[", "{"):  # the actions of an agent, not words
        said["asked"] = "Demandé par un agent"
    if one.state in ("waiting", "working") and time.time() - one.at > LOST:
        said |= {"state": "failed", "done": [*one.done, "Resté sans réponse"]}
    return said


_playlist = click.option(
    "--playlist",
    "link",
    default="",
    help="Its link on Spotify, or its ID in the app for your files. "
    "Else the one that plays, or the last one presented.",
)


@radio.command("show")
@click.argument("link", default="")
@_json
def radio_show(link: str, as_json: bool) -> None:
    """Show a playlist as it is on Spotify, and why each track follows the one before."""
    with _clear_errors(), RadioStore() as store:
        place = where(store, link).look(link)
        tracks = facts(place, store)
        if as_json:
            said = {
                "name": place.name,
                "playlist": place.address,
                "playing": place.now,
                "host": any(t.get("voice") for t in place.tracks),
                "tracks": tracks,
            }
            click.echo(json.dumps(said, ensure_ascii=False))
            return
    click.echo(f"{place.name}: {place.address}")
    for one in tracks:
        mark = ">" if one["number"] == place.now else " "
        click.echo(f"{mark}{one['number']:3} {one['title']} – {one['artist']}")
        judged = {"good": " (judged good)", "bad": " (judged bad)"}
        if one["why"]:
            click.echo(f"      {one['why']}{judged.get(one['verdict'], '')}")


@radio.command("talk")
@click.argument("text")
@_playlist
@click.option("--track", "uri", default="", help="Its Spotify address: about this one.")
@_json
def radio_talk(text: str, link: str, uri: str, as_json: bool) -> None:
    """Say anything about a playlist: change it, question it, ask for something else.

    `do` with "undo" puts a playlist back as before its last change.
    """
    if not text.strip():
        raise click.ClickException("TEXT is empty.")
    _speak(text, link, uri, None, as_json)


@radio.command("do")
@click.argument("actions")
@_playlist
@_json
def radio_do(actions: str, link: str, as_json: bool) -> None:
    """Do ACTIONS on a playlist, given as JSON: [{"do": "remove", "track": 3}].

    \b
    Track numbers are those of `linernodes radio show`.
    remove, like, ban, unlike: track    move: track, after    add: artist, title, after
    note: track, text (what the owner says of it)    erase: note
    albums: name, albums (each with artist and title), else count, from, genre, mood
    order: tracks (all the numbers)    undo    queue: artist, title
    judge: verdict (good, bad, none), track, note; without track, the whole playlist
    advise: says (more, less, never), kind (artist, album, genre), name, days
    host: text    set: every, length, tone, voice, name, language
    know: kind (same, member_of, influenced_by, taught_by, genres, note), names, text
    forget: fact    retell: track, why (the true link), text (what to tell)
    make: from, genre, mood, tracks, discover
    create: name, tracks (each with artist and title)
    """
    try:
        asked = json.loads(actions)
    except ValueError as error:
        raise click.ClickException(f"ACTIONS is not JSON: {error}") from error
    _speak(actions, link, "", asked if isinstance(asked, list) else [asked], as_json)


def _speak(
    text: str, link: str, uri: str, actions: list[Any] | None, as_json: bool
) -> None:
    with _clear_errors():
        with RadioStore() as store:
            number = store.ask(int(time.time()), link, "", text)
        # What a command prints on the way is not the answer.
        slow = hold(number, text, link, uri, actions)
        if not as_json:
            _tell(number)
        for one in slow:
            one()
        from .radio_maker import finish  # it is made of this file

        finish()
        with RadioStore() as store:
            last = next(t for t in store.talks(50) if t.number == number)
        if as_json:
            click.echo(json.dumps(last._asdict(), ensure_ascii=False))
        elif len(last.done) and slow and last.state != "done":
            _tell(number)
        if last.state == "failed":
            raise SystemExit(1)


def _tell(number: int) -> None:
    with RadioStore() as store:
        one = next(t for t in store.talks(50) if t.number == number)
    for line in (one.answer, *(f"- {line}" for line in one.done)):
        if line:
            click.echo(line)
