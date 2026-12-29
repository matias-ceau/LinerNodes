"""Listening history from ListenBrainz: an export for the past, the public API for recent listens."""

import gzip
import http.client
import json
import logging
import re
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from .base import HistoryError, HistoryPage, HistorySource, Listen
from .store import HistoryStore

logger = logging.getLogger(__name__)

HOST = "api.listenbrainz.org"
PAGE_SIZE = 1000  # the maximum the API accepts
ATTEMPTS = 6
SECONDS_BETWEEN_REQUESTS = 1.0  # the limit ListenBrainz sets for each application


class ListenBrainzHistory(HistorySource):
    def __init__(self, user: str, contact: str | None = None) -> None:
        super().__init__(user)
        self._user_agent = (
            f"LinerNodes/1.0 ( {contact} )" if contact else "LinerNodes/1.0"
        )
        self._last_request = -SECONDS_BETWEEN_REQUESTS
        self._connection: http.client.HTTPSConnection | None = None

    @property
    def name(self) -> str:
        return "listenbrainz"

    def fetch(self, before: int | None) -> HistoryPage:
        query: dict[str, int] = {"count": PAGE_SIZE}
        if before is not None:
            query["max_ts"] = before
        payload = self._get(f"listens?{urlencode(query)}")
        return HistoryPage(
            listens=[_to_listen(raw) for raw in payload["listens"]],
            oldest_available=payload.get("oldest_listen_ts") or 0,
        )

    def count(self) -> int:
        return self._get("listen-count")["count"]

    def import_export(self, path: Path, store: HistoryStore) -> int:
        """Add every listen of a ListenBrainz export (ZIP) and return how many were new."""
        try:
            with zipfile.ZipFile(path) as archive:
                owner = json.loads(archive.read("user.json"))["username"]
                if owner.casefold() != self.user.casefold():
                    raise HistoryError(
                        f"{path.name} belongs to {owner!r}, not to {self.user!r}"
                    )
                before = store.count(self.account)
                store.add(self.account, _read_export(archive))
        except (zipfile.BadZipFile, KeyError, ValueError) as error:
            raise HistoryError(
                f"{path.name} is not a readable ListenBrainz export: {error}"
            ) from error
        named = re.search(
            r"_(\d{9,})\.zip$", path.name
        )  # ListenBrainz puts the export time in the name
        exported_at = int(named[1]) if named else store.latest(self.account)
        previous = store.get_state(self.account, "last_sync")
        store.set_state(self.account, last_sync=max(exported_at, previous or 0))
        return store.count(self.account) - before

    def close(self) -> None:
        if self._connection:
            self._connection.close()
            self._connection = None

    def _get(self, resource: str) -> dict[str, Any]:
        path = f"/1/user/{quote(self.user, safe='')}/{resource}"
        problem = ""
        for attempt in range(ATTEMPTS):
            wait = float(2**attempt)
            try:
                status, headers, body = self._request(path)
            except (OSError, http.client.HTTPException) as error:
                self.close()
                problem = str(error) or type(error).__name__
            else:
                reset = float(headers.get("X-RateLimit-Reset-In") or 0)
                if status == 200:
                    if headers.get("X-RateLimit-Remaining") == "0":
                        time.sleep(reset)
                    if not body.lstrip().startswith(b"{"):
                        # Seen when requests come too fast: a page meant to stop robots.
                        raise HistoryError(
                            "ListenBrainz answered with a verification page, try again later"
                        )
                    return json.loads(body)["payload"]
                if status == 404:
                    raise HistoryError(f"ListenBrainz has no user named {self.user!r}")
                if status != 429 and status < 500:
                    raise HistoryError(
                        f"ListenBrainz refused the request: HTTP {status}"
                    )
                problem = f"HTTP {status}"
                wait = max(wait, reset)
            if attempt < ATTEMPTS - 1:
                logger.info("ListenBrainz: %s, new attempt in %.0f s", problem, wait)
                time.sleep(wait)
        raise HistoryError(f"ListenBrainz cannot be reached: {problem}")

    def _request(self, path: str) -> tuple[int, http.client.HTTPMessage, bytes]:
        if self._connection is None:
            self._connection = http.client.HTTPSConnection(HOST, timeout=60)
        time.sleep(
            max(0.0, self._last_request + SECONDS_BETWEEN_REQUESTS - time.monotonic())
        )
        self._last_request = time.monotonic()
        headers = {"User-Agent": self._user_agent, "Accept-Encoding": "gzip"}
        self._connection.request("GET", path, headers=headers)
        response = self._connection.getresponse()
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return response.status, response.headers, body


def _read_export(archive: zipfile.ZipFile) -> Iterator[Listen]:
    for name in sorted(archive.namelist()):
        if name.startswith("listens/") and name.endswith(".jsonl"):
            with archive.open(name) as lines:
                for line in lines:
                    if line.strip():
                        yield _to_listen(json.loads(line))


def _to_listen(raw: dict[str, Any]) -> Listen:
    metadata = raw["track_metadata"]
    # Whatever a listen holds is kept as it came; only what can be read is read.
    recordings = (
        found.get("recording_mbid")
        for key in ("mbid_mapping", "additional_info")
        if isinstance(found := metadata.get(key), dict)
    )
    return Listen(
        listened_at=int(raw["listened_at"]),  # exports write it as a float
        recording_msid=raw["recording_msid"],
        artist=metadata.get("artist_name") or "",
        title=metadata.get("track_name") or "",
        release=metadata.get("release_name") or None,
        recording_mbid=next((x for x in recordings if x and isinstance(x, str)), None),
        raw=raw,
    )
