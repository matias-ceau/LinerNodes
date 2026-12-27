"""An HTTP client that follows the rules of the services it asks.

MusicBrainz allows one request per second and wants to know who is asking.
When a service refuses, the client waits as long as it is told, then longer each time.
"""

from __future__ import annotations

import gzip
import http.client
import json
import logging
import math
import posixpath
import re
import time
import zlib
from collections.abc import Callable
from urllib.parse import urlencode, urlsplit

logger = logging.getLogger(__name__)

# MusicBrainz refills its budget of requests at a fixed instant of each second. A new
# attempt a whole number of seconds later would fall at the same instant and be refused
# again, so each wait after a refusal is a little longer than a whole number.
SHIFT = 0.3
QUICK_ATTEMPTS = 3  # refusals answered by a short wait, before waits start doubling
LONGEST_WAIT = 60.0
IDLE = 10.0  # seconds after which the service may have closed the connection
MOVED = frozenset({301, 302, 303, 307, 308})
MOST_MOVES = 3  # redirects followed for one question
LONGEST_ASKED = 3600.0  # the longest wait a service may ask for
_SENDABLE = re.compile(r"[!-~]+")  # what a request line can carry


class ServiceError(RuntimeError):
    """The service refused, or answered something unusable."""


class ServiceBusy(ServiceError):
    """The service could not answer for now: asking later may work."""


class PoliteClient:
    def __init__(
        self,
        host: str,
        contact: str | None,
        interval: float = 1.0,
        attempts: int = 5,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        contact = (contact or "").strip()
        if not contact:
            raise ServiceError(
                f"{host} wants to know who is asking: "
                "linernodes config set services contact <address>"
            )
        if not (contact.isascii() and contact.isprintable()):
            raise ServiceError(
                f"the contact {contact!r} cannot be sent: use plain letters, on one line"
            )
        self.host = host
        self.user_agent = f"LinerNodes/1.0 ( {contact} )"
        self.interval = interval
        self.attempts = attempts
        self.requests = 0
        self._clock, self._sleep = clock, sleep
        self._last: float | None = None  # when the last request left
        self._refusals = 0  # in a row, whatever was asked
        self._hold = 0.0  # wait the last refusal imposes on the next request
        self._connection: http.client.HTTPSConnection | None = None

    def get(self, path: str) -> bytes | None:
        """Return the JSON answer as received, or None when the service knows nothing."""
        return self._ask("GET", path, None, {})

    def post(self, path: str, form: dict[str, str]) -> bytes | None:
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        return self._ask("POST", path, urlencode(form).encode(), headers)

    def close(self) -> None:
        if self._connection:
            self._connection.close()
            self._connection = None

    def _ask(
        self, method: str, path: str, body: bytes | None, headers: dict[str, str]
    ) -> bytes | None:
        problem = ""
        attempts = moves = 0
        while attempts < self.attempts:
            asked = 0.0
            try:
                status, answered, received = self._send(method, path, body, headers)
            except (OSError, http.client.HTTPException, EOFError, zlib.error) as error:
                self.close()
                problem = str(error) or type(error).__name__
            else:
                if status == 200:
                    try:
                        json.loads(received)
                    except ValueError:
                        raise ServiceError(
                            f"{self.host} answered with something that is not JSON"
                        ) from None
                    self._refusals, self._hold = 0, 0.0
                    return received
                if status == 404:
                    self._refusals, self._hold = 0, 0.0
                    return None
                moved = self._moved(answered.get("Location"), path)
                if status in MOVED and method == "GET" and moved:
                    # What was merged into something else is answered from its new address.
                    moves += 1
                    if moves > MOST_MOVES:
                        raise ServiceError(
                            f"{self.host} keeps sending the request elsewhere"
                        )
                    self._refusals, self._hold = 0, 0.0
                    path = moved
                    continue
                if status != 429 and status < 500:
                    raise ServiceError(
                        f"{self.host} refused the request: HTTP {status}"
                    )
                problem = f"HTTP {status}"
                asked = _seconds(answered.get("Retry-After"))
            attempts += 1
            self._refusals += 1
            self._last = self._clock()  # the wait counts from the refusal
            longer = 2.0 ** (self._refusals - QUICK_ATTEMPTS)
            self._hold = max(asked, min(max(1.0, longer), LONGEST_WAIT)) + SHIFT
            logger.debug("%s: %s, waiting %.1f s", self.host, problem, self._hold)
        raise ServiceBusy(f"{self.host} cannot answer for now: {problem}")

    def _moved(self, location: str | None, asked: str) -> str | None:
        """Where a redirect sends the question, when it is the same question to this service.

        Only the place changes: the new address must be beside the one asked, over
        HTTPS on this host, and it is asked with the query first sent.
        """
        if not location:
            return None
        target, before = urlsplit(location), urlsplit(asked)
        elsewhere = (target.scheme or target.netloc) and (
            target.scheme != "https" or target.netloc != self.host
        )
        if (
            elsewhere
            or not _SENDABLE.fullmatch(target.path)
            or not target.path.startswith("/")
            or posixpath.dirname(target.path) != posixpath.dirname(before.path)
        ):
            return None
        return f"{target.path}?{before.query}" if before.query else target.path

    def _send(
        self, method: str, path: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, http.client.HTTPMessage, bytes]:
        if self._last is not None:
            needed = self._hold or self.interval
            elapsed = self._clock() - self._last
            if elapsed < 0:  # the clock went backwards: no way to know, so wait in full
                self._sleep(needed)
            elif elapsed < needed:
                self._sleep(needed - elapsed)
            if self._clock() - self._last > IDLE:
                self.close()
        if self._connection is None:
            self._connection = http.client.HTTPSConnection(self.host, timeout=90)
            # Opened before the second starts: the service counts when requests arrive.
            self._connection.connect()
        self._last = self._clock()
        self.requests += 1
        sent = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            **headers,
        }
        self._connection.request(method, path, body=body, headers=sent)
        response = self._connection.getresponse()
        received = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            received = gzip.decompress(received)
        return response.status, response.headers, received


def _seconds(value: str | None) -> float:
    try:
        asked = float(value or 0)
    except ValueError:  # a date: the growing wait applies instead
        return 0.0
    # A wait that is no number, negative or endless is not obeyed.
    return min(asked, LONGEST_ASKED) if math.isfinite(asked) and asked > 0 else 0.0
