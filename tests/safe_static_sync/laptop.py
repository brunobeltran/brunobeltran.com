"""
A laptop driven only through the command line, which every scenario is played on.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import pytest

from safe_static_sync import cli
from safe_static_sync.history import History, Version
from safe_static_sync.identifiers import LivePath

type Context = tuple[pytest.MonkeyPatch, pytest.CaptureFixture[str]]
"""
The pytest fixtures a laptop needs in order to run the command line in-process.
"""

type SlowUploads = Callable[[float], None]
"""
Makes every upload to a directory remote take the given number of seconds.
"""

PYPROJECT = """
[tool.safe-static-sync]
base = "site"
roots = ["images", "files"]
default-remote = "x"

[tool.safe-static-sync.remotes.x]
type = "directory"
path = "{x}"
lease-seconds = {lease}

[tool.safe-static-sync.remotes.y]
type = "directory"
path = "{y}"
"""


class Laptop:
    """
    One checkout of a project that publishes to the directory remotes x and y.
    """

    def __init__(
        self, folder: Path, remotes: Path, lease: float, context: Context
    ) -> None:
        self.site = folder / "site"
        self.context = context
        for root in ("images", "files"):
            (self.site / root).mkdir(parents=True)
        (folder / "pyproject.toml").write_text(
            PYPROJECT.format(x=remotes / "x", y=remotes / "y", lease=lease)
        )

    def run(
        self, *arguments: str, expect: int = 0, answers: tuple[str, ...] = ()
    ) -> str:
        """
        Run the command line from inside the project and give everything it printed.

        ``answers`` are typed at its prompts, in order, as a person at a terminal would;
        without them the command sees no terminal. An exit status other than ``expect``
        fails the test.
        """
        monkeypatch, capsys = self.context
        typed = iter(answers)
        monkeypatch.chdir(self.site / "files")
        monkeypatch.setattr("sys.argv", ["safe-static-sync", *arguments])
        monkeypatch.setattr("sys.stdin.isatty", lambda: bool(answers))
        monkeypatch.setattr("builtins.input", lambda _: next(typed))
        with pytest.raises(SystemExit) as exit_:
            cli.main()
        captured = capsys.readouterr()
        if exit_.value.code != expect:
            pytest.fail(
                f"exit status {exit_.value.code}:\n{captured.out}{captured.err}"
            )
        return captured.out + captured.err

    def replace(self, relative: str, text: str) -> None:
        """
        Put a regular file at a live path, replacing a link instead of following it.
        """
        path = self.site / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        path.write_text(text)

    def edit_in_place(self, relative: str, text: str) -> None:
        """
        Overwrite the blob behind a live path, as a tool ignoring read-only would.
        """
        blob = (self.site / relative).resolve()
        blob.chmod(0o644)
        blob.write_text(text)

    def read(self, relative: str) -> str:
        """
        Read a live path through whatever it links to.
        """
        return (self.site / relative).read_text()

    def conflicts(self, root: str = "files") -> Path:
        """
        Give a root's conflicts folder.
        """
        return self.site / root / ".history" / "conflicts"


def published(history: History, at: LivePath) -> tuple[Version, str]:
    """
    Give a live path's current version and the sha of its bytes.

    The test fails here if the path was never published or is deleted, which spares each
    test from handling a case it has just ruled out.
    """
    version = history.head(at)
    if version is None or version.sha is None:
        pytest.fail(f"{at} has no published bytes")
    return version, version.sha


class LaptopFactory(Protocol):
    """
    Makes laptops that share the remotes; ``lease`` shortens remote x's lease.
    """

    def __call__(self, name: str, lease: float = 900) -> Laptop:
        """
        Make a laptop whose project lives in a folder of this name.
        """
        ...


class HistoryReader(Protocol):
    """
    Reads the history a directory remote has published.
    """

    def __call__(self, name: str = "x") -> History:
        """
        Read the published history of the remote with this name.
        """
        ...
