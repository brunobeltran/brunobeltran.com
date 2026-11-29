"""
The ``sync`` command, following the steps of the package docstring's "One sync".
"""

import argparse
import dataclasses

from safe_static_sync import cli_args, conflicts
from safe_static_sync.backends import Remote
from safe_static_sync.conflicts import LOCAL_LABEL, Candidate, Conflict, ConflictKind
from safe_static_sync.console import Console
from safe_static_sync.history import History
from safe_static_sync.project import Project
from safe_static_sync.scan import Intent, NewBytes, Repoint, Scan, scan
from safe_static_sync.session import Changes, Session


@dataclasses.dataclass(kw_only=True)
class Plan:
    """
    What one sync will do with the scan's findings: publish some, hold the rest.
    """

    intents: list[Intent] = dataclasses.field(default_factory=list)
    conflicts: list[Conflict] = dataclasses.field(default_factory=list)


def _local_candidate(session: Session, intent: Intent) -> Candidate:
    source = None
    if isinstance(intent, NewBytes):
        source = intent.source
    elif isinstance(intent, Repoint):
        source = session.tree.layout.blob(
            session.history.blob(intent.at.root, intent.sha)
        )
    return Candidate(label=LOCAL_LABEL, sha=intent.sha, source=source)


def _conflict(session: Session, intent: Intent, kind: ConflictKind) -> Conflict:
    theirs = session.head_candidate(session.remote.name, intent.at)
    return Conflict(
        at=intent.at,
        kind=kind,
        head=theirs.version,
        candidates=[_local_candidate(session, intent), theirs],
    )


def _plan(
    session: Session, found: Scan, cache: History, pending: list[Conflict]
) -> Plan:
    held = {conflict.at for conflict in pending}
    plan = Plan()
    candidates = list(found.intents)
    for edited in found.edited:
        intents = edited.intents()
        if len(intents) == 1:
            candidates.extend(intents)
        plan.conflicts.extend(
            _conflict(session, intent, ConflictKind.EDIT)
            for intent in intents
            if len(intents) > 1 and intent.at not in held
        )
    for intent in candidates:
        if intent.at in held:
            continue
        head = session.history.head(intent.at)
        if cache.head_uuid(intent.at) == (head.uuid if head else None):
            plan.intents.append(intent)
        elif (head.sha if head else None) != intent.sha:
            plan.conflicts.append(_conflict(session, intent, ConflictKind.SYNC))
    return plan


def _report(plan: Plan, found: Scan, pending: list[Conflict], console: Console) -> None:
    for intent in plan.intents:
        console.say(f"publish {intent.at}: {intent.describe()}")
    for edited in found.edited:
        console.say(
            f"blob {edited.blob.name} was edited in place; the edited file goes to "
            f"{edited.quarantined} and the original is restored"
        )
    for conflict in plan.conflicts:
        console.say(f"conflict {conflict.describe()}")
    if not (plan.intents or plan.conflicts or found.edited):
        console.say("nothing to publish")
    if plan.conflicts or pending:
        console.say(
            f"{len(plan.conflicts) + len(pending)} conflict(s) need a decision: in "
            "each root's .history/conflicts folder, delete the candidates that should "
            "lose, then run `resolve` (or let `resolve -i` ask)"
        )


def _apply(session: Session, found: Scan, plan: Plan, pending: list[Conflict]) -> None:
    tree = session.tree
    for edited in found.edited:
        tree.quarantine(tree.layout.blob(edited.blob), edited.quarantined)
    for blob in found.drifted:
        tree.seal_blob(blob)
    session.fetch_blobs()
    conflicts.add(tree, plan.conflicts)
    held = {conflict.at for conflict in [*pending, *plan.conflicts]}
    held.update(intent.at for intent in plan.intents)
    session.follow(at for at in session.history.live_paths() if at not in held)
    changes = Changes()
    for intent in plan.intents:
        session.record(intent, changes)
    session.publish(changes)
    for intent in plan.intents:
        session.settle(intent)


def run(
    project: Project, remote: Remote, console: Console, *, dry_run: bool = False
) -> None:
    """
    Pull what the remote has, publish what the working tree changed.

    Paths whose change competes with one on the remote are held as conflicts and left
    untouched; everything else is published. A dry run reports the same plan and stops
    before changing anything.
    """
    tree = project.tree
    cache = tree.read_cache()
    found = scan(tree, cache)
    pending = conflicts.load_all(tree)
    with Session(tree, remote, console, dry_run=dry_run) as session:
        session.pull()
        plan = _plan(session, found, cache, pending)
        _report(plan, found, pending, console)
        if not dry_run:
            _apply(session, found, plan, pending)


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    run(
        invocation.project,
        invocation.remote(),
        invocation.console,
        dry_run=invocation.dry_run,
    )
    return True


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``sync`` subcommand to the command line.
    """
    command_line.add_command(
        "sync",
        summary="pull down updates and upload local changes",
        handler=_handle,
        dry_run=True,
    )
