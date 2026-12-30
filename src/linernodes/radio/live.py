"""What the phone needs to let the host speak between the tracks of Spotify.

The Android app of `android/` asks here for the program and the voices, and sends back what
the owner says of a track. Only this machine is listened to: `tailscale serve`, or another
proxy, decides who else may ask.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..backend.database.database import default_db_path
from .chooser import Choice
from .playlist import Spoken

PROGRAM, APP = "program.json", "linernodes.apk"
SAYS = ("like", "ban")
MARK = "X-LinerNodes"  # a page of the web cannot send it without being allowed to
_VOICE = re.compile(r"/voices/([0-9a-f]{16}\.mp3)")
_HOST = re.compile(r"[\w.:-]+")

Say = Callable[[str, str], None]  # an ID of the program, "like" or "ban"
Tell = Callable[[str], None]


def default_folder() -> Path:
    return default_db_path().with_name("host")


def save(
    folder: Path,
    choices: Sequence[Choice],
    spoken: Mapping[int, Spoken],
    texts: Mapping[int, str],
    made_at: int,
) -> None:
    """Write the program, then take away the voices of the one before."""
    tracks = []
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
            }
        )
    folder.mkdir(parents=True, exist_ok=True)
    new = folder / f".{PROGRAM}.new"
    program = {"made_at": made_at, "tracks": tracks}
    new.write_text(json.dumps(program, ensure_ascii=False), encoding="utf-8")
    new.replace(folder / PROGRAM)
    kept = {t["voice"] for t in tracks}
    for old in (folder / "voices").glob("*.mp3"):
        if old.name not in kept:
            old.unlink()


def server(
    folder: Path, port: int, say: Say, tell: Tell = lambda line: None
) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            voice = _VOICE.fullmatch(self.path)
            if self.path == "/":
                self._answer(200, "text/html; charset=utf-8", self._page())
            elif self.path == f"/{PROGRAM}":
                self._file(folder / PROGRAM, "application/json")
            elif self.path == f"/{APP}":
                self._file(folder / APP, "application/vnd.android.package-archive")
            elif voice:
                self._file(folder / "voices" / voice[1], "audio/mpeg")
            else:
                self._answer(404)

        def do_POST(self) -> None:
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            if self.path not in ("/say", "/log") or not self.headers.get(MARK):
                return self._answer(404)
            if not 0 < size <= 20_000:
                return self._answer(400)
            if self.path == "/log":  # what the app did, to find what goes wrong
                for line in self.rfile.read(size).decode(errors="replace").splitlines():
                    tell("".join(c for c in line if c.isprintable())[:300])
                return self._answer(200, "application/json", b"{}")
            try:
                asked = json.loads(self.rfile.read(size))
                identity, says = asked["id"], asked["says"]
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
            return _PAGE.format(app=APP, link=html.escape(link)).encode()

        def _file(self, path: Path, kind: str) -> None:
            try:
                self._answer(200, kind, path.read_bytes())
            except FileNotFoundError:
                self._answer(404)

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
<p>3. Dans l'app, autoriser l'accès au lecteur du téléphone, puis lancer la playlist dans
Spotify.</p>
"""
