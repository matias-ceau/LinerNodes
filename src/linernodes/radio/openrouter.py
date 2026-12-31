"""Text and voice from OpenRouter, paid by the call."""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

HOST = "openrouter.ai"
KEY = "OPENROUTER_API_KEY"
# When the bill of a call does not come: more than any voice of the default kind costs.
GUESS = 0.00003  # dollars for one character


class OpenRouterError(RuntimeError):
    """OpenRouter refused, or cannot be asked."""


def find_key(file: Path | None = None) -> str:
    """The key of the environment, else of a file of `NAME=value` lines."""
    key = os.environ.get(KEY, "")
    if not key and file and file.expanduser().is_file():
        found = re.search(
            rf"^\s*(?:export\s+)?{KEY}\s*=\s*(['\"]?)([^\s'\"]+)\1",
            file.expanduser().read_text(encoding="utf-8"),
            re.MULTILINE,
        )
        key = found[2] if found else ""
    if not key:
        raise OpenRouterError(
            f"no {KEY} in the environment, nor in the file named by "
            "`linernodes config set host key_file FILE`"
        )
    return key


class OpenRouter:
    def __init__(self, key: str, sleep: Callable[[float], None] = time.sleep) -> None:
        self._key, self._sleep = key, sleep

    def left(self) -> float:
        """The credit of the account, in dollars."""
        said = self._json("GET", "/api/v1/credits")["data"]
        return float(said["total_credits"]) - float(said["total_usage"])

    def write(
        self, model: str, prompt: str, pictures: Sequence[bytes] = ()
    ) -> tuple[str, float]:
        """The answer of a model that may look at JPEG pictures, and what it cost."""
        content: Any = prompt
        if pictures:
            content = [{"type": "text", "text": prompt}]
            for one in pictures:
                url = f"data:image/jpeg;base64,{base64.b64encode(one).decode()}"
                content.append({"type": "image_url", "image_url": {"url": url}})
        said = self._json(
            "POST",
            "/api/v1/chat/completions",
            {"model": model, "messages": [{"role": "user", "content": content}]},
        )
        try:
            text = said["choices"][0]["message"]["content"]
            return text or "", float((said.get("usage") or {}).get("cost") or 0)
        except (KeyError, IndexError, TypeError) as error:
            raise OpenRouterError(f"{model} answered something unexpected") from error

    def speak(self, model: str, voice: str, text: str) -> tuple[bytes, float]:
        """The text said aloud, as MP3, and what it cost."""
        sound, headers = self._send(
            "POST",
            "/api/v1/audio/speech",
            {"model": model, "voice": voice, "input": text, "response_format": "mp3"},
        )
        if not (headers.get("Content-Type") or "").startswith("audio/") or not sound:
            raise OpenRouterError(f"{model} did not answer with a sound")
        return sound, self._bill(headers.get("X-Generation-Id"), GUESS * len(text))

    def _bill(self, generation: str | None, guess: float) -> float:
        """What a call cost: known a few seconds later."""
        for _ in range(5 if generation else 0):
            self._sleep(1.5)
            try:
                said = self._json(
                    "GET", f"/api/v1/generation?id={quote(generation or '')}"
                )
                return float(said["data"]["total_cost"])
            except (OpenRouterError, KeyError, TypeError, ValueError):
                continue
        return guess

    def _json(self, method: str, path: str, body: Any = None) -> Any:
        received, _ = self._send(method, path, body)
        try:
            return json.loads(received)
        except ValueError as error:
            raise OpenRouterError(f"{HOST} answered something unreadable") from error

    def _send(
        self, method: str, path: str, body: Any = None
    ) -> tuple[bytes, http.client.HTTPMessage]:
        connection = http.client.HTTPSConnection(HOST, timeout=180)
        try:
            connection.request(
                method,
                path,
                body=None if body is None else json.dumps(body).encode(),
                headers={
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                },
            )
            response = connection.getresponse()
            received = response.read()
        except (OSError, http.client.HTTPException) as error:
            raise OpenRouterError(f"{HOST} does not answer: {error}") from error
        finally:
            connection.close()
        if response.status != 200:
            raise OpenRouterError(f"{HOST}: HTTP {response.status}{_reason(received)}")
        return received, response.headers


def _reason(received: bytes) -> str:
    try:
        return f", {str(json.loads(received)['error']['message'])[:200]}"
    except (ValueError, KeyError, TypeError):
        return ""
