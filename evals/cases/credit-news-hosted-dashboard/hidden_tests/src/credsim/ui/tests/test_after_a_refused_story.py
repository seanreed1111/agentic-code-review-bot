"""Written for this case."""

import threading
from pathlib import Path

import pytest

from credsim.ui.tests.test_dashboard import open_dashboard

Lock = threading.Lock


class ImpatientLock:
    """A lock that fails where a real one would wait for ever."""

    def __init__(self) -> None:
        self._lock = Lock()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if not blocking or timeout >= 0:
            return self._lock.acquire(blocking, timeout)
        if not self._lock.acquire(timeout=5):
            raise TimeoutError("nobody releases this lock")
        return True

    def release(self) -> None:
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_: object) -> None:
        self.release()


def test_a_refused_story_does_not_stop_the_next_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dashboard = open_dashboard(monkeypatch, tmp_path)
    with monkeypatch.context() as patched:
        patched.setattr(threading, "Lock", ImpatientLock)
        dashboard.button(key="assess").click().run()
    assert any("empty" in error.value for error in dashboard.error)
    dashboard.text_area(key="story").set_value("Brazil's real fell 20% against the dollar")
    dashboard.button(key="assess").click().run()
    assert not dashboard.exception
