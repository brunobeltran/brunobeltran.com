import logging
from pathlib import Path

import pytest

from safe_static_sync.log import CONSOLE_LOGGER, configured, log_file
from tests.safe_static_sync.laptop import LaptopFactory


def test_the_log_file_is_under_the_xdg_state_folder(state_home: Path) -> None:
    assert log_file() == state_home / "safe-static-sync" / "safe-static-sync.log"


@pytest.mark.parametrize("value", [None, "", "relative/state"])
def test_the_log_file_falls_back_to_the_home_folder(
    value: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    if value is None:
        monkeypatch.delenv("XDG_STATE_HOME")
    else:
        monkeypatch.setenv("XDG_STATE_HOME", value)
    assert log_file() == (
        tmp_path / ".local" / "state" / "safe-static-sync" / "safe-static-sync.log"
    )


def test_the_file_gets_everything_and_stderr_only_warnings(
    capsys: pytest.CaptureFixture[str],
) -> None:
    logger = logging.getLogger("safe_static_sync.somewhere")
    with configured(verbose=False) as path:
        logger.debug("a detail")
        logger.info("a step")
        logger.warning("a worry")
        logging.getLogger("elsewhere").info("a stranger's step")
        logging.getLogger("elsewhere").warning("a stranger's worry")
    assert path == log_file()
    assert capsys.readouterr().err == (
        "safe-static-sync: a worry\nsafe-static-sync: a stranger's worry\n"
    )
    logged = path.read_text()
    for message in ("DEBUG", "a detail", "a step", "a worry", "a stranger's worry"):
        assert message in logged
    assert "a stranger's step" not in logged


def test_verbose_puts_the_whole_log_on_stderr_except_the_copy_of_the_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with configured(verbose=True):
        logging.getLogger("safe_static_sync.somewhere").debug("a detail")
        logging.getLogger(CONSOLE_LOGGER).info("said: hello")
    assert capsys.readouterr().err == "safe-static-sync: a detail\n"
    assert "said: hello" in log_file().read_text()


def test_the_handlers_are_gone_once_the_block_ends() -> None:
    before = list(logging.getLogger().handlers)
    with configured(verbose=False):
        assert len(logging.getLogger().handlers) == len(before) + 2
    assert logging.getLogger().handlers == before


def test_a_log_file_that_cannot_be_opened_leaves_stderr_and_a_warning(
    state_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state_home.write_text("a file where the folder should be")
    with configured(verbose=False) as path:
        logging.getLogger("safe_static_sync.somewhere").warning("a worry")
    assert path is None
    first, second = capsys.readouterr().err.splitlines()
    assert first.startswith("safe-static-sync: no log file is being kept: ")
    assert second == "safe-static-sync: a worry"


def test_a_sync_logs_its_command_its_remote_calls_and_what_it_said(
    laptop: LaptopFactory,
) -> None:
    a = laptop("a")
    a.replace("files/cv.txt", "cv v1")
    out = a.run("sync")
    logged = log_file().read_text()
    assert "safe-static-sync:" not in out
    for message in (
        "safe_static_sync.cli: command: sync",
        "lock acquired by ",
        "INFO safe_static_sync.backends: upload files/.history/",
        "copy files/.history/",
        "DEBUG safe_static_sync.backends: download .history.jsonl",
        "published 2 new history records",
        "lock released",
        "safe_static_sync.console: said: uploaded files/.history/",
        "exit status 0",
    ):
        assert message in logged, message


def test_a_dry_run_is_logged_as_one(laptop: LaptopFactory) -> None:
    a = laptop("a")
    a.replace("files/cv.txt", "cv v1")
    a.run("sync", "--dry-run")
    logged = log_file().read_text()
    assert "dry run: no lock is taken" in logged
    assert "lock acquired" not in logged
    assert " upload " not in logged


def test_verbose_shows_the_log_while_the_command_runs(laptop: LaptopFactory) -> None:
    a = laptop("a")
    a.replace("files/cv.txt", "cv v1")
    assert "safe-static-sync: lock released" in a.run("-v", "sync")


def test_a_failure_the_user_can_act_on_is_logged_too(laptop: LaptopFactory) -> None:
    a = laptop("a")
    out = a.run("history", "files/nope.txt", expect=1)
    assert out == (
        "safe-static-sync: files/nope.txt has no version in this computer's history\n"
    )
    logged = log_file().read_text()
    assert "ERROR safe_static_sync.cli: files/nope.txt has no version" in logged
    assert "exit status 1" in logged
