"""
The argument-parsing pieces shared by the command line and its commands.

Each command module adds its own subcommand to a
:py:class:`~safe_static_sync.cli_args.CommandLine`, so everything about a command, its
options included, is in that command's module. What is the same for every command
reaches its handler as a typed :py:class:`~safe_static_sync.cli_args.Invocation`; only
the options a command defined for itself are left in the :py:class:`argparse.Namespace`
it is also given.
"""

import argparse
import dataclasses
from collections.abc import Callable, Sequence

from safe_static_sync.backends import Remote
from safe_static_sync.console import Console
from safe_static_sync.project import Project


@dataclasses.dataclass(frozen=True, kw_only=True)
class Invocation:
    """
    Everything a command is given that it did not define itself.

    ``dry_run`` is always False for a command that did not opt into ``--dry-run``.
    """

    project: Project
    console: Console
    remote_name: str | None
    dry_run: bool

    def remote(self) -> Remote:
        """
        Open the remote named with ``--remote``, or else the configured one.

        Raises
        ------
        ConfigError
            If the name is unknown, no default can be inferred, or the remote's
            settings are unusable.
        """
        return self.project.remote(self.remote_name)


type Handler = Callable[[Invocation, argparse.Namespace], bool]
"""
Define the interface that each command should implement.

All commands define their own subcommand arguments---these are stored in the
`argparse.Namespace` and returned back to that command for processing so that the logic
for defining and using args live next to each other. At the same time, all commands
receive an `Invocation` to prevent them from implicitly reaching into the `Namespace`
for that information (which would be hard to check with MyPy).

Returning False makes the process exit with status 1.
"""


@dataclasses.dataclass(frozen=True, kw_only=True)
class Parsed:
    """
    One parsed command line, split into what is global and what is the command's.
    """

    handler: Handler
    remote_name: str | None
    dry_run: bool
    verbose: bool
    options: argparse.Namespace


class CommandLine:
    """
    The whole command line: the global options plus one subcommand per command.
    """

    def __init__(self, program: str, description: str) -> None:
        self._parser = argparse.ArgumentParser(prog=program, description=description)
        self._parser.add_argument(
            "--remote", help="remote to use instead of the configured one"
        )
        self._parser.add_argument(
            "-v",
            "--verbose",
            action="store_true",
            help="print the whole log to stderr, not just its warnings",
        )
        self._subparsers = self._parser.add_subparsers(dest="command", required=True)
        self._handlers: dict[str, Handler] = {}

    def add_command(
        self, name: str, *, summary: str, handler: Handler, dry_run: bool = False
    ) -> argparse.ArgumentParser:
        """
        Add one subcommand and give its parser, for the command to add options to.

        ``dry_run`` opts the command into the shared ``--dry-run`` flag, which reaches
        its handler as ``Invocation.dry_run``.
        """
        parser = self._subparsers.add_parser(name, help=summary, description=summary)
        if dry_run:
            parser.add_argument(
                "--dry-run",
                action="store_true",
                help="report what would happen and change nothing, here or on the "
                "remote",
            )
        self._handlers[name] = handler
        return parser

    def parse(self, arguments: Sequence[str] | None = None) -> Parsed:
        """
        Parse a command line (default: this process's), exiting on a usage error.

        The global options are taken out of the namespace, so that what is left in
        ``Parsed.options`` is exactly what the chosen command added.
        """
        options = self._parser.parse_args(arguments)
        values = vars(options)
        command: str = values.pop("command")
        remote_name: str | None = values.pop("remote")
        dry_run: bool = values.pop("dry_run", False)
        verbose: bool = values.pop("verbose")
        return Parsed(
            handler=self._handlers[command],
            remote_name=remote_name,
            dry_run=dry_run,
            verbose=verbose,
            options=options,
        )
