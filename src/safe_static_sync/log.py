"""
Package configuration for stdlib-based logging.
"""

import contextlib
import logging
import logging.handlers
import os
import sys
import time
from collections.abc import Iterator
from pathlib import Path

PACKAGE_LOGGER = "safe_static_sync"
"""
The logger every module's logger descends from.
"""

CONSOLE_LOGGER = "safe_static_sync.console"
"""
The logger that carries a copy of what a command printed and what it was answered.

Its records reach the log file only: the terminal has shown them once already.
"""

MAX_LOG_BYTES = 10_000_000
"""
The size at which the log file is set aside and a fresh one started.
"""

OLD_LOGS_KEPT = 3
"""
How many set-aside log files are kept, as ``safe-static-sync.log.1`` and so on.
"""


def log_file() -> Path:
    """
    Give the path of the log file, which is under the user's XDG state folder.

    That folder is ``$XDG_STATE_HOME``, or ``~/.local/state`` when the variable is
    unset, empty or not an absolute path, as the XDG Base Directory Specification says.
    """
    named = Path(os.environ.get("XDG_STATE_HOME", ""))
    state = named if named.is_absolute() else Path.home() / ".local" / "state"
    return state / "safe-static-sync" / "safe-static-sync.log"


def _file_handler(path: Path) -> logging.Handler:
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=MAX_LOG_BYTES, backupCount=OLD_LOGS_KEPT, encoding="utf-8"
    )
    formatter = logging.Formatter(
        "%(asctime)s %(process)d %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    handler.setLevel(logging.DEBUG)
    return handler


def _stderr_handler(*, verbose: bool) -> logging.Handler:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("safe-static-sync: %(message)s"))
    handler.setLevel(logging.DEBUG if verbose else logging.WARNING)
    handler.addFilter(lambda record: record.name != CONSOLE_LOGGER)
    return handler


@contextlib.contextmanager
def configured(*, verbose: bool) -> Iterator[Path | None]:
    """
    Attach the log's handlers for the length of a ``with`` block.

    The file gets every record of this package, timestamped in UTC, and warnings from
    anything else. Stderr gets only warnings and errors.

    With ``verbose``, stderr gets everything the file does bar one kind of record: each
    line a command prints is also logged, through
    :py:data:`~safe_static_sync.log.CONSOLE_LOGGER`, so that the file reads as a full
    transcript, and repeating those on stderr would show every line twice.

    The value is the log file's path, or None when the file cannot be opened; the log
    then goes to stderr alone.
    """
    root = logging.getLogger()
    package = logging.getLogger(PACKAGE_LOGGER)
    level_before = package.level
    handlers = [_stderr_handler(verbose=verbose)]
    path: Path | None = log_file()
    unwritable: OSError | None = None
    try:
        handlers.append(_file_handler(log_file()))
    except OSError as error:
        path, unwritable = None, error
    for handler in handlers:
        root.addHandler(handler)
    package.setLevel(logging.DEBUG)
    if unwritable is not None:
        package.warning("no log file is being kept: %s", unwritable)
    try:
        yield path
    finally:
        package.setLevel(level_before)
        for handler in handlers:
            root.removeHandler(handler)
            handler.close()
