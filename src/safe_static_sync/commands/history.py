"""
The ``history`` command: the history of one live path.
"""

import argparse

from safe_static_sync import cli_args
from safe_static_sync.console import Console
from safe_static_sync.identifiers import LivePath
from safe_static_sync.project import Project
from safe_static_sync.session import SyncError


def run(project: Project, console: Console, target: str) -> None:
    """
    Print the versions of one live path, newest first, without contacting a remote.

    ``target`` is the root followed by the live path, as in ``files/cv/2026.pdf``.

    Raises
    ------
    SyncError
        If the path has no version in this computer's copy of the history.
    """
    at = LivePath.parse(target)
    history = project.tree.read_cache()
    versions = list(history.for_file(at))
    if not versions:
        raise SyncError(f"{target} has no version in this computer's history")
    for version in versions:
        what = version.sha[:8] if version.sha else "deleted"
        notes = ""
        if history.is_scrubbed(at.root, version.sha):
            notes += " (scrubbed)"
        if len(version.prev) > 1:
            notes += " (merge)"
        console.say(f"{version.uuid}  {what}{notes}")


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    run(invocation.project, invocation.console, options.path)
    return True


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``history`` subcommand to the command line.
    """
    parser = command_line.add_command(
        "history",
        summary="print the history of one live path",
        handler=_handle,
    )
    parser.add_argument("path", help="root and live path, e.g. files/cv/2026.pdf")
