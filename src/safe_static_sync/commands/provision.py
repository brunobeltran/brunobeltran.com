"""
The ``provision`` command: creating the resources a remote needs before first use.
"""

import argparse
import datetime
import getpass
import socket

from safe_static_sync import cli_args
from safe_static_sync.backends import Remote
from safe_static_sync.console import Console
from safe_static_sync.project import Project


def describe(project: Project) -> str:
    """
    Say who is provisioning, from where, when, and what the remote will hold.

    The sentence is stored with the resources, so that someone who finds them later can
    tell which checkout on which computer they belong to.
    """
    config = project.config
    now = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    roots = ", ".join(config.roots)
    return (
        f"Created by {getpass.getuser()} from {socket.gethostname()} at {now} for "
        f"{config.project_dir.name} at {config.project_dir} to store the contents of "
        f"{config.base.relative_to(config.project_dir)} within {roots}."
    )


def run(
    project: Project, remote: Remote, console: Console, *, dry_run: bool = False
) -> bool:
    """
    Create whatever of a remote's resources is missing, then check them.

    Running it again changes nothing. A dry run reports the current state and
    what would be created.

    Returns
    -------
    bool
        True if the resources are fit for use afterwards; always True for a dry run.
    """
    infrastructure = remote.infrastructure
    console.say(f"remote {remote.name} is {infrastructure.state()}")
    if dry_run:
        console.say(infrastructure.plan(describe(project)))
        return True
    infrastructure.provision(describe(project))
    found = infrastructure.problems()
    for problem in found:
        console.say(f"PROBLEM {problem}")
    if not found:
        console.say(f"remote {remote.name} is provisioned and fit for use")
    return not found


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    return run(
        invocation.project,
        invocation.remote(),
        invocation.console,
        dry_run=invocation.dry_run,
    )


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``provision`` subcommand to the command line.
    """
    command_line.add_command(
        "provision",
        summary="create the resources the remote needs; safe to run again",
        handler=_handle,
        dry_run=True,
    )
