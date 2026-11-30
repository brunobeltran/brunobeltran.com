"""
The ``scrub`` command, as specified in the package docstring's "Scrubbing".
"""

import argparse

from safe_static_sync import cli_args
from safe_static_sync.backends import Remote
from safe_static_sync.console import Console
from safe_static_sync.history import Scrub, Version
from safe_static_sync.identifiers import mint_uuid
from safe_static_sync.project import Project
from safe_static_sync.session import Changes, Session, SyncError

CONFIRMATION_SENTENCE = "destroy these bytes on the remote and on every computer"
"""
What the user must type, exactly, as the last of the three confirmations.
"""


def _target(session: Session, uuid: str) -> tuple[Version, str]:
    version = session.history.version(uuid)
    if version is None:
        raise SyncError(f"no version has the uuid {uuid}; give it in full")
    if version.sha is None:
        raise SyncError("that version is a deletion and has no bytes to destroy")
    if session.history.is_scrubbed(version.root, version.sha):
        raise SyncError("those bytes were already scrubbed")
    return version, version.sha


def _confirm(version: Version, sha: str, console: Console) -> None:
    expected = [
        ("type the version's uuid again: ", version.uuid),
        ("type the first 8 characters of the sha: ", sha[:8]),
        (f"type the sentence `{CONFIRMATION_SENTENCE}`: ", CONFIRMATION_SENTENCE),
    ]
    for question, answer in expected:
        if console.ask(question).strip() != answer:
            raise SyncError("that did not match; nothing was destroyed")


def _list_users(session: Session, version: Version, sha: str) -> None:
    say = session.console.say
    say(f"this destroys blob {sha} of root {version.root}, used by:")
    for user in session.history.versions():
        if user.root == version.root and user.sha == sha:
            live = " (live)" if session.history.head(user.at) == user else ""
            say(f"  {user.uuid}  {user.at}{live}")


def run(
    project: Project,
    remote: Remote,
    console: Console,
    uuid: str,
    *,
    dry_run: bool = False,
) -> None:
    """
    Destroy one blob's bytes on the remote and here, after three typed confirmations.

    A dry run lists what would be destroyed and asks nothing.

    Raises
    ------
    SyncError
        If the uuid names nothing that can be scrubbed, if a confirmation does not
        match, or, except in a dry run, if nobody is at a terminal to confirm.
    """
    if not (console.on_terminal or dry_run):
        raise SyncError("scrub only runs on an interactive terminal")
    with Session(project.tree, remote, console, dry_run=dry_run) as session:
        session.pull()
        version, sha = _target(session, uuid)
        _list_users(session, version, sha)
        if dry_run:
            return
        _confirm(version, sha, console)
        changes = Changes()
        session.destroy_blob(version.root, sha, changes)
        scrubbed = Scrub(
            uuid=mint_uuid(session.history.latest_uuid()),
            root=version.root,
            sha=sha,
            version=uuid,
        )
        session.adopt(scrubbed, changes)
        session.publish(changes)
        session.fetch_blobs()
        session.follow(changes.changed_paths())
        console.say(f"scrubbed {sha}")


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    run(
        invocation.project,
        invocation.remote(),
        invocation.console,
        options.uuid,
        dry_run=invocation.dry_run,
    )
    return True


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``scrub`` subcommand to the command line.
    """
    parser = command_line.add_command(
        "scrub",
        summary="irrecoverably destroy one blob's bytes",
        handler=_handle,
        dry_run=True,
    )
    parser.add_argument("uuid", help="full uuid of a version holding the bytes")
