"""
Shared fixtures: laptops, their remotes, slow uploads, and a private place for the log.
"""

import time
from pathlib import Path

import pytest

from safe_static_sync.backends.directory import DirectoryStore
from safe_static_sync.history import History
from tests.safe_static_sync.laptop import (
    HistoryReader,
    Laptop,
    LaptopFactory,
    SlowUploads,
)


@pytest.fixture(autouse=True)
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    Point the XDG state folder under ``tmp_path``, so no test logs to the real one.
    """
    home = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home


@pytest.fixture
def remotes(tmp_path: Path) -> Path:
    """
    Give the folder that holds the directory remotes ``x`` and ``y``.
    """
    return tmp_path / "remotes"


@pytest.fixture
def laptop(
    tmp_path: Path,
    remotes: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> LaptopFactory:
    """
    Give a factory for laptops sharing the remotes.
    """

    def make(name: str, lease: float = 900) -> Laptop:
        return Laptop(tmp_path / name, remotes, lease, (monkeypatch, capsys))

    return make


@pytest.fixture
def remote_history(remotes: Path) -> HistoryReader:
    """
    Give a reader of a remote's published history.
    """

    def read(name: str = "x") -> History:
        return History.parse((remotes / name / ".history.jsonl").read_text())

    return read


@pytest.fixture
def slow_uploads(monkeypatch: pytest.MonkeyPatch) -> SlowUploads:
    """
    Give a switch that makes every upload to a directory remote take a while.
    """

    def slow(seconds: float) -> None:
        real_upload = DirectoryStore.upload

        def upload(self: DirectoryStore, key: str, source: Path) -> None:
            time.sleep(seconds)
            real_upload(self, key, source)

        monkeypatch.setattr(DirectoryStore, "upload", upload)

    return slow
