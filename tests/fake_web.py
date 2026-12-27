"""A stand-in for `http.client.HTTPSConnection`, so that no test reaches the network."""

import http.client
import json
from collections.abc import Callable
from email.message import Message
from typing import Any

import pytest


class Reply:
    def __init__(self, status: int = 200, payload: Any = None, **headers: str) -> None:
        self.status = status
        self.headers = Message()
        for key, value in headers.items():
            self.headers[key.replace("_", "-")] = value
        self.body = (
            payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        )

    def read(self) -> bytes:
        return self.body


class FakeWeb:
    """Answers come from `answers` in order, then from `route` when it is set."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, str, bytes | None, dict[str, str]]] = []
        self.answers: list[Reply | Exception] = []
        self.route: Callable[[str, str, bytes | None], Reply | Exception] | None = None
        self.waits: list[float] = []
        self.opened = 0
        self.on_connect: Callable[[], None] | None = None

    def connection(self, host: str, timeout: float = 0) -> "FakeConnection":
        self.opened += 1
        return FakeConnection(self, host)

    @property
    def paths(self) -> list[str]:
        return [path for _, _, path, _, _ in self.requests]


class FakeConnection:
    def __init__(self, web: FakeWeb, host: str) -> None:
        self.web, self.host = web, host
        self.pending: Reply | Exception | None = None
        self.connected = False

    def request(self, method, path, body=None, headers=None):
        if not self.connected:  # as the real one does
            self.connect()
        self.web.requests.append((self.host, method, path, body, dict(headers or {})))
        if self.web.answers:
            self.pending = self.web.answers.pop(0)
        elif self.web.route:
            self.pending = self.web.route(self.host, path, body)
        else:
            raise AssertionError(f"unexpected request to {self.host}{path}")

    def getresponse(self):
        if isinstance(self.pending, Exception):
            raise self.pending
        return self.pending

    def connect(self):
        self.connected = True
        if self.web.on_connect:
            self.web.on_connect()

    def close(self):
        pass


@pytest.fixture
def web(monkeypatch):
    fake = FakeWeb()
    monkeypatch.setattr(http.client, "HTTPSConnection", fake.connection)
    return fake
