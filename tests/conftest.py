"""Global test configuration for the Trafiklab integration tests.

Ensures the repository root is on sys.path so `custom_components` can be imported
in environments where pytest's rootdir isn't automatically added to sys.path.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

# Add repo root to sys.path for 'custom_components' imports
REPO_ROOT = Path(__file__).resolve().parents[1]
repo_str = str(REPO_ROOT)
if repo_str not in sys.path:
    sys.path.insert(0, repo_str)

# The Home Assistant test harness assumes Linux (as in CI). On Windows, asyncio
# needs a network socket for itself, which pytest-socket blocks (connections are
# still limited to localhost), and aiodns needs the selector event loop.
if sys.platform == "win32":
    import pytest_socket

    pytest_socket.disable_socket = lambda *args, **kwargs: None


def pytest_configure(config: pytest.Config) -> None:
    if sys.platform == "win32":
        # The Home Assistant plugin has installed its loop policy by now
        asyncio.get_event_loop_policy()._loop_factory = asyncio.SelectorEventLoop
