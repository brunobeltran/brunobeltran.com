"""
The ``status`` command, which never contacts a remote.
"""

import argparse

from safe_static_sync import cli_args
from safe_static_sync.commands import conflicts
from safe_static_sync.console import Console
from safe_static_sync.project import Project
from safe_static_sync.scan import scan


def run(project: Project, console: Console) -> None:
    """
    Say what the working tree has changed since the last sync.

    It compares against this computer's copy of the history, so it cannot know about
    changes published from elsewhere since.
    """
    found = scan(project.tree, project.tree.read_cache())
    for intent in found.intents:
        console.say(f"changed {intent.at}: {intent.describe()}")
    for edited in found.edited:
        paths = ", ".join(str(at) for at in edited.paths) or "no live path"
        console.say(f"edited in place: blob {edited.blob.name} (used by {paths})")
    if not (found.intents or found.edited):
        console.say("no local changes")
    conflicts.run(project, console)


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    run(invocation.project, invocation.console)
    return True


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``status`` subcommand to the command line.
    """
    command_line.add_command(
        "status",
        summary="offline: local changes and pending conflicts",
        handler=_handle,
    )
