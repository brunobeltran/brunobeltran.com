"""
Reading the working tree: what the user changed since the history was last written.

The meaning of each thing found in a root is specified in the package docstring under
"Reading the working tree". Scanning changes nothing on disk.
"""

import dataclasses
from pathlib import Path
from typing import ClassVar

from safe_static_sync.errors import SafeStaticSyncError
from safe_static_sync.history import Blob, History
from safe_static_sync.identifiers import LivePath
from safe_static_sync.tree import WorkingTree, file_sha


class ScanError(SafeStaticSyncError):
    """
    The working tree holds something that cannot be given a meaning.
    """


@dataclasses.dataclass(frozen=True, kw_only=True)
class NewBytes:
    """
    A live path should hold bytes that are in a file and not yet in history.

    ``size`` and ``mtime_ns`` are the file's, as recorded when it was hashed.
    """

    at: LivePath
    sha: str
    source: Path
    size: int
    mtime_ns: int

    def describe(self) -> str:
        """
        Say what the change is, for reports.
        """
        return f"new bytes {self.sha[:8]}"


@dataclasses.dataclass(frozen=True, kw_only=True)
class Repoint:
    """
    A live path should show a blob that is already in history.
    """

    at: LivePath
    sha: str

    def describe(self) -> str:
        """
        Say what the change is, for reports.
        """
        return f"pointed at existing blob {self.sha[:8]}"


@dataclasses.dataclass(frozen=True, kw_only=True)
class Delete:
    """
    A live path should no longer exist.
    """

    at: LivePath
    sha: ClassVar[None] = None

    def describe(self) -> str:
        """
        Say what the change is, for reports.
        """
        return "deleted"


type Intent = NewBytes | Repoint | Delete
"""
A change the working tree asks for at one live path.
"""


@dataclasses.dataclass(frozen=True, kw_only=True)
class EditedBlob:
    """
    A blob whose file no longer holds the bytes its record names.

    ``paths`` are the live paths that link to it, and ``quarantined`` is where the
    edited file will be moved so that the original can be restored.
    """

    blob: Blob
    sha: str
    size: int
    mtime_ns: int
    paths: tuple[LivePath, ...]
    quarantined: Path

    def intents(self) -> list[NewBytes]:
        """
        Give, for each path that links to the blob, the change the edit implies.
        """
        return [
            NewBytes(
                at=at,
                sha=self.sha,
                source=self.quarantined,
                size=self.size,
                mtime_ns=self.mtime_ns,
            )
            for at in self.paths
        ]


@dataclasses.dataclass(kw_only=True)
class Scan:
    """
    Everything one pass over the working tree found.

    ``drifted`` blobs hold the right bytes under a changed mtime. A regular file equal
    to the version already recorded appears in none of the lists.
    """

    intents: list[Intent] = dataclasses.field(default_factory=list)
    edited: list[EditedBlob] = dataclasses.field(default_factory=list)
    drifted: list[Blob] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True, kw_only=True)
class _Edit:
    sha: str
    size: int
    mtime_ns: int


def _check_blobs(tree: WorkingTree, history: History, found: Scan) -> dict[Blob, _Edit]:
    edits = {}
    for blob in history.stored_blobs():
        path = tree.layout.blob(blob)
        if not path.is_file():
            continue
        status = path.stat()
        if status.st_size == blob.size and status.st_mtime_ns == blob.mtime_ns:
            continue
        sha = file_sha(path)
        if sha == blob.sha:
            found.drifted.append(blob)
        else:
            edits[blob] = _Edit(
                sha=sha, size=status.st_size, mtime_ns=status.st_mtime_ns
            )
    return edits


def _file_intent(at: LivePath, source: Path, history: History) -> NewBytes | None:
    current = history.current_blob(at)
    status = source.stat()
    put_back_untouched = (
        current is not None
        and status.st_size == current.size
        and status.st_mtime_ns == current.mtime_ns
    )
    if put_back_untouched:
        return None
    sha = file_sha(source)
    if current is not None and sha == current.sha:
        return None
    return NewBytes(
        at=at, sha=sha, source=source, size=status.st_size, mtime_ns=status.st_mtime_ns
    )


def _entry_intent(
    tree: WorkingTree, at: LivePath, entry: Path, history: History
) -> Intent | Blob | None:
    """
    Classify one thing found at a live path.

    A returned blob means the path is an untouched link to its current version,
    which matters to the caller only if that blob turns out to have been edited.

    Raises
    ------
    ScanError
        If the entry is a symlink that leads nowhere.
    """
    linked = tree.linked_blob(at.root, entry, history)
    if linked is not None:
        current = history.current_blob(at)
        return linked if linked == current else Repoint(at=at, sha=linked.sha)
    if not entry.exists():
        raise ScanError(f"{entry} is a symlink that leads nowhere")
    return _file_intent(at, entry.resolve() if entry.is_symlink() else entry, history)


def scan(tree: WorkingTree, history: History) -> Scan:
    """
    Compare the working tree with a history and say what has changed.

    Raises
    ------
    ScanError
        If a live path is a symlink that leads nowhere.
    """
    found = Scan()
    edits = _check_blobs(tree, history, found)
    links: dict[Blob, list[LivePath]] = {blob: [] for blob in edits}
    present = set()
    for root in tree.roots:
        for at, entry in tree.live_entries(root):
            present.add(at)
            result = _entry_intent(tree, at, entry, history)
            if isinstance(result, Blob):
                links.get(result, []).append(at)
            elif result is not None:
                found.intents.append(result)
    found.intents.extend(
        Delete(at=at)
        for at in history.live_paths()
        if at.root in tree.roots and at not in present and history.current_blob(at)
    )
    for blob, edit in edits.items():
        quarantined = tree.quarantine_path(blob.root, Path(blob.name).name)
        found.edited.append(
            EditedBlob(
                blob=blob,
                sha=edit.sha,
                size=edit.size,
                mtime_ns=edit.mtime_ns,
                paths=tuple(links[blob]),
                quarantined=quarantined,
            )
        )
    return found
