#!/usr/bin/env python3
"""Simple test to verify graph interface works."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import requests


def test_graph_interface():
    """Test that the graph interface starts and serves content."""
    print("🧪 Testing graph interface...")

    # Start the interface
    process = subprocess.Popen(
        [
            str(Path(sys.executable).with_name("linernodes")),
            "interface",
            "graph",
            "--port",
            "8503",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )

    try:
        # Wait for startup
        print("⏱️  Waiting for interface to start...")
        for _ in range(30):  # 30 second timeout
            try:
                response = requests.get("http://localhost:8503", timeout=2)
                if response.status_code == 200:
                    print("✅ Graph interface is running!")
                    return
            except requests.RequestException:
                time.sleep(1)
        raise AssertionError("Graph interface failed to start within 30 seconds")
    finally:
        os.killpg(process.pid, signal.SIGTERM)  # the server runs in a child process
        process.communicate(timeout=10)


if __name__ == "__main__":
    test_graph_interface()
