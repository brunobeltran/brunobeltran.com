"""
The ``conflicts`` command, which never contacts a remote.
"""

import argparse

from safe_static_sync import (
    cli_args,
    conflicts as pending,
)
from safe_static_sync.console import Console
from safe_static_sync.project import Project


def run(project: Project, console: Console) -> None:
    """
    List pending conflicts and put back any of their entries that are missing.
    """
    for conflict in pending.load_all(project.tree):
        pending.write_entries(project.tree, conflict)
        folder = project.tree.layout.conflicts(conflict.at.root)
        console.say(f"pending conflict {conflict.describe()} in {folder}")


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    run(invocation.project, invocation.console)
    return True


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``conflicts`` subcommand to the command line.
    """
    command_line.add_command(
        "conflicts",
        summary="offline: list pending conflicts, restore their entries",
        handler=_handle,
    )
