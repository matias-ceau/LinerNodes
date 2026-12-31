"""The owner's Spotify account: one playlist to write, their likes to read."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from ..backend.database.database import default_db_path
from ..text import normalize_name

ACCOUNTS, API = "accounts.spotify.com", "api.spotify.com"
RETURN_TO = "http://127.0.0.1:8888/callback"  # as registered for the owner's app
SCOPES = "playlist-modify-private playlist-modify-public user-read-playback-state user-modify-playback-state user-library-read"
NAME = "LinerNodes radio"
ABOUT = "Written by the radio of LinerNodes, replaced each time."
AT_ONCE = 100  # tracks Spotify takes in one request
LIKES = 1000
LOG_IN = "run `linernodes radio login`"

_PLAYLIST = re.compile(
    r"(?:https://open\.spotify\.com/(?:intl-\w+/)?playlist/|spotify:playlist:)?(\w{22})(?:\?.*)?"
)

Send = Callable[[str, str, str, dict[str, str], bytes | None], tuple[int, bytes]]


@dataclass(frozen=True)
class Found:
    """A track, as the search of Spotify gives it."""

    uri: str
    title: str
    artists: tuple[tuple[str, str], ...]  # Spotify ID and name, the main one first
    album: str
    year: int | None
    seconds: int


class SpotifyError(RuntimeError):
    """Spotify refused, or cannot be reached."""


def _send(
    host: str, method: str, path: str, headers: dict[str, str], body: bytes | None
) -> tuple[int, bytes]:
    connection = http.client.HTTPSConnection(host, timeout=30)
    try:
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        return response.status, response.read()
    except (OSError, http.client.HTTPException) as error:
        raise SpotifyError(f"{host} cannot be reached: {error}") from error
    finally:
        connection.close()


class Spotify:
    def __init__(self, path: Path | None = None, send: Send = _send) -> None:
        self.path = path or default_db_path().with_name("spotify.json")
        self.send = send
        try:
            self.kept: dict[str, Any] = json.loads(self.path.read_text())
        except FileNotFoundError:
            self.kept = {}

    def _keep(self, **values: Any) -> None:
        self.kept = {k: v for k, v in (self.kept | values).items() if v is not None}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_name(f".{self.path.name}.new")
        new.unlink(missing_ok=True)
        # Never readable by others, not even for a moment.
        with os.fdopen(
            os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
        ) as f:
            json.dump(self.kept, f)
        new.replace(self.path)

    # --- Access

    def ask(self, client_id: str | None) -> str:
        """The address where the owner gives access."""
        client_id = client_id or self.kept.get("client_id")
        if not client_id:
            raise SpotifyError(
                "give the client ID of your Spotify app: --client-id (it is on "
                f"https://developer.spotify.com/dashboard; its redirect URI is {RETURN_TO})"
            )
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
        self._keep(client_id=client_id, verifier=verifier, state=state)
        digest = hashlib.sha256(verifier.encode()).digest()
        query = {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": RETURN_TO,
            "scope": SCOPES,
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        }
        return f"https://{ACCOUNTS}/authorize?{urlencode(query)}"

    def answer(self, address: str) -> None:
        """Take the address the browser ended on, once access was given."""
        said = parse_qs(urlsplit(address.strip()).query)
        if "error" in said:
            raise SpotifyError(f"access was not given: {said['error'][0]}")
        if "code" not in said or not self.kept.get("verifier"):
            raise SpotifyError(f"this is not the address of an answer: {LOG_IN} again")
        if said.get("state") != [self.kept["state"]]:
            raise SpotifyError(f"this answers another request: {LOG_IN} again")
        self._renew(
            grant_type="authorization_code",
            code=said["code"][0],
            redirect_uri=RETURN_TO,
            code_verifier=self.kept["verifier"],
        )

    def _renew(self, **form: str) -> None:
        body = urlencode(form | {"client_id": self.kept["client_id"]}).encode()
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        status, answer = self.send(ACCOUNTS, "POST", "/api/token", headers, body)
        said = _json(answer)
        if status != 200:
            error = said.get("error_description") or said.get("error") or status
            again = f": {LOG_IN}" if said.get("error") == "invalid_grant" else ""
            raise SpotifyError(f"Spotify gives no access ({error}){again}")
        self._keep(
            access_token=said["access_token"],
            ends_at=time.time() + said.get("expires_in", 3600) - 60,
            refresh_token=said.get("refresh_token") or self.kept.get("refresh_token"),
            verifier=None,
            state=None,
        )

    def _call(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        if not self.kept.get("refresh_token"):
            raise SpotifyError(f"no access to Spotify yet: {LOG_IN}")
        if self.kept.get("ends_at", 0) < time.time():
            self._renew(
                grant_type="refresh_token", refresh_token=self.kept["refresh_token"]
            )
        headers = {
            "Authorization": f"Bearer {self.kept['access_token']}",
            "Content-Type": "application/json",
        }
        data = None if body is None else json.dumps(body).encode()
        status, answer = self.send(API, method, f"/v1{path}", headers, data)
        said = _json(answer)
        if status >= 300:
            error = said.get("error")
            reason = error.get("message") if isinstance(error, dict) else error
            raise SpotifyError(f"Spotify refused ({status} {reason or ''})".rstrip())
        return said

    # --- What the radio does with it

    def liked(self) -> set[str]:
        """The newest Liked Songs, as track addresses."""
        found: set[str] = set()
        for offset in range(0, LIKES, 50):
            page = self._call("GET", f"/me/tracks?limit=50&offset={offset}")
            for item in page.get("items") or ():
                track = item.get("track") or item.get("item") or {}
                found.add(track.get("uri") or "")
            if not page.get("next"):
                break
        return found - {""}

    def search(self, artist: str, title: str = "") -> list[Found]:
        """The first tracks Spotify answers for an artist, and a title."""
        words = {"track": title, "artist": artist}
        query = " ".join(
            f'{field}:"{said.replace(chr(34), " ")}"'
            for field, said in words.items()
            if said
        )
        # 10 is the most it gives at once.
        asked = urlencode({"q": query, "type": "track", "limit": 10})
        page = self._call("GET", f"/search?{asked}").get("tracks") or {}
        return [_found(item) for item in page.get("items") or () if item]

    def suggest(self, typed: str) -> list[Found]:
        """What Spotify makes of words still being typed: it forgives cut and wrong ones."""
        asked = urlencode({"q": typed, "type": "track", "limit": 10})
        page = self._call("GET", f"/search?{asked}").get("tracks") or {}
        return [_found(item) for item in page.get("items") or () if item]

    def write(self, uris: list[str], new: bool = False) -> str:
        """Put the tracks in the playlist of the radio, and nowhere else. Return its address."""
        playlist = None if new else self.kept.get("playlist")
        if not playlist:
            wanted = {"name": NAME, "description": ABOUT, "public": False}
            playlist = self._call("POST", "/me/playlists", wanted)["id"]
            self._keep(playlist=playlist)
        items = f"/playlists/{playlist}/items"
        for start in range(0, len(uris), AT_ONCE):
            method = "POST" if start else "PUT"  # the first replaces, the others add
            self._call(method, items, {"uris": uris[start : start + AT_ONCE]})
        return f"https://open.spotify.com/playlist/{playlist}"

    def create(self, name: str, uris: list[str]) -> str:
        """Make a playlist beside the others, and return its address."""
        wanted = {"name": name, "description": "Asked of LinerNodes.", "public": False}
        playlist = self._call("POST", "/me/playlists", wanted)["id"]
        for start in range(0, len(uris), AT_ONCE):
            some = {"uris": uris[start : start + AT_ONCE]}
            self._call("POST", f"/playlists/{playlist}/items", some)
        return f"https://open.spotify.com/playlist/{playlist}"

    def rename(self, address: str, name: str) -> None:
        self._call("PUT", f"/playlists/{address.rpartition('/')[2]}", {"name": name})

    def change(self, address: str, wanted: list[str]) -> None:
        """Bring a playlist to these tracks, touching only those that differ."""
        items = f"/playlists/{address.rpartition('/')[2]}/items"
        now, offset = [], 0
        while True:
            page = self._call("GET", f"{items}?limit=50&offset={offset}")
            for item in page.get("items") or ():
                one = item.get("item") or item.get("track") or {}
                if one.get("type") != "track" or not one.get("id"):
                    raise SpotifyError(
                        "this playlist holds something else than tracks of Spotify: "
                        "it can only be changed in its app"
                    )
                now.append(one["uri"])
            if not page.get("next"):
                break
            offset += 50
        gone = sorted(set(now) - set(wanted))
        for start in range(0, len(gone), AT_ONCE):
            some = [{"uri": uri} for uri in gone[start : start + AT_ONCE]]
            self._call("DELETE", items, {"items": some})
        for method, body in steps([uri for uri in now if uri in set(wanted)], wanted):
            self._call(method, items, body)

    def playing(self) -> tuple[str, str] | None:
        """The track that plays, and the address of its playlist if it has one."""
        said = self._call("GET", "/me/player/currently-playing")
        track = (said.get("item") or {}).get("uri")
        if not track or not said.get("is_playing"):
            return None
        kind, _, one = ((said.get("context") or {}).get("uri") or "").rpartition(":")
        home = f"https://open.spotify.com/playlist/{one}"
        return track, home if kind == "spotify:playlist" else ""

    def queue(self, uri: str) -> None:
        self._call("POST", f"/me/player/queue?{urlencode({'uri': uri})}")

    def play(self, address: str, uri: str) -> None:
        """Go to a track of a playlist, on the device that plays."""
        asked = _PLAYLIST.fullmatch(address)
        if not asked:
            raise SpotifyError("this is not the link of a Spotify playlist")
        where = {"context_uri": f"spotify:playlist:{asked[1]}", "offset": {"uri": uri}}
        self._call("PUT", "/me/player/play", where)

    def album(self, uri: str) -> list[Found]:
        """All the tracks of the album that a track comes from, in order."""
        one = self._call("GET", f"/tracks/{uri.rpartition(':')[2]}").get("album") or {}
        if one.get("album_type") == "compilation" or not one.get("id"):
            return []
        return self._tracks_of(one)

    def named_album(self, artist: str, title: str) -> list[Found]:
        """The tracks of an album by its names, never one of somebody else."""
        words = {"album": title, "artist": artist}
        query = " ".join(f'{k}:"{v.replace(chr(34), " ")}"' for k, v in words.items())
        asked = urlencode({"q": query, "type": "album", "limit": 10})
        page = self._call("GET", f"/search?{asked}").get("albums") or {}
        who, what = normalize_name(artist), normalize_name(title)
        near = []
        for one in filter(None, page.get("items") or ()):
            names = [normalize_name(a["name"]) for a in one.get("artists") or ()]
            same = normalize_name(one.get("name") or "")
            if who in names and same.startswith(what):
                near.append((same != what, len(same), one))
        near.sort(key=lambda found: found[:2])
        return self._tracks_of(near[0][2]) if near else []

    def _tracks_of(self, one: dict[str, Any]) -> list[Found]:
        tracks, offset = [], 0
        while True:
            path = f"/albums/{one['id']}/tracks?limit=50&offset={offset}"
            page = self._call("GET", path)
            tracks += [_found({**t, "album": one}) for t in page.get("items") or ()]
            if not page.get("next"):
                return tracks
            offset += 50

    def skip(self) -> None:
        self._call("POST", "/me/player/next")

    def playlist(self, place: str) -> tuple[str, str, list[Found]]:
        """The name, address and tracks of a playlist, from its link."""
        asked = _PLAYLIST.fullmatch(place.strip())
        if not asked:
            raise SpotifyError("this is not the link of a Spotify playlist")
        path = f"/playlists/{asked[1]}"
        name, tracks, offset = self._call("GET", path).get("name") or "", [], 0
        while True:
            page = self._call("GET", f"{path}/items?limit=50&offset={offset}")
            for item in page.get("items") or ():
                one = item.get("item") or item.get("track") or {}
                # Neither a podcast, nor a file of the owner, nor a track taken away.
                if one.get("type") == "track" and one.get("id") and one.get("artists"):
                    tracks.append(_found(one))
            if not page.get("next"):
                break
            offset += 50
        return name, f"https://open.spotify.com/playlist/{asked[1]}", tracks

    def is_public(self) -> bool:
        """Whether anyone with the link can open the playlist of the radio.

        Spotify takes `public: false` without an error, and may not follow it: seen on
        2026-12-30, at the creation as with a later change. Only its app is sure to.
        """
        return self._call("GET", f"/playlists/{self.kept['playlist']}")["public"]


def steps(now: list[str], wanted: list[str]) -> list[tuple[str, dict[str, Any]]]:
    """The requests that bring a playlist from one order to another."""
    now, made = list(now), []
    for place, uri in enumerate(wanted):
        if place < len(now) and now[place] == uri:
            continue
        if place + 1 < len(now) and now[place + 1] == uri and now[place] in wanted:
            # One track goes further: not each of the others one step up.
            to = min(wanted.index(now[place]) + 1, len(now))
            if to > place + 1:
                made.append(("PUT", _move(place, to)))
                now.insert(to - 1, now.pop(place))
        if now[place : place + 1] == [uri]:
            continue
        if uri in now[place:]:
            old = now.index(uri, place)
            made.append(("PUT", _move(old, place)))
            now.insert(place, now.pop(old))
        else:
            made.append(("POST", {"uris": [uri], "position": place}))
            now.insert(place, uri)
    return made


def _move(old: int, before: int) -> dict[str, int]:
    return {"range_start": old, "insert_before": before, "range_length": 1}


def _found(item: dict[str, Any]) -> Found:
    album = item.get("album") or {}
    year = (album.get("release_date") or "")[:4]
    return Found(
        item["uri"],
        item["name"],
        tuple((a.get("id") or "", a.get("name") or "") for a in item["artists"]),
        album.get("name") or "",
        int(year) if year.isdigit() else None,
        round(item["duration_ms"] / 1000),
    )


def _json(answer: bytes) -> dict[str, Any]:
    try:
        said = json.loads(answer) if answer else {}
    except ValueError:
        return {}
    return said if isinstance(said, dict) else {}
