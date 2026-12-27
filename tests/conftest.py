# Install a minimal Streamlit stub before anything else so tests can patch it
# Ensure 'src' directory is on sys.path so 'linernodes' imports resolve during pytest
# This file is intentionally minimal and safe to import in any environment.
import sys
from pathlib import Path

import tests._bootstrap_streamlit_stub  # noqa: F401

# Project root assumed two levels up from this file: /project/tests/conftest.py
root = Path(__file__).resolve().parents[1]
src = root / "src"

# Prepend to sys.path if not already present
src_str = str(src)
if src_str not in sys.path:
    sys.path.insert(0, src_str)

import socket

import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory, monkeypatch):
    """Keep every test away from the real home folder and from the network."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    for variable, folder in (
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_STATE_HOME", ".local/state"),
        ("XDG_CACHE_HOME", ".cache"),
    ):
        monkeypatch.setenv(variable, str(home / folder))

    connect = socket.socket.connect

    def local_only(self, address):
        if isinstance(address, tuple) and address[0] not in (
            "localhost",
            "127.0.0.1",
            "::1",
        ):
            raise RuntimeError(f"network access in a test: {address}")
        return connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
    return home
