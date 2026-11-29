"""
Pending conflicts as they exist on disk, and reading the user's decisions.

Each root keeps its conflicts in ``.history/conflicts``: one entry per candidate for the
user to keep or delete, and ``conflicts.json``, which is the authority on what each
entry stands for (package docstring, "Conflicts").
"""

import enum
from pathlib import Path

import pydantic

from safe_static_sync.errors import SafeStaticSyncError
from safe_static_sync.identifiers import LivePath
from safe_static_sync.tree import WorkingTree

MANIFEST_FILE_NAME = "conflicts.json"
"""
The file in a conflicts folder that says what each entry stands for.
"""

LOCAL_LABEL = "local"
"""
The label of the candidate that comes from this computer's working tree.
"""

DELETED_SUFFIX = ".deleted"
"""
Suffix of the empty file that stands for a candidate that is a deletion.

A symlink cannot represent a deletion.
"""


class ConflictKind(enum.StrEnum):
    """
    How a live path came to have more than one candidate.
    """

    SYNC = "sync"
    """
    A local change met a change published from elsewhere.
    """

    EDIT = "edit"
    """
    A blob used by several paths was edited in place.
    """

    MERGE = "merge"
    """
    Two remotes each have their own head for the path.
    """


class ConflictError(SafeStaticSyncError):
    """
    The conflicts folder is in a state that expresses no decision.
    """


class Candidate(pydantic.BaseModel):
    """
    One of the things a conflicted live path could become.

    ``sha`` is None for a deletion. ``source`` is the file on this computer that holds
    the bytes, and ``version`` the published version this candidate is, if it is one.
    ``entry`` is its file name in the conflicts folder, empty until the conflict is
    written to disk.
    """

    label: str
    sha: str | None
    source: Path | None = None
    version: str | None = None
    entry: str = ""


class Conflict(pydantic.BaseModel):
    """
    A live path with more than one candidate.

    ``head`` is the uuid of the path's head on the remote when the conflict was built,
    which is how a later change on the remote is noticed. ``held`` are the version
    records a merge is keeping back, as history lines.
    """

    at: LivePath
    kind: ConflictKind
    head: str | None
    candidates: list[Candidate]
    held: list[str] = pydantic.Field(default_factory=list)

    def candidate(self, label: str) -> Candidate:
        """
        Give the candidate with a label, which must be one of this conflict's.

        Raises
        ------
        StopIteration
            If no candidate has that label.
        """
        return next(c for c in self.candidates if c.label == label)

    def describe(self) -> str:
        """
        Say which path is in conflict and between whom, for reports.
        """
        labels = " / ".join(candidate.label for candidate in self.candidates)
        return f"{self.at} ({self.kind}: {labels})"


_MANIFEST = pydantic.TypeAdapter(list[Conflict])


def _manifest(tree: WorkingTree, root: str) -> Path:
    return tree.layout.conflicts(root) / MANIFEST_FILE_NAME


def load(tree: WorkingTree, root: str) -> list[Conflict]:
    """
    Read one root's pending conflicts; no manifest means there are none.
    """
    manifest = _manifest(tree, root)
    if not manifest.is_file():
        return []
    return _MANIFEST.validate_json(manifest.read_bytes())


def load_all(tree: WorkingTree) -> list[Conflict]:
    """
    Read the pending conflicts of every root.
    """
    return [conflict for root in tree.roots for conflict in load(tree, root)]


def _save(tree: WorkingTree, root: str, conflicts: list[Conflict]) -> None:
    manifest = _manifest(tree, root)
    folder = manifest.parent
    if conflicts:
        folder.mkdir(parents=True, exist_ok=True)
        manifest.write_bytes(_MANIFEST.dump_json(conflicts, indent=2) + b"\n")
        return
    manifest.unlink(missing_ok=True)
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()


def _name_entries(conflict: Conflict, taken: set[str]) -> None:
    for candidate in conflict.candidates:
        if candidate.entry:
            continue
        deleted = DELETED_SUFFIX if candidate.sha is None else ""
        tail = f"{candidate.label}{conflict.at.suffix}{deleted}"
        name = f"{conflict.at.flattened}-{tail}"
        attempt = 1
        while name in taken:
            attempt += 1
            name = f"{conflict.at.flattened}-{attempt}-{tail}"
        candidate.entry = name
        taken.add(name)


def _entries(tree: WorkingTree, conflict: Conflict) -> list[tuple[Candidate, Path]]:
    folder = tree.layout.conflicts(conflict.at.root)
    return [(candidate, folder / candidate.entry) for candidate in conflict.candidates]


def write_entries(tree: WorkingTree, conflict: Conflict) -> None:
    """
    Put back any of a conflict's entries that are missing from its folder.

    An entry is a symlink to the candidate's bytes, or an empty file for a candidate
    that is a deletion.
    """
    for candidate, entry in _entries(tree, conflict):
        if entry.exists() or entry.is_symlink():
            continue
        entry.parent.mkdir(parents=True, exist_ok=True)
        if candidate.source is None:
            entry.touch()
        else:
            entry.symlink_to(candidate.source.relative_to(entry.parent, walk_up=True))


def _remove_entries(tree: WorkingTree, conflict: Conflict) -> None:
    for _, entry in _entries(tree, conflict):
        entry.unlink(missing_ok=True)


def add(tree: WorkingTree, new: list[Conflict]) -> None:
    """
    Record conflicts and create their entries.

    A conflict already pending at the same live path is replaced, and its old entries
    removed. Candidates without an entry name are given one, in place.
    """
    for root in {conflict.at.root for conflict in new}:
        arriving = {c.at: c for c in new if c.at.root == root}
        kept = []
        for existing in load(tree, root):
            if existing.at in arriving:
                _remove_entries(tree, existing)
            else:
                kept.append(existing)
        taken = {c.entry for conflict in kept for c in conflict.candidates}
        for conflict in arriving.values():
            _name_entries(conflict, taken)
            write_entries(tree, conflict)
        _save(tree, root, [*kept, *arriving.values()])


def remove(tree: WorkingTree, resolved: list[Conflict]) -> None:
    """
    Forget conflicts that have been resolved, along with their entries.
    """
    for root in {conflict.at.root for conflict in resolved}:
        done = {conflict.at for conflict in resolved if conflict.at.root == root}
        for conflict in resolved:
            if conflict.at in done:
                _remove_entries(tree, conflict)
        _save(tree, root, [c for c in load(tree, root) if c.at not in done])


def keep(tree: WorkingTree, conflict: Conflict, label: str) -> None:
    """
    Delete every entry of a conflict except one candidate's, as the user would.
    """
    for candidate, entry in _entries(tree, conflict):
        if candidate.label != label:
            entry.unlink(missing_ok=True)


def decision(tree: WorkingTree, conflict: Conflict) -> Candidate | None:
    """
    Read the user's decision from which entries are left.

    Returns
    -------
    Candidate or None
        The one candidate left, or None while every candidate is still present.

    Raises
    ------
    ConflictError
        If no entry is left, or several but not all are.
    """
    left = [
        candidate
        for candidate, entry in _entries(tree, conflict)
        if entry.exists() or entry.is_symlink()
    ]
    if len(left) == len(conflict.candidates):
        return None
    if len(left) != 1:
        raise ConflictError(
            f"{conflict.describe()}: {len(left)} candidates are left where exactly "
            "one should be; run `conflicts` to put them all back"
        )
    return left[0]
