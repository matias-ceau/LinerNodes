"""Make a playlist from the phone: suggest tracks, take what is said of it, and save it."""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from weakref import WeakSet

import click

from ..backend.database.database import default_db_path
from ..config.config_manager import ConfigManager
from ..radio import live, picked, settings
from ..radio.chooser import Choice
from ..radio.find import Entry, Hit, Index, matches
from ..radio.local import file_id
from ..radio.making import OWN, SPOTIFY, Piece, changed, prompt, understood
from ..radio.playlist import Spoken, write_playlist
from ..radio.shelf import Shelf, Track
from ..radio.spotify import Found, SpotifyError
from ..radio.store import RadioStore
from ..radio.talk import MOST, TalkError, checked
from ..text import normalize_name
from . import radio_commands, radio_talk
from .radio_commands import Purse, every
from .radio_files import InFiles, entries_of
from .radio_talk import ERRORS, FILES, find, given

LONGEST = 24 * 60  # minutes: a track that somebody asks for may last
KEPT = 100  # answers, and searches, that may be asked for again
FRESH = 600  # seconds a search of Spotify holds
_URI = re.compile(r"spotify:track:\w{22}")

Report = dict[str, Any]


def entries(own: Shelf, heard: Shelf | None) -> list[Entry]:
    """What the owner has, with its address on Spotify when known, then what they heard."""
    found = [_entry(track, track.path) for track in own.tracks]
    if heard is None:
        return found
    addresses: dict[str, str] = {}
    others: dict[str, Entry] = {}
    songs = {one.song for one in found}
    for track in heard.tracks:
        one = _entry(track, "")
        if one.song in songs:
            addresses.setdefault(one.song, one.uri)
        elif one.uri not in others:
            others[one.uri] = one
    found = [one._replace(uri=addresses.get(one.song, one.uri)) for one in found]
    return [*found, *others.values()]


def _entry(track: Track, path: str) -> Entry:
    return Entry(
        track.title,
        track.artist,
        track.album,
        track.year,
        track.seconds,
        path,
        track.uri,
        track.heard,
    )


def _of(found: Found) -> Entry:
    names = ", ".join(name for _, name in found.artists)
    return Entry(
        found.title,
        names,
        found.album,
        found.year,
        found.seconds,
        uri=found.uri,
    )


def identity(path: str) -> str:
    """What the phone names a file of the owner: it never sees where it is."""
    return hashlib.sha256(path.encode(errors="surrogatepass")).hexdigest()[:16]


_makers: WeakSet[Maker] = WeakSet()


def finish() -> None:
    """Wait for all that the host still records. A command that ends would cut them."""
    for one in list(_makers):
        one.finish()


class Maker:
    def __init__(self) -> None:
        _makers.add(self)
        self._index: Index | None = None
        self._own: dict[str, Entry] = {}
        self._made: object = None  # the state of the files the index was made from
        self._lock = threading.Lock()
        self._work, self._slow = ThreadPoolExecutor(2), ThreadPoolExecutor(1)
        self._reports: OrderedDict[str, Report] = OrderedDict()
        self._searched: OrderedDict[str, tuple[float, list[Entry]]] = OrderedDict()

    # --- What can be put in a playlist

    def prepare(self) -> None:
        """Read the library before it is asked for: it takes some seconds."""
        threading.Thread(target=self._read, name="maker", daemon=True).start()

    def _read(self) -> Index:
        with self._lock:
            library = default_db_path()
            changed_ = library.stat().st_mtime_ns if library.exists() else 0
            # What is heard changes at every track, and counts for little: once an hour.
            now = (changed_, time.time() // 3600)
            if self._index is None or now != self._made:
                try:
                    own: Shelf | None = radio_commands._shelf(LONGEST)
                except click.ClickException:
                    own = None  # nothing at home: Spotify remains
                try:
                    heard = radio_commands._spotify_shelf(LONGEST)
                except click.ClickException:
                    heard = None
                found = entries(own, heard) if own else []
                if not own and heard:
                    found = [_entry(track, "") for track in heard.tracks]
                self._own = {identity(e.path): e for e in found if e.path}
                self._index, self._made = Index(found), now
            return self._index

    def _known(self) -> Index | None:
        """The index if it is ready. An old one does while a new one is made."""
        if self._index is None or not self._lock.locked():
            self.prepare()
        return self._index

    def suggest(self, typed: str, where: str) -> Report:
        """Tracks for what is being typed: those that are known, or those of Spotify."""
        typed = " ".join(typed.split())[:200]
        if where == SPOTIFY:
            if len(typed) < 2:
                return {"ready": True, "tracks": []}
            hits = [
                matches(one, typed) or Hit(one, 0, []) for one in self._spotify(typed)
            ]
            # Those with every word first. Spotify forgives more, and says it better.
            hits.sort(key=lambda hit: not hit.score)
            return {"ready": True, "tracks": [_shown(h.entry, h.marks) for h in hits]}
        index = self._known()
        if index is None:
            return {"ready": False, "tracks": []}
        found = index.search(typed, 12, own=where == OWN)
        return {"ready": True, "tracks": [_shown(h.entry, h.marks) for h in found]}

    def _spotify(self, typed: str) -> list[Entry]:
        key, now = typed.casefold(), time.monotonic()
        kept = self._searched.get(key)
        if kept and now - kept[0] < FRESH:
            return kept[1]
        songs: dict[str, Entry] = {}
        for one in radio_talk.Spotify().suggest(typed):
            songs.setdefault(_of(one).song, _of(one))
        self._searched[key] = now, list(songs.values())
        while len(self._searched) > KEPT:
            self._searched.popitem(last=False)
        return self._searched[key][1]

    def match(self, artist: str, title: str, where: str) -> Report:
        """The same track in the other place, if it is there."""
        found = self._find(artist, title, where)
        return {"ready": True, "tracks": [_shown(found)] if found else []}

    def _find(self, artist: str, title: str, where: str) -> Entry | None:
        known = self._read().match(artist, title, own=where == OWN)
        if where == OWN or (known and known.uri):
            return known
        try:
            same = find(radio_talk.Spotify(), artist, title)
        except SpotifyError:
            if known is None:
                raise
            return None
        if same is None:
            return None
        # One name at a time is enough to be found, but the whole says who plays.
        return known._replace(uri=same.uri) if known else _of(same)

    # --- What takes some time

    def start(self, asked: dict[str, Any]) -> str:
        """Begin what is asked, and return the number of the report. Raises TalkError."""
        do, link = asked.get("do"), str(asked.get("playlist") or "")
        to = asked.get("to")
        if do == "change":
            to = OWN if radio_talk.OWN.fullmatch(link) else SPOTIFY
        if do == "albums" and to in (OWN, SPOTIFY):
            return self._begin(self._albums_work(asked, to))
        if do not in ("ask", "save", "change") or to not in (OWN, SPOTIFY):
            raise TalkError("not something to do")
        most = 3 * MOST if do != "change" else 10_000  # it may be a long one already
        pieces = [self._piece(one) for one in _list(asked, "tracks", most)]
        name = " ".join(str(asked.get("name") or "").split())[:100]
        work: Callable[[], Report]
        if do == "ask":
            text = " ".join(str(asked.get("text") or "").split())[:4000]
            texts, pictures = given(_list(asked, "files", FILES))
            if not text and not texts and not pictures:
                raise TalkError("nothing is said")
            before = [
                {"who": str(one.get("who"))[:10], "said": str(one.get("said"))[:1000]}
                for one in _list(asked, "before", 100)[-8:]
                if isinstance(one, dict)
            ]

            def work() -> Report:
                return self._ask(text, name, to, pieces, before, texts, pictures)
        else:
            if not name or not pieces:
                raise TalkError("a playlist has a name and tracks")
            host = asked.get("host") is True
            was = [str(one) for one in _list(asked, "was", 10_000)]

            def work() -> Report:
                if do == "change":
                    return self._change(link, name, to, pieces, was)
                return self._save(name, to, pieces, host)

        return self._begin(work)

    def _begin(self, work: Callable[[], Report]) -> str:
        number = secrets.token_hex(8)
        self._reports[number] = {"state": "working"}
        while len(self._reports) > KEPT:
            self._reports.popitem(last=False)
        self._work.submit(self._hold, number, work)
        return number

    def _albums_work(self, asked: dict[str, Any], to: str) -> Callable[[], Report]:
        from . import radio_albums  # it saves with this one

        wanted = checked({k: v for k, v in asked.items() if k != "to"}, 0)
        host = asked.get("host") is True

        def work() -> Report:
            return radio_albums.make(
                to == OWN,
                wanted["count"],
                wanted["from"],
                wanted["genre"],
                wanted["mood"],
                wanted["name"],
                host,
                wanted["albums"],
                self,
            )

        return work

    def album(self, own: str, uri: str) -> Report:
        """All the tracks of the album that a track comes from, in its order."""
        from .radio_albums import of_file

        if own:
            self._read()
            entry = self._own.get(own)
            shelf = radio_commands._shelf(LONGEST)
            track = shelf.by_path.get(entry.path) if entry else None
            found = [_entry(t, t.path) for t in of_file(shelf, track)] if track else []
        elif _URI.fullmatch(uri):
            found = [_of(one) for one in radio_talk.Spotify().album(uri)]
        else:
            found = []
        return {"ready": True, "tracks": [_shown(one) for one in found]}

    def finish(self) -> None:
        self._slow.shutdown(wait=True)

    def report(self, number: str) -> Report | None:
        return self._reports.get(number)

    def _hold(self, number: str, work: Callable[[], Report]) -> None:
        try:
            self._reports[number] = {"state": "done", **work()}
        except Exception as error:  # noqa: BLE001 - the phone waits for an answer
            self._reports[number] = {"state": "failed", "answer": _plain(error)}
            print(f"maker: {type(error).__name__}: {error}", flush=True)

    def _piece(self, one: Any) -> Piece:
        """A track the phone sends back: only what is known here is trusted."""
        if not isinstance(one, dict):
            raise TalkError("not a track")
        own, uri = str(one.get("own") or ""), str(one.get("uri") or "")
        if uri and not _URI.fullmatch(uri):
            raise TalkError("not a track of Spotify")
        if own and own not in self._own:
            self._read()
        known = self._own.get(own)
        if known:
            return Piece(known._replace(uri=uri or known.uri))
        title, artist = (str(one.get(k) or "").strip()[:300] for k in _NAMES)
        if not title:
            raise TalkError("a track has a title")
        year, seconds = (one.get(k) for k in ("year", "seconds"))
        return Piece(
            Entry(
                title,
                artist,
                str(one.get("album") or "")[:300],
                year if type(year) is int else None,
                seconds if type(seconds) is int else 0,
                uri=uri,
            )
        )

    def _ask(
        self,
        text: str,
        name: str,
        to: str,
        pieces: Sequence[Piece],
        before: Sequence[dict[str, str]],
        texts: Sequence[dict[str, str]],
        pictures: Sequence[bytes],
    ) -> Report:
        index, config = self._read(), ConfigManager()
        asked = prompt(
            text or "Ajoute ce que tu lis dans ce fichier.",
            config.get("host", "language", "French"),
            name,
            to,
            pieces,
            before,
            texts,
            len(pictures),
            settings.shown(config.config.get("host") or {})["name"],
            artists=_artists(index, to == OWN),
            at_home=_named(index, text) if to == OWN else [],
        )
        with RadioStore() as store:
            now = int(time.time())
            asked_ = Purse(store, config, name or "new").write(asked, pictures)
        made = understood(asked_, len(pieces))
        wanted = {
            (a["artist"], a["title"]): None for a in made.actions if a["do"] == "add"
        }
        with ThreadPoolExecutor(4) as pool:
            found = dict(
                zip(
                    wanted,
                    pool.map(lambda w: self._find(w[0], w[1], to), wanted),
                    strict=True,
                )
            )
        after, missing = changed(pieces, made.actions, lambda *who: found[who])
        return {
            "at": now,
            "answer": made.text,
            "name": made.name,
            "tracks": [_shown(p.entry) | {"news": p.news} for p in after],
            "missing": missing,
        }

    # --- Changing one by hand

    def opened(self, link: str) -> Report:
        """A playlist as it is now, to be changed on the phone."""
        if radio_talk.OWN.fullmatch(link):
            local = radio_commands._local(ConfigManager())
            if local is None:
                raise TalkError("no playlists of files")
            name, items = entries_of(local, link)
            self._read()
            known = {entry.path: entry for entry in self._own.values()}
            tracks = [
                known.get(one.path)
                or Entry(
                    one.name.partition(" - ")[2],
                    one.name.partition(" - ")[0],
                    "",
                    None,
                    one.seconds,
                    one.path,
                )
                for one in items
            ]
            for one in tracks:  # those that the library lost can be sent back, too
                self._own.setdefault(identity(one.path), one)
        else:
            name, _, found = radio_talk.Spotify().playlist(link)
            tracks = [_of(one) for one in found]
        return {"name": name, "tracks": [_shown(one) for one in tracks]}

    def _change(
        self, link: str, name: str, to: str, pieces: Sequence[Piece], was: list[str]
    ) -> Report:
        wanted: list[str] = []
        missing = []
        for piece in pieces:
            entry = piece.entry
            place = entry.path if to == OWN else entry.uri
            if not place:
                same = self._find(entry.artist, entry.title, to)
                place = (same.path if to == OWN else same.uri) if same else ""
            if not place:
                missing.append(f"{entry.title}, {entry.artist}")
            elif place not in wanted or was.count(place) > 1:
                wanted.append(place)
        if to == OWN:
            was = [self._own[one].path if one in self._own else "" for one in was]
        with RadioStore() as store:
            done, later = radio_talk.rewrite(store, link, was, wanted, name)
        if later:
            self._slow.submit(_told, later)
        return {"answer": "\n".join(done) or "Rien à changer", "missing": missing}

    # --- Saving

    def save(self, name: str, own: bool, pieces: Sequence[Piece], host: bool) -> Report:
        return self._save(name, OWN if own else SPOTIFY, pieces, host)

    def _save(self, name: str, to: str, pieces: Sequence[Piece], host: bool) -> Report:
        return (self._save_own if to == OWN else self._save_spotify)(name, pieces, host)

    def _save_spotify(self, name: str, pieces: Sequence[Piece], host: bool) -> Report:
        uris: list[str] = []
        missing = []
        for piece in pieces:
            entry = piece.entry
            uri = entry.uri
            if not uri:
                same = self._find(entry.artist, entry.title, SPOTIFY)
                uri = same.uri if same else ""
            if not uri:
                missing.append(f"{entry.title}, {entry.artist}")
            elif uri not in uris:
                uris.append(uri)
        if not uris:
            raise TalkError("aucun de ces titres n'est sur Spotify")
        spotify = radio_talk.Spotify()
        address = spotify.create(name, uris)

        def show() -> None:
            """In the list of the app, before the host has anything to say."""
            name_, place, found = spotify.playlist(address)
            shelf, choices = radio_commands._picked(found)
            about = radio_commands._stories_of(shelf, choices)
            folder, now = live.default_folder(), int(time.time())
            live.save(folder, choices, {}, {}, now, place, name_ or name, about)

        line = f"« {name} » est dans Spotify"
        try:
            show()
        except Exception as error:  # noqa: BLE001 - it is made: to try again would make two
            print(f"maker: {type(error).__name__}: {error}", flush=True)
            line += ", mais pas encore dans cette liste"
        if host:
            self._await(address)
            self._slow.submit(_told, lambda: radio_talk.bring(address, name))
        return {"answer": line, "missing": missing, "address": address}

    def _save_own(self, name: str, pieces: Sequence[Piece], host: bool) -> Report:
        config = ConfigManager()
        local = radio_commands._local(config)
        if local is None or not local.folder.parent.is_dir():
            raise TalkError("le dossier des playlists de Navidrome n'est pas réglé")
        file = re.sub(r"[^\w ,.-]", "_", name).strip(" .") or "playlist"
        path = local.folder / f"{file}.m3u"
        there = {one.name.casefold() for one in local.folder.glob("*.m3u")}
        if path.name.casefold() in there or path.is_symlink():
            raise TalkError(f"une playlist s'appelle déjà « {name} »")
        shelf = radio_commands._shelf(LONGEST)
        tracks, missing = [], []
        for piece in pieces:
            entry = piece.entry
            known = entry if entry.path else self._find(entry.artist, entry.title, OWN)
            track = shelf.by_path.get(known.path) if known else None
            if track is None:
                missing.append(f"{entry.title}, {entry.artist}")
            elif track not in tracks:
                tracks.append(track)
        if not tracks:
            raise TalkError("aucun de ces titres n'est chez vous")
        choices: list[Choice] = []
        for track in tracks:
            last = choices[-1].track if choices else None
            kind, why = picked.tie(shelf, last, track) if last else ("start", "")
            choices.append(Choice(track, kind, why))
        path.parent.mkdir(exist_ok=True)
        write_playlist(path, choices, shelf.music, name, local.served)

        link = file_id(path)

        def present() -> None:
            voices = path.with_name(f"{path.stem} voices")
            mine, pieces = path.read_text(encoding="utf-8"), {}
            with radio_talk.attending(link) as store:

                def ready(
                    made: Mapping[int, Spoken],
                    said: Mapping[int, str],
                    more: bool,
                    trouble: str,
                ) -> None:
                    nonlocal mine
                    pieces.update(made)
                    if not more:
                        radio_talk.attended(store, link, trouble)
                    if radio_talk.sent_away(store, link) or not path.exists():
                        return
                    with radio_talk._in_turn():
                        same = path.read_text(encoding="utf-8") == mine
                        if same:
                            music, served = shelf.music, local.served
                            write_playlist(path, choices, music, name, served, pieces)
                            mine = path.read_text(encoding="utf-8")
                    if not same:  # changed meanwhile: what still holds goes in
                        ways = {
                            n: choices[n - 1].track.path if n else "" for n in pieces
                        }
                        InFiles(store).add(
                            link,
                            {
                                (choices[n].track.path, ways[n]): one
                                for n, one in pieces.items()
                            },
                        )

                radio_commands._present(
                    shelf, choices, store, voices, name, every(), ready=ready
                )

        if host:
            self._await(link)
            self._slow.submit(_told, present)
        return {
            "answer": f"« {name} » est dans vos fichiers",
            "missing": missing,
            "id": link,
        }

    @staticmethod
    def _await(link: str) -> None:
        """Noted before it begins: a restart does not forget that the host was asked for."""
        with RadioStore() as store:
            store.attend(int(time.time()), link, "awaited")


_NAMES = ("title", "artist")


def _told(work: Callable[[], object]) -> None:
    try:
        work()
    except Exception as error:  # noqa: BLE001 - the playlist is there without its host
        print(f"maker: {type(error).__name__}: {error}", flush=True)


def _plain(error: Exception) -> str:
    if isinstance(error, (*ERRORS, click.ClickException)):
        said = error.message if isinstance(error, click.ClickException) else str(error)
        return f"Cela n'a pas marché : {said}"
    return "Cela n'a pas marché. Le journal de la radio dit pourquoi."


def _list(asked: dict[str, Any], key: str, most: int) -> list[Any]:
    found = asked.get(key) or []
    if not isinstance(found, list) or len(found) > most:
        raise TalkError(f"{key}: a list of {most} at most")
    return found


def _shown(entry: Entry, marks: Sequence[int] = ()) -> Report:
    return {
        "own": identity(entry.path) if entry.path else "",
        "uri": entry.uri,
        "song": entry.song,
        "title": entry.title,
        "artist": entry.artist,
        "album": entry.album,
        "year": entry.year,
        "seconds": entry.seconds,
        "marks": list(marks),
    }


def _artists(index: Index, own: bool) -> list[str]:
    """Those they listen to most."""
    heard: dict[str, int] = {}
    for one in index:
        if one.path or not own:
            heard[one.artist] = heard.get(one.artist, 0) + one.heard + 1
    return sorted(heard, key=lambda name: -heard[name])[:250]


def _named(index: Index, text: str) -> list[dict[str, str]]:
    """What they own by the artists, or from the albums, that they name."""
    said = " " + " ".join(normalize_name(word) for word in text.split()) + " "
    joined = said.replace(" ", "")
    found = []
    for one in index:
        names = [
            n for n in (normalize_name(one.artist), normalize_name(one.album)) if n
        ]
        # A short name may be a part of any word: it has to be a word.
        if one.path and any(
            (n in joined) if len(n) > 5 else (f" {n} " in said) for n in names
        ):
            found.append(one)
    found.sort(key=lambda one: -one.heard)
    return [
        {"title": one.title, "artist": one.artist, "album": one.album}
        for one in found[:200]
    ]
