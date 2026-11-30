"""
The ``verify`` command: checking the history, the local blobs and the remote's objects.
"""

import argparse

from safe_static_sync import cli_args
from safe_static_sync.backends import ObjectStore, Remote
from safe_static_sync.console import Console
from safe_static_sync.history import History
from safe_static_sync.project import Project
from safe_static_sync.session import read_history
from safe_static_sync.tree import WorkingTree, file_sha


def _local_problems(tree: WorkingTree, history: History) -> list[str]:
    found = history.problems()
    for blob in history.stored_blobs():
        path = tree.layout.blob(blob)
        if path.is_file() and file_sha(path) != blob.sha:
            found.append(f"local blob {blob.root}/{blob.name} does not match its sha")
    return found


def _remote_problems(store: ObjectStore, history: History) -> list[str]:
    found = history.problems()
    found.extend(
        f"remote object {blob.key} is missing or the wrong size"
        for blob in history.stored_blobs()
        if store.stat(blob.key) != blob.size
    )
    for at in history.live_paths():
        blob = history.current_blob(at)
        if blob is not None and store.stat(str(at)) != blob.size:
            found.append(f"remote object {at} is not its current version")
    return found


def run(project: Project, remote: Remote | None, console: Console) -> bool:
    """
    Check the history, the local blobs and, given a remote, its resources and objects.

    Local blobs are hashed in full; remote objects are checked by size only.
    Nothing is changed and no lock is taken.

    Returns
    -------
    bool
        True if nothing is wrong.
    """
    cache = project.tree.read_cache()
    found = _local_problems(project.tree, cache)
    if remote is not None:
        found.extend(remote.infrastructure.problems())
        remote_history = read_history(remote.store, project.tree.layout.cache.name)
        found.extend(_remote_problems(remote.store, remote_history))
        if not remote_history.contains_all(cache):
            found.append("this computer's history holds records the remote lacks")
    for problem in found:
        console.say(f"PROBLEM {problem}")
    if not found:
        console.say("everything checks out")
    return not found


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    return run(
        invocation.project,
        None if options.offline else invocation.remote(),
        invocation.console,
    )


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``verify`` subcommand to the command line.
    """
    parser = command_line.add_command(
        "verify",
        summary="check the history, local blobs and remote",
        handler=_handle,
    )
    parser.add_argument(
        "--offline", action="store_true", help="skip the checks that need the remote"
    )
