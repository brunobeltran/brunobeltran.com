"""
One locked conversation with a remote: pull, record, publish, settle.

Every command that changes a remote does it through a
:py:class:`~safe_static_sync.session.Session`, which keeps the order of operations that
makes the history the commit point (package docstring, "One sync").
"""

import dataclasses
import getpass
import logging
import socket
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path
from types import TracebackType
from typing import Self

from safe_static_sync.backends import ObjectStore, ReadOnlyStore, Remote
from safe_static_sync.conflicts import Candidate
from safe_static_sync.console import Console
from safe_static_sync.errors import SafeStaticSyncError
from safe_static_sync.history import Blob, History, Record, Version
from safe_static_sync.identifiers import LivePath, blob_name, mint_uuid
from safe_static_sync.scan import Delete, Intent, NewBytes
from safe_static_sync.tree import WorkingTree

logger = logging.getLogger(__name__)


class SyncError(SafeStaticSyncError):
    """
    A command cannot go on; the message says what to do about it.
    """


@dataclasses.dataclass(kw_only=True)
class Changes:
    """
    Records made during a session and not yet published.

    ``uploads`` maps each new blob to the local file holding its bytes. A blob with no
    upload is one whose bytes are already on the remote.
    """

    records: list[Record] = dataclasses.field(default_factory=list)
    uploads: dict[Blob, Path] = dataclasses.field(default_factory=dict)

    def changed_paths(self) -> set[LivePath]:
        """
        Give the live paths that gained a version.
        """
        return {record.at for record in self.records if isinstance(record, Version)}


def read_history(store: ObjectStore, key: str) -> History:
    """
    Download a remote's history; a remote without one has an empty history.
    """
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "history"
        try:
            store.download(key, file)
        except KeyError:
            return History()
        return History.parse(file.read_text())


def _write_history(store: ObjectStore, key: str, history: History) -> None:
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "history"
        file.write_text(history.serialize())
        store.upload(key, file)


class Session:
    """
    Holds a remote's lock for the length of a ``with`` block.

    ``history`` starts as the remote's published history and grows as records are made;
    nothing reaches the remote until
    :py:meth:`~safe_static_sync.session.Session.publish`. A dry
    run takes no lock and sees the remote through a store that refuses writes.
    """

    def __init__(
        self,
        tree: WorkingTree,
        remote: Remote,
        console: Console,
        *,
        dry_run: bool = False,
    ) -> None:
        self.tree = tree
        self.remote = remote
        self.console = console
        self.dry_run = dry_run
        self.store = ReadOnlyStore(remote.store) if dry_run else remote.store
        self.history = History()
        self._lease_started = time.monotonic()

    def __enter__(self) -> Self:
        """
        Take the remote's lock, unless this is a dry run.
        """
        if self.dry_run:
            logger.info("dry run: no lock is taken and the remote refuses changes")
        else:
            self.remote.lock.acquire(f"{getpass.getuser()}@{socket.gethostname()}")
            self._lease_started = time.monotonic()
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """
        Give the lock back, whether or not the block succeeded.
        """
        if not self.dry_run:
            self.remote.lock.release()

    @property
    def history_key(self) -> str:
        """
        The remote key of the history.
        """
        return self.tree.layout.cache.name

    def keep_lock(self) -> None:
        """
        Renew the lease once a third of it has gone by.

        Called between remote operations, so that a run of any length keeps the
        lock as long as no single operation outlasts a lease.

        Raises
        ------
        LockLostError
            If the lease ran out anyway. The history has not been published in that
            case, though blobs may already have been uploaded.
        """
        lock = self.remote.lock
        elapsed = time.monotonic() - self._lease_started
        if self.dry_run or elapsed < lock.lease_seconds / 3:
            return
        lock.renew()
        self._lease_started = time.monotonic()

    def pull(self) -> None:
        """
        Download and validate the remote's history.

        Raises
        ------
        HistoryError
            If the remote's history breaks an integrity rule.
        SyncError
            If this computer's cache holds records the remote lacks, which means
            the cache was made against a different remote.
        """
        self.history = read_history(self.store, self.history_key)
        self.history.validate()
        if not self.history.contains_all(self.tree.read_cache()):
            raise SyncError(
                "this computer's history holds records that remote "
                f"{self.remote.name!r} lacks, so it belongs to another history; use "
                "`merge` to combine them"
            )

    def fetch_blobs(self) -> None:
        """
        Make this computer hold every stored blob, and no scrubbed one.

        Raises
        ------
        SyncError
            If downloaded bytes do not match their blob's sha.
        """
        for blob in self.history.stored_blobs():
            if not self.tree.layout.blob(blob).is_file():
                self.keep_lock()
                self.store.download(blob.key, self.tree.download_path(blob))
                if not self.tree.install_blob(blob):
                    raise SyncError(f"remote bytes of {blob.key} are corrupt")
                self.console.say(f"downloaded {blob.key}")
        for scrub in self.history.scrubs():
            self.tree.remove_blob(self.history.blob(scrub.root, scrub.sha))

    def _new_blob(self, intent: NewBytes, uuid: str) -> Blob:
        name = blob_name(uuid, intent.sha, intent.at)
        while self.history.blob_named(intent.at.root, name) is not None:
            uuid = mint_uuid(uuid)
            name = blob_name(uuid, intent.sha, intent.at)
        return Blob(
            uuid=uuid,
            root=intent.at.root,
            sha=intent.sha,
            size=intent.size,
            mtime_ns=intent.mtime_ns,
            name=name,
        )

    def record(self, intent: Intent, changes: Changes) -> None:
        """
        Turn one intent into records on top of the path's current head.

        The records join both ``history`` and ``changes``.

        Raises
        ------
        SyncError
            If the bytes were scrubbed from this root and so may not return.
        """
        at = intent.at
        if self.history.is_scrubbed(at.root, intent.sha):
            raise SyncError(
                f"{at}: these bytes were scrubbed from {at.root} and cannot be "
                "recorded there again"
            )
        uuid = mint_uuid(self.history.latest_uuid())
        if isinstance(intent, NewBytes) and not self.history.has_blob(
            at.root, intent.sha
        ):
            blob = self._new_blob(intent, uuid)
            uuid = blob.uuid
            changes.uploads[blob] = intent.source
            self.adopt(blob, changes)
        head = self.history.head_uuid(at)
        prev = (head,) if head else ()
        suffix = at.suffix.removeprefix(".")
        version = Version(
            uuid=uuid, root=at.root, path=at.path, ext=suffix, sha=intent.sha, prev=prev
        )
        self.adopt(version, changes)

    def adopt(self, record: Record, changes: Changes) -> None:
        """
        Add a ready-made record to both ``history`` and ``changes``.
        """
        self.history.add(record)
        changes.records.append(record)

    def destroy_blob(self, root: str, sha: str, changes: Changes) -> None:
        """
        Destroy a blob's bytes on the remote, at once and beyond recovery.

        Every live path showing the blob is tombstoned in ``changes`` and its published
        copy destroyed too. The scrub record itself is the caller's to add.
        """
        blob = self.history.blob(root, sha)
        showing = [
            at
            for at in self.history.live_paths()
            if self.history.current_blob(at) == blob
        ]
        for at in showing:
            self.record(Delete(at=at), changes)
            self.store.destroy(str(at))
        self.store.destroy(blob.key)

    def _publish_live(self, at: LivePath) -> None:
        blob = self.history.current_blob(at)
        if blob is None:
            self.store.delete(str(at))
        else:
            self.store.copy(blob.key, str(at))

    def publish(self, changes: Changes, also: Iterable[LivePath] = ()) -> None:
        """
        Commit changes: blobs first, then live paths, then the history.

        ``also`` are live paths to republish besides those that gained a version.
        With no records the remote's history is not rewritten, but ``also`` paths are
        still republished and the local cache is still brought up to date.

        Raises
        ------
        LockLostError
            If the lock was lost before the history could be uploaded. The history is
            then unchanged, and running the command again is safe.
        """
        for blob, source in changes.uploads.items():
            self.keep_lock()
            self.store.upload(blob.key, source)
            self.console.say(f"uploaded {blob.key}")
        for at in sorted(changes.changed_paths() | set(also)):
            self.keep_lock()
            self._publish_live(at)
        if changes.records:
            self.remote.lock.renew()
            _write_history(self.store, self.history_key, self.history)
            logger.info("published %d new history records", len(changes.records))
        self.tree.write_cache(self.history)

    def settle(self, intent: Intent) -> None:
        """
        Finish a published intent locally: bytes into history, live path linked.

        The bytes are copied, so a source outside the live path stays where it is.
        """
        if isinstance(intent, NewBytes):
            blob = self.history.blob(intent.at.root, intent.sha)
            if not self.tree.layout.blob(blob).is_file():
                self.tree.adopt_blob(blob, intent.source)
        self.follow([intent.at])

    def follow(self, paths: Iterable[LivePath]) -> None:
        """
        Make live paths in the working tree match their current versions.

        Whatever is at such a path is replaced, so this is only for paths the user has
        no unpublished change at.
        """
        for at in paths:
            blob = self.history.current_blob(at)
            if blob is None:
                self.tree.remove_live(at)
            else:
                self.tree.link(at, blob)

    def head_candidate(self, label: str, at: LivePath) -> Candidate:
        """
        Describe a path's current published version as a conflict candidate.
        """
        head = self.history.head(at)
        blob = self.history.current_blob(at)
        return Candidate(
            label=label,
            sha=head.sha if head else None,
            source=self.tree.layout.blob(blob) if blob else None,
            version=head.uuid if head else None,
        )
