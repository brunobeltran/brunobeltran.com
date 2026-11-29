"""
The ``resolve`` command: publishing decisions about pending conflicts.

How a decision is expressed and what each one does is specified in the package docstring
under "Conflicts".
"""

import argparse
from pathlib import Path

from safe_static_sync import cli_args, conflicts
from safe_static_sync.backends import Remote
from safe_static_sync.conflicts import LOCAL_LABEL, Candidate, Conflict, ConflictKind
from safe_static_sync.console import Console
from safe_static_sync.history import Version, record_from_json
from safe_static_sync.identifiers import mint_uuid
from safe_static_sync.project import Project
from safe_static_sync.scan import Delete, Intent, NewBytes, Repoint
from safe_static_sync.session import Changes, Session
from safe_static_sync.tree import WorkingTree, file_sha

type Decision = tuple[Conflict, Candidate]
"""
A conflict together with the candidate the user kept.
"""


def _ask_one(tree: WorkingTree, conflict: Conflict, console: Console) -> None:
    labels = [candidate.label for candidate in conflict.candidates]
    answer = console.ask(
        f"{conflict.describe()}\n  keep which? [{'/'.join(labels)}], enter to skip: "
    )
    if answer.strip() in labels:
        conflicts.keep(tree, conflict, answer.strip())


def _ask_edit(tree: WorkingTree, group: list[Conflict], console: Console) -> None:
    lines = [f"  {number}. {conflict.at}" for number, conflict in enumerate(group, 1)]
    answer = console.ask(
        "one in-place edit reached several paths:\n"
        + "\n".join(lines)
        + "\n  apply it to which? numbers separated by commas, `none`, "
        "enter to skip: "
    ).strip()
    if not answer:
        return
    chosen = {int(n) for n in answer.split(",") if n.strip().isdigit()}
    for number, conflict in enumerate(group, 1):
        other = next(c.label for c in conflict.candidates if c.label != LOCAL_LABEL)
        conflicts.keep(tree, conflict, LOCAL_LABEL if number in chosen else other)


def _ask_all(tree: WorkingTree, pending: list[Conflict], console: Console) -> None:
    edits: dict[Path | None, list[Conflict]] = {}
    for conflict in pending:
        if conflicts.decision(tree, conflict) is not None:
            continue
        if conflict.kind is ConflictKind.EDIT:
            edited_file = conflict.candidate(LOCAL_LABEL).source
            edits.setdefault(edited_file, []).append(conflict)
        else:
            _ask_one(tree, conflict, console)
    for group in edits.values():
        _ask_edit(tree, group, console)


def _local_intent(session: Session, conflict: Conflict, winner: Candidate) -> Intent:
    at = conflict.at
    if winner.sha is None or winner.source is None:
        return Delete(at=at)
    is_stored = session.history.has_blob(at.root, winner.sha)
    if is_stored and winner.source == session.tree.layout.blob(
        session.history.blob(at.root, winner.sha)
    ):
        return Repoint(at=at, sha=winner.sha)
    status = winner.source.stat()
    return NewBytes(
        at=at,
        sha=file_sha(winner.source),
        source=winner.source,
        size=status.st_size,
        mtime_ns=status.st_mtime_ns,
    )


def _set_aside(session: Session, conflict: Conflict) -> None:
    tree = session.tree
    local = conflict.candidate(LOCAL_LABEL)
    live = tree.layout.live(conflict.at)
    is_waiting_file = (
        conflict.kind is ConflictKind.SYNC
        and local.source == live
        and live.is_file()
        and not live.is_symlink()
    )
    if is_waiting_file:
        destination = tree.quarantine_path(conflict.at.root, live.name)
        tree.quarantine(live, destination)
        session.console.say(
            f"set aside the local bytes of {conflict.at} in {destination}"
        )


def _merge(
    session: Session, conflict: Conflict, winner: Candidate, changes: Changes
) -> None:
    for line in conflict.held:
        record = record_from_json(line)
        if record not in session.history:
            session.adopt(record, changes)
    at = conflict.at
    merged = Version(
        uuid=mint_uuid(session.history.latest_uuid()),
        root=at.root,
        path=at.path,
        ext=at.suffix.removeprefix("."),
        sha=winner.sha,
        prev=tuple(c.version for c in conflict.candidates if c.version),
    )
    session.adopt(merged, changes)


def _carry_out(
    session: Session, decided: list[Decision], changes: Changes
) -> list[Intent]:
    intents = []
    for conflict, winner in decided:
        if conflict.kind is ConflictKind.MERGE:
            _merge(session, conflict, winner, changes)
        elif winner.label == LOCAL_LABEL:
            intent = _local_intent(session, conflict, winner)
            session.record(intent, changes)
            intents.append(intent)
        else:
            _set_aside(session, conflict)
    return intents


def _refresh(session: Session, conflict: Conflict) -> None:
    label = session.remote.name
    fresh = session.head_candidate(label, conflict.at)
    for candidate in conflict.candidates:
        candidate.entry = ""
    conflict.candidates = [
        fresh if candidate.label == label else candidate
        for candidate in conflict.candidates
    ]
    conflict.head = fresh.version
    conflicts.add(session.tree, [conflict])


def _decided(project: Project, console: Console, *, ask: bool) -> list[Decision]:
    pending = conflicts.load_all(project.tree)
    if ask:
        _ask_all(project.tree, pending, console)
    return [
        (conflict, winner)
        for conflict in pending
        if (winner := conflicts.decision(project.tree, conflict)) is not None
    ]


def run(
    project: Project,
    remote: Remote,
    console: Console,
    *,
    interactive: bool = False,
    dry_run: bool = False,
) -> None:
    """
    Publish the decisions the user has made about pending conflicts.

    A conflict whose path changed again on the remote since it was built is not
    resolved: its candidates are refreshed and it stays pending. ``interactive``
    asks for the decisions first; a dry run never asks.
    """
    decided = _decided(project, console, ask=interactive and not dry_run)
    if not decided:
        console.say("no pending conflict has a decision yet")
        return
    with Session(project.tree, remote, console, dry_run=dry_run) as session:
        session.pull()
        fresh: list[Decision] = []
        stale: list[Decision] = []
        for conflict, winner in decided:
            is_fresh = session.history.head_uuid(conflict.at) == conflict.head
            (fresh if is_fresh else stale).append((conflict, winner))
        for conflict, winner in fresh:
            console.say(f"resolve {conflict.describe()}: keep {winner.label}")
        for conflict, _ in stale:
            console.say(
                f"{conflict.describe()} changed again on the remote; decide again"
            )
        if dry_run:
            return
        session.fetch_blobs()
        for conflict, _ in stale:
            _refresh(session, conflict)
        changes = Changes()
        intents = _carry_out(session, fresh, changes)
        session.publish(changes)
        for intent in intents:
            session.settle(intent)
        session.follow(conflict.at for conflict, _ in fresh)
        conflicts.remove(project.tree, [conflict for conflict, _ in fresh])


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    run(
        invocation.project,
        invocation.remote(),
        invocation.console,
        interactive=options.interactive,
        dry_run=invocation.dry_run,
    )
    return True


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``resolve`` subcommand to the command line.
    """
    parser = command_line.add_command(
        "resolve",
        summary="publish the decisions made about conflicts",
        handler=_handle,
        dry_run=True,
    )
    parser.add_argument(
        "-i", "--interactive", action="store_true", help="ask for each decision"
    )
