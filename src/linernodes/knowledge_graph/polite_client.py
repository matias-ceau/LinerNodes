"""An HTTP client that follows the rules of the services it asks.

MusicBrainz allows one request per second and wants to know who is asking.
When a service refuses, the client waits as long as it is told, or longer each time.
"""

from __future__ import annotations

import gzip
import http.client
import json
import logging
import time
from collections.abc import Callable
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

FIRST_WAIT = 2.0  # seconds after a refusal, doubled at each new attempt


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
        if not (contact or "").strip():
            raise ServiceError(
                f"{host} wants to know who is asking: "
                "linernodes config set services contact <address>"
            )
        self.host = host
        self.user_agent = f"LinerNodes/1.0 ( {(contact or '').strip()} )"
        self.interval = interval
        self.attempts = attempts
        self.requests = 0
        self._clock, self._sleep = clock, sleep
        self._last: float | None = None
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
        for attempt in range(self.attempts):
            wait = FIRST_WAIT * 2**attempt
            try:
                status, answered, received = self._send(method, path, body, headers)
            except (OSError, http.client.HTTPException) as error:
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
                    return received
                if status == 404:
                    return None
                if status != 429 and status < 500:
                    raise ServiceError(
                        f"{self.host} refused the request: HTTP {status}"
                    )
                problem = f"HTTP {status}"
                wait = max(wait, _seconds(answered.get("Retry-After")))
            if attempt < self.attempts - 1:
                logger.info("%s: %s, new attempt in %.0f s", self.host, problem, wait)
                self._sleep(wait)
        raise ServiceBusy(f"{self.host} cannot answer for now: {problem}")

    def _send(
        self, method: str, path: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, http.client.HTTPMessage, bytes]:
        if self._connection is None:
            self._connection = http.client.HTTPSConnection(self.host, timeout=90)
        if self._last is not None:
            elapsed = self._clock() - self._last
            if elapsed < 0:  # the clock went backwards: no way to know, so wait in full
                self._sleep(self.interval)
            elif elapsed < self.interval:
                self._sleep(self.interval - elapsed)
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
        return float(value or 0)
    except ValueError:  # a date: the doubling wait applies instead
        return 0.0
