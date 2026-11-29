"""
The history: its three kinds of record, their text form, and what is derived from them.

The format and its integrity rules are specified in the package docstring under "The
history".
"""

import json
from collections.abc import Iterable, Iterator
from typing import Annotated, Any, Literal

import pydantic

from safe_static_sync.errors import SafeStaticSyncError
from safe_static_sync.identifiers import LivePath


class HistoryError(SafeStaticSyncError):
    """
    A history breaks an integrity rule, or a line of one cannot be read.
    """


class RecordModel(pydantic.BaseModel):
    """
    What the three kinds of record share: they never change and have no spare keys.
    """

    model_config = pydantic.ConfigDict(frozen=True, extra="forbid")


class Blob(RecordModel):
    """
    Bytes were stored for the first time in a root.

    ``name`` is the file's path inside the root's history folder, and ``mtime_ns`` the
    mtime that lets a local copy be recognised without hashing it.
    """

    kind: Literal["blob"] = "blob"
    uuid: str
    root: str
    sha: str
    size: int
    mtime_ns: int
    name: str

    @property
    def key(self) -> str:
        """
        The remote key the bytes are stored under.
        """
        return f"{self.root}/.history/{self.name}"


class Version(RecordModel):
    """
    A live path became a blob, or was deleted when ``sha`` is None.

    ``prev`` names the versions of the same path that this one supersedes: none for the
    first, one normally, two for a merge.
    """

    kind: Literal["version"] = "version"
    uuid: str
    root: str
    path: str
    ext: str
    sha: str | None
    prev: tuple[str, ...]

    @property
    def at(self) -> LivePath:
        """
        The live path this version belongs to.
        """
        return LivePath(root=self.root, path=self.path)


class Scrub(RecordModel):
    """
    A blob's bytes were destroyed.

    ``version`` is the uuid the user named when asking; every other version that shared
    the blob lost its bytes too.
    """

    kind: Literal["scrub"] = "scrub"
    uuid: str
    root: str
    sha: str
    version: str


type Record = Blob | Version | Scrub
"""
Any one line of a history.
"""

_RECORD: pydantic.TypeAdapter[Blob | Version | Scrub] = pydantic.TypeAdapter(
    Annotated[Blob | Version | Scrub, pydantic.Field(discriminator="kind")]
)


def record_to_json(record: Record) -> str:
    """
    Give the canonical one-line text of a record: keys sorted, no trailing newline.
    """
    fields = record.model_dump(mode="json")
    return json.dumps(fields, sort_keys=True, ensure_ascii=False)


def record_from_json(line: str) -> Record:
    """
    Parse one line of a history.

    Raises
    ------
    HistoryError
        If the line is not JSON, its ``kind`` is unknown, or its fields are not
        that kind's.
    """
    try:
        return _RECORD.validate_json(line)
    except pydantic.ValidationError as error:
        raise HistoryError(f"not a history record: {line}") from error


class History:
    """
    A set of records with the lookups the rest of the package needs.

    Adding a record is the only way to change a history.
    :py:meth:`~safe_static_sync.history.History.add` refuses a second record under a
    taken key and :py:meth:`~safe_static_sync.history.History.head` refuses a path with
    two heads; every other integrity rule is checked only by
    :py:meth:`~safe_static_sync.history.History.problems` and
    :py:meth:`~safe_static_sync.history.History.validate`.
    """

    def __init__(self, records: Iterable[Record] = ()) -> None:
        self._blobs: dict[tuple[str, str], Blob] = {}
        self._versions: dict[str, Version] = {}
        self._scrubs: dict[tuple[str, str], Scrub] = {}
        self._versions_at: dict[LivePath, list[Version]] = {}
        for record in records:
            self.add(record)

    @classmethod
    def parse(cls, text: str) -> History:
        """
        Read a history from its text form, without checking its integrity rules.

        Raises
        ------
        HistoryError
            If a line is not a history record.
        """
        return cls(record_from_json(line) for line in text.splitlines() if line.strip())

    def serialize(self) -> str:
        """
        Give the canonical text: one record per line, sorted by ``(uuid, kind)``.
        """
        return "".join(record_to_json(record) + "\n" for record in self.records())

    def records(self) -> list[Record]:
        """
        List every record in canonical order.
        """
        everything: list[Record] = [*self.blobs(), *self.versions(), *self.scrubs()]
        return sorted(everything, key=lambda record: (record.uuid, record.kind))

    def blobs(self) -> list[Blob]:
        """
        List every blob record, including those whose bytes were scrubbed.
        """
        return list(self._blobs.values())

    def versions(self) -> list[Version]:
        """
        List every version record.
        """
        return list(self._versions.values())

    def scrubs(self) -> list[Scrub]:
        """
        List every scrub record.
        """
        return list(self._scrubs.values())

    def copy(self) -> History:
        """
        Give an independent history holding the same records.
        """
        return History(self.records())

    def _table_and_key(self, record: Record) -> tuple[dict[Any, Any], Any]:
        if isinstance(record, Version):
            return self._versions, record.uuid
        table = self._blobs if isinstance(record, Blob) else self._scrubs
        return table, (record.root, record.sha)

    def add(self, record: Record) -> None:
        """
        Add a record; adding one that is already present changes nothing.

        Raises
        ------
        HistoryError
            If a different record already holds the same key.
        """
        table, key = self._table_and_key(record)
        existing = table.get(key)
        if existing is not None and existing != record:
            raise HistoryError(f"two different {record.kind} records share key {key}")
        table[key] = record
        if existing is None and isinstance(record, Version):
            self._versions_at.setdefault(record.at, []).append(record)

    def __contains__(self, record: Record) -> bool:
        """
        Tell whether exactly this record is in the history.
        """
        table, key = self._table_and_key(record)
        return table.get(key) == record

    def contains_all(self, other: History) -> bool:
        """
        Tell whether every record of ``other`` is in this history.
        """
        return all(record in self for record in other.records())

    def latest_uuid(self) -> str | None:
        """
        Give the greatest uuid in the history, or None for an empty history.
        """
        return max((record.uuid for record in self.records()), default=None)

    def has_blob(self, root: str, sha: str) -> bool:
        """
        Tell whether these bytes were ever stored in a root, scrubbed or not.
        """
        return (root, sha) in self._blobs

    def blob(self, root: str, sha: str) -> Blob:
        """
        Give the record of bytes stored in a root.

        Raises
        ------
        KeyError
            If the root never stored those bytes.
        """
        return self._blobs[root, sha]

    def version(self, uuid: str) -> Version | None:
        """
        Find a version by its full uuid.
        """
        return self._versions.get(uuid)

    def is_scrubbed(self, root: str, sha: str | None) -> bool:
        """
        Tell whether a blob's bytes have been destroyed.

        A ``sha`` of None, which is a deletion, is never scrubbed.
        """
        return (root, sha) in self._scrubs

    def stored_blobs(self) -> list[Blob]:
        """
        List the blobs whose bytes still exist.
        """
        return [b for b in self.blobs() if not self.is_scrubbed(b.root, b.sha)]

    def blob_named(self, root: str, name: str) -> Blob | None:
        """
        Find the blob stored under a name inside a root's history folder.
        """
        matches = (b for b in self.blobs() if b.root == root and b.name == name)
        return next(matches, None)

    def live_paths(self) -> list[LivePath]:
        """
        List every live path that has ever had a version, deleted ones included.
        """
        return sorted(self._versions_at)

    def versions_of(self, at: LivePath) -> list[Version]:
        """
        List every version of one live path, oldest upload first.
        """
        return sorted(self._versions_at.get(at, []), key=lambda version: version.uuid)

    def heads(self, at: LivePath) -> list[Version]:
        """
        List the versions of a path that no other version supersedes.

        A valid history has exactly one; two means histories were combined without a
        merge version.
        """
        versions = self.versions_of(at)
        superseded = {uuid for version in versions for uuid in version.prev}
        return [version for version in versions if version.uuid not in superseded]

    def head(self, at: LivePath) -> Version | None:
        """
        Give the current version of a path, or None if it never had one.

        Raises
        ------
        HistoryError
            If the path has more than one head.
        """
        heads = self.heads(at)
        if len(heads) > 1:
            raise HistoryError(f"{at} has {len(heads)} heads")
        return heads[0] if heads else None

    def head_uuid(self, at: LivePath) -> str | None:
        """
        Give the uuid of a path's current version, or None if it never had one.
        """
        head = self.head(at)
        return head.uuid if head else None

    def current_blob(self, at: LivePath) -> Blob | None:
        """
        Give the blob a path currently shows.

        None means there is nothing to show: the path is deleted, was never
        published, or its bytes were scrubbed.
        """
        head = self.head(at)
        if head is None or head.sha is None or self.is_scrubbed(at.root, head.sha):
            return None
        return self.blob(at.root, head.sha)

    def for_file(self, at: LivePath) -> Iterator[Version]:
        """
        Walk a path's versions from its head back to its first, newest first.
        """
        reachable: dict[str, Version] = {}
        frontier = self.heads(at)
        while frontier:
            version = frontier.pop()
            if version.uuid not in reachable:
                reachable[version.uuid] = version
                frontier.extend(self._versions[uuid] for uuid in version.prev)
        yield from sorted(reachable.values(), key=lambda v: v.uuid, reverse=True)

    def _version_problems(self, version: Version) -> Iterator[str]:
        label = f"version {version.uuid}"
        if version.sha is not None and not self.has_blob(version.root, version.sha):
            yield f"{label} names a sha with no blob record in root {version.root}"
        for uuid in version.prev:
            parent = self._versions.get(uuid)
            if parent is None:
                yield f"{label} supersedes unknown version {uuid}"
            elif parent.at != version.at:
                yield f"{label} supersedes a version of another path"

    def problems(self) -> list[str]:
        """
        List every integrity rule the history breaks; an empty list means it is valid.
        """
        found: list[str] = []
        for version in self.versions():
            found.extend(self._version_problems(version))
        for at in self.live_paths():
            count = len(self.heads(at))
            if count != 1:
                found.append(f"{at} has {count} heads")
        names = [(blob.root, blob.name) for blob in self.blobs()]
        if len(names) != len(set(names)):
            found.append("two blobs share one file name")
        found.extend(
            f"scrub {scrub.uuid} names a sha with no blob record"
            for scrub in self.scrubs()
            if not self.has_blob(scrub.root, scrub.sha)
        )
        return found

    def validate(self) -> None:
        """
        Refuse a history that breaks an integrity rule.

        Raises
        ------
        HistoryError
            Naming every rule broken.
        """
        found = self.problems()
        if found:
            raise HistoryError("invalid history: " + "; ".join(found))
