"""
The ``merge`` command, as specified in the package docstring's "Merging two histories".
"""

import argparse

from safe_static_sync import cli_args, conflicts
from safe_static_sync.backends import Remote
from safe_static_sync.conflicts import Candidate, Conflict, ConflictKind
from safe_static_sync.console import Console
from safe_static_sync.history import Blob, History, Version, record_to_json
from safe_static_sync.identifiers import LivePath
from safe_static_sync.project import Project
from safe_static_sync.session import Changes, Session, SyncError, read_history


def _split_versions(
    destination: History, source: History
) -> tuple[list[Version], list[LivePath]]:
    """
    Sort the source's unseen versions into mergeable ones and clashing paths.

    A path clashes when adding the source's versions would leave it with a head from
    each side.
    """
    clean: list[Version] = []
    clashing: list[LivePath] = []
    for at in source.live_paths():
        missing = [v for v in source.versions_of(at) if v not in destination]
        if not missing:
            continue
        union = [*destination.versions_of(at), *missing]
        superseded = {uuid for version in union for uuid in version.prev}
        heads = [version for version in union if version.uuid not in superseded]
        if len(heads) == 1:
            clean.extend(missing)
        else:
            clashing.append(at)
    return clean, clashing


def _copy_blob(
    session: Session,
    source: Remote,
    source_history: History,
    blob: Blob,
    changes: Changes,
) -> None:
    if session.history.blob_named(blob.root, blob.name) is not None:
        raise SyncError(f"both remotes use the blob name {blob.root}/{blob.name}")
    if not source_history.is_scrubbed(blob.root, blob.sha):
        session.keep_lock()
        source.store.download(blob.key, session.tree.download_path(blob))
        if not session.tree.install_blob(blob):
            raise SyncError(f"{source.name}'s bytes of {blob.key} are corrupt")
        changes.uploads[blob] = session.tree.layout.blob(blob)
    session.adopt(blob, changes)


def _conflict(
    session: Session, source: Remote, source_history: History, at: LivePath
) -> Conflict:
    ours = session.head_candidate(session.remote.name, at)
    head = source_history.head(at)
    sha = head.sha if head else None
    is_stored = sha is not None and not session.history.is_scrubbed(at.root, sha)
    theirs = Candidate(
        label=source.name,
        sha=sha,
        source=session.tree.layout.blob(session.history.blob(at.root, sha or ""))
        if is_stored
        else None,
        version=head.uuid if head else None,
    )
    held = [
        record_to_json(v)
        for v in source_history.versions_of(at)
        if v not in session.history
    ]
    return Conflict(
        at=at,
        kind=ConflictKind.MERGE,
        head=ours.version,
        candidates=[ours, theirs],
        held=held,
    )


def _source_history(source: Remote, key: str) -> History:
    history = read_history(source.store, key)
    if not history.records():
        raise SyncError(f"remote {source.name!r} has no history to merge")
    history.validate()
    return history


def run(
    project: Project,
    remote: Remote,
    source: Remote,
    console: Console,
    *,
    dry_run: bool = False,
) -> None:
    """
    Bring another remote's history into ``remote``.

    Paths that end up with a head on each side are not merged; they become
    conflicts for ``resolve``. Scrubs recorded on ``source`` are carried out on
    ``remote`` as well. A dry run reports the counts and changes nothing.

    Raises
    ------
    SyncError
        If a conflict is already pending, or ``source`` has no history.
    """
    if conflicts.load_all(project.tree):
        raise SyncError("resolve the pending conflicts before merging")
    with Session(project.tree, remote, console, dry_run=dry_run) as session:
        session.pull()
        source_history = _source_history(source, session.history_key)
        blobs = [
            b
            for b in source_history.blobs()
            if not session.history.has_blob(b.root, b.sha)
        ]
        scrubs = [s for s in source_history.scrubs() if s not in session.history]
        versions, clashing = _split_versions(session.history, source_history)
        console.say(
            f"merge {source.name} into {remote.name}: {len(blobs)} blob(s), "
            f"{len(versions)} version(s), {len(scrubs)} scrub(s), "
            f"{len(clashing)} conflict(s)"
        )
        if dry_run:
            return
        changes = Changes()
        for blob in blobs:
            _copy_blob(session, source, source_history, blob, changes)
        for version in versions:
            session.adopt(version, changes)
        for scrub in scrubs:
            session.destroy_blob(scrub.root, scrub.sha, changes)
            session.adopt(scrub, changes)
        session.fetch_blobs()
        session.publish(changes)
        session.follow(changes.changed_paths())
        conflicts.add(
            project.tree,
            [_conflict(session, source, source_history, at) for at in clashing],
        )
        if clashing:
            console.say(
                "decide the conflicts in .history/conflicts, then run `resolve`"
            )


def _handle(invocation: cli_args.Invocation, options: argparse.Namespace) -> bool:
    run(
        invocation.project,
        invocation.remote(),
        invocation.project.remote(options.source),
        invocation.console,
        dry_run=invocation.dry_run,
    )
    return True


def add_parser(command_line: cli_args.CommandLine) -> None:
    """
    Add the ``merge`` subcommand to the command line.
    """
    parser = command_line.add_command(
        "merge",
        summary="merge another remote into the configured one",
        handler=_handle,
        dry_run=True,
    )
    parser.add_argument("source", help="name of the remote to merge from")
