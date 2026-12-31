"""What the phone needs: the host between the tracks of Spotify, and the radio's own files.

The Android app of `android/` asks here for the program and the voices, and sends back what
the owner says of a track. Only this machine is listened to: `tailscale serve`, or another
proxy, decides who else may ask.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..backend.database.database import default_db_path
from .chooser import Choice
from .local import Item, Local
from .playlist import Spoken
from .spotify import NAME

PROGRAM, APP = "program.json", "linernodes.apk"
KEPT = "kept voices"  # those of the playlists before
SAYS = ("like", "ban")
MARK = "X-LinerNodes"  # a page of the web cannot send it without being allowed to
_VOICE = re.compile(r"/voices/([0-9a-f]{16}\.mp3)")
_LOCAL = re.compile(r"/(sounds|covers)/([0-9a-f]{16})")
_RANGE = re.compile(r"bytes=(\d+)-(\d*)")
_HOST = re.compile(r"[\w.:-]+")

Say = Callable[[str, str], None]  # an ID of the program, "like" or "ban"
Tell = Callable[[str], None]
# A track of the radio's own files: when it began, how many seconds of it, and if skipped.
Heard = Callable[[Item, int, int, bool], None]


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
                # What is said may name the one before: it holds only after it.
                "after": before.uri if before else None,
                "after_title": before.title if before else None,
                "voice": Path(piece.file).name if piece else None,
                "text": texts.get(number),
                "playlist": playlist,
            }
        )
    folder.mkdir(parents=True, exist_ok=True)
    new = folder / f".{PROGRAM}.new"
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
    new.write_text(json.dumps(program, ensure_ascii=False), encoding="utf-8")
    new.replace(folder / PROGRAM)
    kept = {t["voice"] for t in tracks}
    put_aside(folder / "voices", kept, folder / KEPT)


def put_aside(voices: Path, in_use: Collection[str | None], kept: Path) -> None:
    """Move the voices no longer in use to `kept`: they were paid for, none is deleted."""
    for old in voices.glob("*.mp3"):
        if old.name not in in_use:
            kept.mkdir(parents=True, exist_ok=True)
            shutil.move(
                old, kept / old.name
            )  # named after its text: same name, same text


def server(
    folder: Path,
    port: int,
    say: Say,
    tell: Tell = lambda line: None,
    local: Local | None = None,
    heard: Heard = lambda item, at, seconds, skipped: None,
) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            voice = _VOICE.fullmatch(self.path)
            own = _LOCAL.fullmatch(self.path)
            if self.path == "/":
                self._answer(200, "text/html; charset=utf-8", self._page())
            elif self.path == f"/{PROGRAM}":
                self._file(folder / PROGRAM, "application/json")
            elif self.path == f"/{APP}":
                self._file(folder / APP, "application/vnd.android.package-archive")
            elif voice:
                self._file(folder / "voices" / voice[1], "audio/mpeg")
            elif self.path == "/radios.json":
                known = local.catalog() if local else {"radios": []}
                body = json.dumps(known, ensure_ascii=False).encode()
                self._answer(200, "application/json", body)
            elif own and local:
                self._own(local, *own.groups())
            else:
                self._answer(404)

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

        def do_POST(self) -> None:
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            if self.path not in ("/say", "/log", "/heard") or not self.headers.get(
                MARK
            ):
                return self._answer(404)
            if not 0 < size <= 20_000:
                return self._answer(400)
            if self.path == "/log":  # what the app did, to find what goes wrong
                for line in self.rfile.read(size).decode(errors="replace").splitlines():
                    tell("".join(c for c in line if c.isprintable())[:300])
                return self._answer(200, "application/json", b"{}")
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
                    say(item.path, says)
                    return self._answer(200, "application/json", b"{}")
                known = {t["id"] for t in _program(folder)["tracks"]}
            except (ValueError, KeyError, TypeError, OSError):
                return self._answer(400)
            if says not in SAYS or identity not in known:
                return self._answer(400)
            say(identity, says)
            self._answer(200, "application/json", b"{}")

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
            spotify = "".join(
                f'<a href="{html.escape(one["address"])}">'
                f"{html.escape(one['name'] or 'Ouvrir')} (Spotify)</a>"
                for one in playlists
                if one["address"]
            )
            page = _PAGE.format(app=APP, link=html.escape(link), spotify=spotify)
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

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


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


_PAGE = """<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>LinerNodes</title>
<style>:root{{color-scheme:light dark}}body{{font:18px/1.5 system-ui;margin:2rem auto;
max-width:32rem;padding:0 1rem}}a{{display:block;padding:1rem;margin:.5rem 0 1.5rem;
border:1px solid;border-radius:.75rem;text-align:center;font-weight:600}}</style>
<h1>L'animateur de la radio</h1>
<p>1. Installer l'app sur ce téléphone.</p><a href="/{app}">Télécharger l'app</a>
<p>2. La relier à cette radio.</p><a href="{link}">Ouvrir l'app</a>
<p>3. Dans l'app, autoriser l'accès au lecteur du téléphone, puis lancer une playlist dans
Spotify, dans l'ordre.</p>{spotify}
<p>L'app joue aussi, elle-même, les radios faites de vos propres fichiers.</p>
"""
