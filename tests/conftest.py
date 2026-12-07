import sys
from pathlib import Path

import pytest

from mcsm.core.command import LaunchConfig
from mcsm.core.events import EventBus
from mcsm.core.manager import ServerManager

FAKE = str(Path(__file__).parent / "fake_server.py")


@pytest.fixture
def make_manager(tmp_path):
    made = []

    def _make(mode="normal", delay=0.0, **kw):
        bus = EventBus()
        events = []
        bus.subscribe(events.append)
        m = ServerManager(
            "test",
            tmp_path,
            LaunchConfig(java_path="x"),
            bus,
            cmd_factory=lambda: [sys.executable, FAKE, mode, str(delay)],
            precheck_fn=lambda: [],
            **kw,
        )
        m.events = events
        made.append(m)
        return m

    yield _make
