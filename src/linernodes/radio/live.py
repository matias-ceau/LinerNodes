"""What the phone needs: the host between the tracks of Spotify, and the radio's own files.

The Android app of `android/` asks here for the program and the voices, and sends back what
the owner says of a track. Only this machine is listened to: `tailscale serve`, or another
proxy, decides who else may ask.
"""

from __future__ import annotations

import fcntl
import html
import json
import re
import shutil
import subprocess
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, quote, urlsplit

from ..backend.database.database import default_db_path
from ..look import ICON, SIGN
from .chooser import Choice
from .french import french
from .local import Item, Local
from .playlist import Spoken
from .settings import NAME as HOST
from .spotify import NAME

PROGRAM, APP = "program.json", "linernodes.apk"
KEPT = "kept voices"  # those of the playlists before
PIECES = "pieces.json"  # what they were about
LARGEST = 20_000_000  # bytes of what is sent to make a playlist, with its pictures
SAYS = ("like", "ban", "none")
MARK = "X-LinerNodes"  # a page of the web cannot send it without being allowed to
_VOICE = re.compile(r"/voices/([0-9a-f]{16}\.mp3)")
_LOCAL = re.compile(r"/(sounds|covers)/([0-9a-f]{16})")
_RANGE = re.compile(r"bytes=(\d+)-(\d*)")
_HOST = re.compile(r"[\w.:-]+")

# An ID of the program and one of SAYS. Returns what follows from it, for the owner.
Say = Callable[[str, str], str | None]
# An ID, what the owner writes of it, and the number of a remark to take back. It gives a line
# for the phone, and all that is written there now.
Remarked = Callable[[str, str, int | None], dict[str, Any]]
Tell = Callable[[str], None]
# A track of the radio's own files: when it began, how many seconds of it, and if skipped.
Heard = Callable[[Item, int, int, bool], None]

# What is said to the radio: the words, the address of the playlist and of the track, and
# what a button asks for. Returns the number of the talk, answered later.
Talked = Callable[..., int]  # and the files joined, if any, as `files`


def default_folder() -> Path:
    return default_db_path().with_name("host")


def save(
    folder: Path,
    choices: Sequence[Choice],
    spoken: Mapping[int, Spoken],
    texts: Mapping[int, str],
    made_at: int,
    playlist: str = "",  # its address on Spotify
    name: str = "",
    about: Sequence[Sequence[str]] = (),  # what each track has its stories under
) -> None:
    """Write what the host says in a playlist, beside the other playlists they present.

    Without choices, the host leaves it. The voices of no playlist are put aside.
    """
    tracks: list[dict[str, Any]] = []
    for number, choice in enumerate(choices):
        track, piece = choice.track, spoken.get(number)
        before = choices[number - 1].track if number else None
        tracks.append(
            {
                "id": track.recording,
                "uri": track.uri,
                "title": track.title,
                "artist": track.artist,
                "album": track.album,
                # What is said may name the one before: it holds only after it.
                "after": before.uri if before else None,
                "after_title": before.title if before else None,
                "voice": Path(piece.file).name if piece else None,
                "text": texts.get(number),
                "playlist": playlist,
                "kind": choice.kind,
                "why": choice.why,
                "about": list(about[number]) if number < len(about) else [],
            }
        )
    with _alone(folder):
        _save(folder, tracks, made_at, playlist, name)


@contextmanager
def _alone(folder: Path) -> Iterator[None]:
    """Nobody else changes the program meanwhile: the service and a command may both."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def add_voices(
    folder: Path,
    playlist: str,
    made: Mapping[tuple[str, str | None], tuple[str, str]],
    made_at: int,
) -> None:
    """Give a voice and its text to tracks, by their address and the one before.

    Where the playlist changed again meanwhile, what is said no longer holds: left out.
    """
    with _alone(folder):
        program = _program(folder)
        for track in program["tracks"]:
            piece = made.get((track["uri"], track["after"]))
            if piece and track.get("playlist") == playlist:
                track["voice"], track["text"] = piece
        _bring_back(folder, {t["voice"] for t in program["tracks"]})
        program["made_at"] = made_at
        _write(folder, program)


def _bring_back(folder: Path, wanted: Collection[str | None]) -> None:
    for name in filter(None, wanted):
        if not (folder / "voices" / name).exists() and (folder / KEPT / name).exists():
            shutil.move(folder / KEPT / name, folder / "voices" / name)


def said_before(folder: Path) -> dict[tuple[str, str], tuple[str, str]]:
    """The voice and text of the pieces put aside, by their track and the one before."""
    try:
        kept = json.loads((folder / KEPT / PIECES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {
        (uri, after): (voice, text)
        for uri, after, voice, text in kept
        if any((folder / place / voice).exists() for place in ("voices", KEPT))
    }


def _remember(folder: Path, tracks: Collection[dict[str, Any]]) -> None:
    """Note what the pieces put aside were about, to say them again if it comes back."""
    pieces = said_before(folder)
    for one in tracks:
        if one.get("uri") and one.get("text"):
            pieces[one["uri"], one.get("after") or ""] = one["voice"], one["text"]
    (folder / KEPT).mkdir(parents=True, exist_ok=True)
    new = folder / KEPT / f".{PIECES}.new"
    rows = [[*passage, *piece] for passage, piece in pieces.items()]
    new.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    new.replace(folder / KEPT / PIECES)


def read(folder: Path) -> dict[str, Any]:
    """The program, empty before the first one."""
    try:
        program = _program(folder)
    except (OSError, ValueError):
        return {"playlists": [], "tracks": []}
    return {**program, "playlists": _playlists(program)}


def _write(folder: Path, program: dict[str, Any]) -> None:
    new = folder / f".{PROGRAM}.new"
    new.write_text(json.dumps(program, ensure_ascii=False), encoding="utf-8")
    new.replace(folder / PROGRAM)


def _save(
    folder: Path, tracks: list[dict[str, Any]], made_at: int, playlist: str, name: str
) -> None:
    said = [t for t in read(folder)["tracks"] if t.get("voice")]
    old_ones, others = _others(folder, playlist)
    playlists = [{"name": name, "address": playlist}] if tracks else []
    playlists += old_ones
    tracks += others
    program = {
        "made_at": made_at,
        "playlist": playlists[0]["address"] if playlists else "",  # the last one made
        "playlists": playlists,
        "tracks": tracks,
    }
    _write(folder, program)
    kept = {t["voice"] for t in tracks}
    if gone := [t for t in said if t["voice"] not in kept]:
        _remember(folder, gone)
    put_aside(folder / "voices", kept, folder / KEPT)
    _bring_back(folder, kept)


def put_aside(voices: Path, in_use: Collection[str | None], kept: Path) -> None:
    """Move the voices no longer in use to `kept`: they were paid for, none is deleted."""
    for old in voices.glob("*.mp3"):
        if old.name not in in_use:
            kept.mkdir(parents=True, exist_ok=True)
            shutil.move(
                old, kept / old.name
            )  # named after its text: same name, same text


class Making(Protocol):
    """What makes a playlist with the phone."""

    def suggest(self, typed: str, where: str) -> dict[str, Any]: ...
    def match(self, artist: str, title: str, where: str) -> dict[str, Any]: ...
    def opened(self, link: str) -> dict[str, Any]: ...
    def album(self, own: str, uri: str) -> dict[str, Any]: ...
    def start(self, asked: dict[str, Any]) -> str: ...
    def report(self, number: str) -> dict[str, Any] | None: ...


class Setting(Protocol):
    """What the owner sets of the host from the phone."""

    def name(self) -> str: ...
    def shown(self) -> dict[str, Any]: ...
    def change(self, asked: dict[str, Any]) -> dict[str, Any]: ...
    def sample(self, voice: str) -> str: ...
    def file(self, name: str) -> Path | None: ...


class Mapped(Protocol):
    """The graph of the library, a part at a time."""

    def around(self, identity: str) -> dict[str, Any] | None: ...
    def find(self, typed: str) -> list[dict[str, str]]: ...


class Airing(Protocol):
    """A radio that never stops."""

    def shown(self) -> dict[str, Any]: ...
    def begins(self, number: int) -> dict[str, Any]: ...


class Server(ThreadingHTTPServer):
    stations: Mapping[str, Airing] = {}  # by the name each is asked for
    note: Remarked | None = None
    play: Callable[[str, str], None] | None = (
        None  # a playlist of Spotify, from a track
    )
    maker: Making | None = None
    settings: Setting | None = None
    atlas: Mapped | None = None
    talk: Talked | None = None  # without it, nothing can be said
    talks: Callable[[], list[dict[str, Any]]] = list
    # Adds to the tracks what may be said in another order.
    dress: Callable[[Sequence[dict[str, Any]]], None] = staticmethod(
        lambda tracks: None
    )
    # Adds to them what the owner thinks and wrote of them.
    mark: Callable[[Sequence[dict[str, Any]]], None] = staticmethod(lambda tracks: None)
    # What each playlist shows of itself, by its address, or its ID for the own files.
    covers: Callable[[], Mapping[str, Mapping[str, Any]]] = dict


def server(
    folder: Path,
    port: int,
    say: Say,
    tell: Tell = lambda line: None,
    local: Local | None = None,
    heard: Heard = lambda item, at, seconds, skipped: None,
) -> Server:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            voice = _VOICE.fullmatch(self.path)
            own = _LOCAL.fullmatch(self.path)
            if self.path == "/":
                self._answer(200, "text/html; charset=utf-8", self._page())
            elif self.path == f"/{PROGRAM}":
                self._give_program()
            elif self.path == f"/{APP}":
                self._file(folder / APP, "application/vnd.android.package-archive")
            elif voice:
                file = folder / "voices" / voice[1]
                kept = folder / KEPT / voice[1]
                self._file(file if file.exists() else kept, "audio/mpeg")
            elif self.path == "/radios.json":
                known: dict[str, Any] = local.catalog() if local else {"radios": []}
                if self._server().settings:
                    known["host"] = self._host()
                covers = self._server().covers() if known["radios"] else {}
                known["radios"] = [
                    {**covers.get(one["id"], {}), **one} for one in known["radios"]
                ]
                for one in known["radios"]:
                    self._server().mark(one["items"])
                body = json.dumps(known, ensure_ascii=False).encode()
                self._answer(200, "application/json", body)
            elif self.path.removeprefix("/").removesuffix(".json") in (
                stations := self._server().stations
            ):
                self._on_air(stations.get(self.path[1:].removesuffix(".json")))
            elif self.path == "/talks.json":
                said = {
                    "talks": self._server().talks(),
                    "made_at": read(folder).get("made_at", 0),
                    "radios_at": local.changed_at() if local else 0,
                }
                body = json.dumps(said, ensure_ascii=False).encode()
                self._answer(200, "application/json", body)
            elif self.path == "/settings":
                held = self._server().settings
                self._give(held.shown() if held else None)
            elif self.path.startswith("/samples/"):
                held = self._server().settings
                file = held.file(self.path.removeprefix("/samples/")) if held else None
                self._file(file, "audio/mpeg") if file else self._answer(404)
            elif self.path.partition("?")[0] == "/graph.json":
                self._graph()
            elif self.path.startswith(
                ("/find.json?", "/make/", "/playlist.json?", "/album.json?")
            ):
                self._maker_says()
            elif own and local:
                self._own(local, *own.groups())
            else:
                self._answer(404)

        def _host(self) -> str:
            held = self._server().settings
            return held.name() if held else HOST

        def _graph(self) -> None:
            atlas = self._server().atlas
            if not atlas:
                return self._answer(404)
            said = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            if "q" in said:
                return self._give({"found": atlas.find(said["q"][:200])})
            self._give(atlas.around(said.get("around", "")))

        def _set(self, size: int) -> None:
            """A setting that changes, or a voice to hear."""
            held = self._server().settings
            if not held or not 0 < size <= 20_000:
                return self._answer(400)
            try:
                asked = json.loads(self.rfile.read(size))
                if self.path == "/sample":
                    return self._give({"file": held.sample(str(asked["voice"]))})
                self._give(held.change(dict(asked)))
            except (ValueError, KeyError, TypeError) as error:
                tell(f"not set: {error}")
                self._answer(400)
            except RuntimeError as error:  # the budget is spent, or no voice answers
                tell(f"no sample: {error}")
                self._answer(502)

        def _own(self, local: Local, what: str, identity: str) -> None:
            item = local.find(identity)
            try:
                if item and what == "sounds":
                    return self._file(*local.sound(item))
                cover = local.cover(item) if item else None
            except (OSError, subprocess.SubprocessError) as error:
                tell(f"cannot be given: {identity}: {error}")
                return self._answer(500)
            if cover:
                self._file(cover, "image/jpeg")
            else:
                self._answer(404)

        def _maker_says(self) -> None:
            maker, asked = self._server().maker, urlsplit(self.path)
            if not maker:
                return self._answer(404)
            if asked.path.startswith("/make/"):
                return self._give(maker.report(asked.path.removeprefix("/make/")))
            said = {k: v[0] for k, v in parse_qs(asked.query).items()}
            where = said.get("in", "")
            try:
                if asked.path == "/playlist.json":
                    return self._give(maker.opened(said.get("of", "")))
                if asked.path == "/album.json":
                    return self._give(
                        maker.album(said.get("own", ""), said.get("uri", ""))
                    )
                if "title" in said:
                    names = said.get("artist", ""), said["title"]
                    return self._give(maker.match(*names, where))
                self._give(maker.suggest(said.get("q", ""), where))
            except RuntimeError as error:  # Spotify does not answer
                tell(f"not found: {error}")
                self._answer(502)

        def _give(self, said: dict[str, Any] | None) -> None:
            if said is None:
                return self._answer(404)
            body = json.dumps(said, ensure_ascii=False).encode()
            self._answer(200, "application/json", body)

        def _make(self, size: int) -> None:
            maker = self._server().maker
            if not maker or not 0 < size <= LARGEST:
                return self._answer(400)
            try:
                asked = json.loads(self.rfile.read(size))
                number = maker.start(asked)
            except (ValueError, AttributeError, TypeError, RuntimeError) as error:
                tell(f"not made: {error}")
                return self._answer(400)
            self._give({"id": number})

        def _on_air(self, station: Airing | None, number: int | None = None) -> None:
            if not station:
                return self._answer(404)
            try:
                self._give(
                    station.shown() if number is None else station.begins(number)
                )
            except Exception as error:  # noqa: BLE001 - nothing to play, or no library
                tell(f"nothing on the air: {error}")
                self._answer(502)

        def _asked(self, size: int) -> None:
            """A remark on a track, a place to go to in Spotify, or a track that begins."""
            server = self._server()
            if not 0 < size <= 20_000:
                return self._answer(400)
            try:
                asked = json.loads(self.rfile.read(size))
                if self.path == "/live":
                    station = server.stations.get(str(asked.get("on") or "live"))
                    return self._on_air(station, int(asked["begins"]))
                if self.path == "/play" and server.play:
                    server.play(str(asked["playlist"]), str(asked["uri"]))
                    return self._give({})
                if self.path == "/note" and server.note:
                    text = " ".join(str(asked.get("text") or "").split())[:1000]
                    gone = asked.get("forget")
                    if not text and not isinstance(gone, int):
                        return self._answer(400)
                    item = local.find(str(asked["id"])) if local else None
                    identity = item.path if item and item.path else str(asked["id"])
                    return self._give(server.note(identity, text, gone))
            except (ValueError, TypeError, LookupError, AttributeError) as error:
                tell(f"not done, {self.path}: {error}")
                return self._answer(400)
            except RuntimeError as error:
                tell(f"not done, {self.path}: {error}")
                return self._answer(502)
            self._answer(404)

        def do_POST(self) -> None:
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            if self.path == "/make" and self.headers.get(MARK):
                return self._make(size)
            if self.path in ("/settings", "/sample") and self.headers.get(MARK):
                return self._set(size)
            if self.path in ("/live", "/note", "/play") and self.headers.get(MARK):
                return self._asked(size)
            if self.path not in (
                "/say",
                "/log",
                "/heard",
                "/talk",
            ) or not self.headers.get(MARK):
                return self._answer(404)
            if not 0 < size <= (LARGEST if self.path == "/talk" else 20_000):
                return self._answer(400)
            if self.path == "/log":  # what the app did, to find what goes wrong
                for line in self.rfile.read(size).decode(errors="replace").splitlines():
                    tell("".join(c for c in line if c.isprintable())[:300])
                return self._answer(200, "application/json", b"{}")
            if self.path == "/talk":
                return self._talk(self.rfile.read(size))
            try:
                asked = json.loads(self.rfile.read(size))
                identity = asked["id"]
                item = local.find(identity) if local else None
                if self.path == "/heard":
                    at, seconds = int(asked["at"]), int(asked["seconds"])
                    if not item or not item.path or at < 0 or seconds < 0:
                        return self._answer(400)
                    heard(item, at, seconds, asked["skipped"] is True)
                    return self._answer(200, "application/json", b"{}")
                says = asked["says"]
                if item and item.path and says in SAYS:
                    return self._give({"told": say(item.path, says) or ""})
                known = {t["id"] for t in _program(folder)["tracks"]}
            except (ValueError, LookupError, TypeError, OSError):
                return self._answer(400)
            if says not in SAYS or identity not in known:
                return self._answer(400)
            try:
                self._give({"told": say(identity, says) or ""})
            except LookupError:
                tell(f"{says} is lost: nobody knows {identity}")
                self._answer(400)

        def _give_program(self) -> None:
            """The program, its reasons in the language of the app."""
            try:
                program = _program(folder)
            except (OSError, ValueError):
                return self._answer(404)
            for track in program["tracks"]:
                track["shown"] = french(track.get("why") or "")
            self._server().dress(program["tracks"])
            self._server().mark(program["tracks"])
            program["host"] = self._host()
            covers = self._server().covers()
            program["playlists"] = [
                {**covers.get(one["address"], {}), **one} for one in _playlists(program)
            ]
            body = json.dumps(program, ensure_ascii=False).encode()
            self._answer(200, "application/json", body)

        def _server(self) -> Server:
            assert isinstance(self.server, Server)
            return self.server

        def _talk(self, said: bytes) -> None:
            talk = self._server().talk
            try:
                asked = json.loads(said)
                text = " ".join(str(asked["text"]).split())[:2000]
                where = [str(asked.get(key) or "") for key in ("playlist", "uri")]
                actions = asked.get("actions")
                files = asked.get("files") or []
                if not text and files:
                    text = "Lisez ce que je joins, et ajoutez ces titres."
                if not text or not isinstance(actions, list | None) or not talk:
                    return self._answer(400)
                if not isinstance(files, list):
                    return self._answer(400)
                more = {"files": files} if files else {}
                number = talk(text, where[0], where[1], actions, **more)
            except (ValueError, KeyError, TypeError, AttributeError, RuntimeError):
                return self._answer(400)
            body = json.dumps({"id": number}).encode()
            self._answer(200, "application/json", body)

        def _page(self) -> bytes:
            place = self.headers.get("Host") or ""
            if not _HOST.fullmatch(place):
                place = ""
            local = place.startswith(("127.0.0.1", "localhost"))
            address = f"{'http' if local else 'https'}://{place}"
            link = f"linernodes://open?server={quote(address, safe='')}"
            playlists = []
            with suppress(OSError, ValueError):
                playlists = _playlists(_program(folder))
            covers = self._server().covers() if playlists else {}
            spotify = "".join(
                f'<a class="card" href="{html.escape(one["address"])}">'
                f"{html.escape(one['name'] or 'Ouvrir')}"
                f"<small>Ouvrir dans Spotify</small>{_picture(covers.get(one['address'], {}), one['name'])}</a>"
                for one in playlists
                if one["address"]
            )
            if spotify:
                spotify = (
                    f"<h2>Dans Spotify, avec {html.escape(self._host())}</h2>{spotify}"
                )
            host = html.escape(self._host())
            page = _PAGE.format(
                app=APP, link=html.escape(link), spotify=spotify, host=host
            )
            return page.encode()

        def _file(self, path: Path, kind: str) -> None:
            """A player asks for a part of a sound, to go straight to a moment of it."""
            try:
                sound = path.open("rb")
            except FileNotFoundError:
                return self._answer(404)
            with sound:
                size = sound.seek(0, 2)
                part = _RANGE.fullmatch(self.headers.get("Range") or "")
                first = int(part[1]) if part else 0
                last = min(int(part[2]), size - 1) if part and part[2] else size - 1
                if part and (first >= size or last < first):
                    return self._answer(416)
                sound.seek(first)
                self.send_response(206 if part else 200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(last - first + 1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("X-Content-Type-Options", "nosniff")
                if part:
                    self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
                self.end_headers()
                with suppress(ConnectionError):  # the player has enough, or went on
                    if last == size - 1:
                        shutil.copyfileobj(sound, self.wfile, 1 << 18)
                    else:
                        self.wfile.write(sound.read(last - first + 1))

        def _answer(
            self, status: int, kind: str = "text/plain", body: bytes = b""
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return Server(("127.0.0.1", port), Handler)


def _playlists(program: dict[str, Any]) -> list[dict[str, str]]:
    # A program written before there could be several names one only.
    old = {"name": NAME, "address": program.get("playlist") or ""}
    return program.get("playlists", [old])


def _others(
    folder: Path, playlist: str
) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """The playlists but this one, and their tracks."""
    try:
        program = _program(folder)
    except (OSError, ValueError):
        return [], []
    alone = program.get("playlist") or ""
    tracks = [{"playlist": alone, **track} for track in program["tracks"]]
    return (
        [one for one in _playlists(program) if one["address"] != playlist],
        [track for track in tracks if track["playlist"] != playlist],
    )


def _program(folder: Path) -> dict[str, Any]:
    return json.loads((folder / PROGRAM).read_text(encoding="utf-8"))


def _picture(cover: Mapping[str, Any], name: str) -> str:
    """The picture drawn for this playlist, else a sleeve made from its name."""
    one = cover.get("picture")
    if not one:
        return _sleeve(name)
    lines = html.escape(" ".join(one["strokes"]))
    holes = "".join(f'<circle cx="{x:g}" cy="{y:g}" r="2.6"/>' for x, y in one["holes"])
    return (
        '<svg class="own" viewBox="0 0 100 100" aria-hidden="true">'
        f'<path d="{lines}"/>{holes}</svg>'
    )


def _sleeve(name: str) -> str:
    """The sleeve of a playlist: linked nodes as in the logo, in an order its name gives.

    `Sleeve.java` draws the same one in the app.
    """
    left = 7
    for byte in name.encode():
        left = (left * 31 + byte) & 0x7FFFFFFF
    nodes = [(left % 3, left // 3 % 3)]
    left //= 9
    count, left = 3 + left % 2, left // 2
    while len(nodes) < count:
        at_x, at_y = nodes[-1]
        near = [
            (x, y)
            for y in range(3)
            for x in range(3)
            if abs(x - at_x) < 2 and abs(y - at_y) < 2 and (x, y) not in nodes
        ]
        nodes.append(near[left % len(near)])
        left //= len(near)
    middle = [(min(axis) + max(axis)) / 2 for axis in zip(*nodes, strict=True)]
    places = [(50 + (x - middle[0]) * 30, 50 + (y - middle[1]) * 30) for x, y in nodes]
    line = "L".join(f"{x:g},{y:g}" for x, y in places)
    holes = "".join(f'<circle cx="{x:g}" cy="{y:g}" r="4.6"/>' for x, y in places)
    return f'<svg viewBox="0 0 100 100" aria-hidden="true"><g><path d="M{line}"/>{holes}</g></svg>'


# The colours are those of docs/identity.md.
_PAGE = """<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>LinerNodes</title>
<meta name="theme-color" content="#FFEAE1" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#08282A" media="(prefers-color-scheme: dark)">
<link rel="icon" href="ICON">
<style>
:root{{color-scheme:light dark;--paper:#FFEAE1;--card:#FFF7F3;--ink:#0C3B3D;--soft:#3D6263;
--strong:#0F4A4C;--on:#FFEAE1;--sleeve:#4A4590;--sign:#FFEAE1;--pink:#FFB59B}}
@media(prefers-color-scheme:dark){{:root{{--paper:#08282A;--card:#113A3C;--ink:#FFEAE1;
--soft:#B4CCC9;--strong:#FFEAE1;--on:#0C3B3D;--sleeve:#5D57A8}}}}
*{{box-sizing:border-box}}
body{{margin:0 auto;max-width:37rem;padding:1.5rem 1.25rem 3rem;background:var(--paper);
color:var(--ink);font:1rem/1.5 Roboto,system-ui,sans-serif}}
h1,h2,.card,.do{{font-family:"Roboto Condensed","Arial Narrow",system-ui,sans-serif;
font-stretch:condensed;font-weight:700;line-height:1.15}}
h1{{display:flex;align-items:center;gap:.6rem;margin:0;font-size:1.9rem}}
h1 svg{{width:1.9rem;fill:currentColor}}
h2{{font-size:1.25rem;margin:2rem 0 .75rem}}
.say{{background:var(--pink);color:#0C3B3D;border-radius:4px;padding:1rem;margin:1.5rem 0 0;
font:1.1rem/1.45 "Noto Serif",Georgia,serif}}
a{{color:inherit;text-decoration:none;border-radius:4px}}
a:focus-visible{{outline:3px solid var(--ink);outline-offset:3px}}
.card{{display:grid;grid-template-columns:4rem minmax(0,1fr);column-gap:.9rem;padding:.65rem;
margin:.6rem 0;background:var(--card);font-size:1.125rem;overflow-wrap:anywhere;align-items:end}}
.card svg{{grid-area:1/1/3/2;background:var(--sleeve);border-radius:50%;fill:var(--sleeve)}}
.card path{{fill:none;stroke:var(--sign);stroke-width:17;stroke-linecap:round;
stroke-linejoin:round}}.card g{{transform:scale(.84);transform-origin:center}}
.card .own path{{stroke-width:8.5}}
.card small{{align-self:start}}
small{{font:.875rem/1.5 Roboto,system-ui,sans-serif;color:var(--soft)}}
ol{{list-style:none;margin:0;padding:0}}
li{{position:relative;padding:0 0 1.5rem 2.25rem}}
li:before{{content:"";position:absolute;left:.25rem;top:.2rem;width:1.1rem;height:1.1rem;
border-radius:50%;background:radial-gradient(var(--paper) 0 .19rem,var(--ink) .22rem)}}
li:not(:last-child):after{{content:"";position:absolute;left:.72rem;top:1.3rem;bottom:-.2rem;
width:.16rem;background:var(--ink)}}
.do{{display:flex;align-items:center;justify-content:center;min-height:3.25rem;
padding:.5rem 1rem;margin-top:.75rem;font-size:1.0625rem;text-align:center;
border:.1rem solid currentColor}}
.first{{background:var(--strong);color:var(--on);border-color:var(--strong)}}
</style>
<h1><svg viewBox="0 0 48 48" aria-hidden="true"><path fill-rule="evenodd" d="SIGN"/></svg>
LinerNodes</h1>
<p class="say">Entre deux morceaux, {host} raconte ce qui les relie.</p>
{spotify}
<h2>Sur ce téléphone, la première fois</h2>
<ol><li>Installez l'app.<a class="do first" href="/{app}">Télécharger l'app</a>
<li>Reliez-la à cette radio.<a class="do" href="{link}">Ouvrir l'app</a>
<li>Dans l'app, autorisez l'accès au lecteur du téléphone. Puis lancez une playlist dans
Spotify, dans l'ordre.</ol>
<p><small>L'app joue aussi, elle-même, les radios faites de vos propres fichiers.</small></p>
""".replace("ICON", "data:image/svg+xml," + quote(ICON)).replace("SIGN", SIGN)
