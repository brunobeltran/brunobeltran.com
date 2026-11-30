import importlib
import inspect
import pkgutil

import pytest

import safe_static_sync
from safe_static_sync import cli
from safe_static_sync.errors import SafeStaticSyncError
from safe_static_sync.log import log_file
from safe_static_sync.session import SyncError


def test_every_exception_the_package_defines_is_a_safe_static_sync_error() -> None:
    strays = [
        f"{module.__name__}.{name}"
        for info in pkgutil.walk_packages(
            safe_static_sync.__path__, safe_static_sync.__name__ + "."
        )
        for module in [importlib.import_module(info.name)]
        for name, member in inspect.getmembers(module, inspect.isclass)
        if member.__module__ == module.__name__
        and issubclass(member, Exception)
        and not issubclass(member, SafeStaticSyncError)
    ]
    assert strays == []


def test_the_command_line_reports_a_package_error_in_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(_: object) -> int:
        raise SyncError("nothing to publish")

    monkeypatch.setattr("sys.argv", ["safe-static-sync", "status"])
    monkeypatch.setattr(cli, "run", fail)
    with pytest.raises(SystemExit) as exit_:
        cli.main()
    assert exit_.value.code == 1
    assert capsys.readouterr().err == "safe-static-sync: nothing to publish\n"


def test_the_command_line_names_any_other_exception_a_bug_and_logs_its_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(_: object) -> int:
        raise KeyError("missing")

    monkeypatch.setattr("sys.argv", ["safe-static-sync", "status"])
    monkeypatch.setattr(cli, "run", fail)
    with pytest.raises(SystemExit) as exit_:
        cli.main()
    assert exit_.value.code == cli.BUG_EXIT_STATUS
    assert capsys.readouterr().err == (
        "safe-static-sync: bug: KeyError: 'missing'\n"
        f"  the traceback is in {log_file()}\n"
    )
    logged = log_file().read_text()
    assert "command: status" in logged
    assert "Traceback (most recent call last)" in logged
    assert "in fail" in logged


def test_the_command_line_leaves_an_interrupt_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def interrupt(_: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr("sys.argv", ["safe-static-sync", "status"])
    monkeypatch.setattr(cli, "run", interrupt)
    with pytest.raises(KeyboardInterrupt):
        cli.main()
