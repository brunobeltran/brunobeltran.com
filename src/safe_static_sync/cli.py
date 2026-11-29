"""
The ``safe-static-sync`` command.

Run ``safe-static-sync --help`` for available commands, and see
:py:mod:`safe_static_sync.commands` for descriptions of what each command does.
"""

import logging
import shlex
import sys

from safe_static_sync import cli_args, log
from safe_static_sync.commands import (
    conflicts,
    history,
    merge,
    provision,
    resolve,
    scrub,
    status,
    sync,
    verify,
)
from safe_static_sync.console import Console
from safe_static_sync.errors import SafeStaticSyncError
from safe_static_sync.project import Project

logger = logging.getLogger(__name__)
console_logger = logging.getLogger(log.CONSOLE_LOGGER)

COMMAND_MODULES = (
    provision,
    status,
    sync,
    conflicts,
    resolve,
    history,
    verify,
    merge,
    scrub,
)
"""
One module per command, in the order ``--help`` lists them.

That order is setting up, then everyday use, then the rare ones.
"""

BUG_EXIT_STATUS = 70
"""
The exit status for a failure that is a bug in this package, not the user's to fix.

It is ``EX_SOFTWARE`` from BSD's ``sysexits.h``, which keeps a bug apart from status 1,
a failure the user can act on, and status 2, a command line that could not be parsed.
"""


def build_command_line() -> cli_args.CommandLine:
    """
    Assemble the command line, one subcommand per command module.

    The modules are those in :py:data:`~safe_static_sync.cli.COMMAND_MODULES`.
    """
    command_line = cli_args.CommandLine(
        "safe-static-sync",
        "Keep local folders in step with an append-only remote file store.",
    )
    for module in COMMAND_MODULES:
        module.add_parser(command_line)
    return command_line


def _say(line: str) -> None:
    print(line)
    console_logger.info("said: %s", line)


def _ask(question: str) -> str:
    answer = input(question)
    console_logger.info("asked: %s answered: %s", question, answer)
    return answer


def run(parsed: cli_args.Parsed) -> int:
    """
    Carry out one parsed command and give the process's exit status.

    The status is 1 only when the command's handler reports a problem it found, as
    ``verify`` and ``provision`` do. Every other failure is raised, for
    :py:func:`~safe_static_sync.cli.main` to report.
    """
    invocation = cli_args.Invocation(
        project=Project.load(),
        console=Console(say=_say, ask=_ask, on_terminal=sys.stdin.isatty()),
        remote_name=parsed.remote_name,
        dry_run=parsed.dry_run,
    )
    return 0 if parsed.handler(invocation, parsed.options) else 1


def main() -> None:
    """
    Run the command line, reporting any failure in a line or two.

    A :py:class:`~safe_static_sync.errors.SafeStaticSyncError` is a failure the user can
    act on: its message is printed and the exit status is 1. Any other exception is a
    bug: it is labelled as one, the exit status is
    :py:data:`~safe_static_sync.cli.BUG_EXIT_STATUS`, and its traceback is logged at
    ``DEBUG``, so it appears in the log file and under ``--verbose``, never by default.
    """
    parsed = build_command_line().parse()
    with log.configured(verbose=parsed.verbose) as log_path:
        logger.info("command: %s", shlex.join(sys.argv[1:]))
        try:
            status_code = run(parsed)
        except SafeStaticSyncError as error:
            logger.error("%s", error)
            status_code = 1
        except Exception as error:
            logger.debug("the bug's traceback", exc_info=True)
            traceback_is = f"in {log_path}" if log_path else "shown by --verbose"
            logger.critical(
                "bug: %s: %s\n  the traceback is %s",
                type(error).__name__,
                error,
                traceback_is,
            )
            status_code = BUG_EXIT_STATUS
        logger.info("exit status %d", status_code)
    sys.exit(status_code)
