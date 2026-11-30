"""
A remote that is a folder on this computer or on a mounted drive.

It exists for sandboxes, tests and plain backups, and is configured as::

    [tool.safe-static-sync.remotes.backup]
    type = "directory"
    path = "/mnt/backup/site"        # relative paths are relative to pyproject.toml
    lease-seconds = 900              # optional
"""

import contextlib
import datetime
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import override

import pydantic

from safe_static_sync.backends import (
    Infrastructure,
    Lock,
    LockHeldError,
    LockLostError,
    ObjectStore,
    ProvisioningState,
)
from safe_static_sync.config import DirectoryRemote

LOCK_FILE_NAME = ".lock.json"
"""
The lock file's name inside the remote's folder.
"""

CREATED_FILE_NAME = ".created.txt"
"""
The file that holds the description given when the folder was provisioned.
"""


def _write_atomically(path: Path, source: Path | None = None, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    if source is None:
        temporary.write_text(text)
    else:
        shutil.copyfile(source, temporary)
    temporary.replace(path)


class DirectoryStore(ObjectStore):
    """
    Objects as files under one folder; a key is a path relative to it.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _path(self, key: str) -> Path:
        return self.folder / key

    @override
    def download(self, key: str, destination: Path) -> None:
        try:
            shutil.copyfile(self._path(key), destination)
        except FileNotFoundError as error:
            raise KeyError(key) from error

    @override
    def upload(self, key: str, source: Path) -> None:
        _write_atomically(self._path(key), source)

    @override
    def copy(self, source: str, destination: str) -> None:
        _write_atomically(self._path(destination), self._path(source))

    @override
    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    @override
    def destroy(self, key: str) -> None:
        self.delete(key)

    @override
    def stat(self, key: str) -> int | None:
        path = self._path(key)
        return path.stat().st_size if path.is_file() else None


class Lease(pydantic.BaseModel):
    """
    The contents of the lock file: who holds the lock, since when, and until when.

    ``token`` is a secret of the run that took the lock, which is how a run tells
    its own lease from a later one written after its own ran out.
    """

    model_config = pydantic.ConfigDict(frozen=True)

    owner: str
    since: str
    expires: float
    token: str

    @classmethod
    def read(cls, path: Path) -> Lease | None:
        """
        Read the lease in a lock file, or None if there is no such file.
        """
        try:
            return cls.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            return None

    def is_live(self) -> bool:
        """
        Tell whether the lease has yet to run out.
        """
        return self.expires > time.time()


class DirectoryLock(Lock):
    """
    A lease recorded in one JSON file, created atomically so two runs cannot both win.
    """

    def __init__(self, folder: Path, lease_seconds: float) -> None:
        self.path = folder / LOCK_FILE_NAME
        self.lease_seconds = lease_seconds
        self.token: str | None = None

    @override
    def acquire(self, owner: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        held = Lease.read(self.path)
        if held is not None and held.is_live():
            raise LockHeldError(held.owner, held.since)
        if held is not None:
            self.path.unlink(missing_ok=True)
        lease = Lease(
            owner=owner,
            since=datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            expires=time.time() + self.lease_seconds,
            token=str(uuid.uuid4()),
        )
        try:
            with self.path.open("x") as file:
                file.write(lease.model_dump_json())
        except FileExistsError:
            winner = Lease.read(self.path)
            raise LockHeldError(
                winner.owner if winner else "another run",
                winner.since if winner else "just now",
            ) from None
        self.token = lease.token

    @override
    def renew(self) -> None:
        held = Lease.read(self.path)
        if held is None or held.token != self.token or not held.is_live():
            raise LockLostError("the lock was lost before it could be renewed")
        renewed = held.model_copy(update={"expires": time.time() + self.lease_seconds})
        _write_atomically(self.path, text=renewed.model_dump_json())

    @override
    def release(self) -> None:
        held = Lease.read(self.path)
        if held is not None and held.token == self.token:
            with contextlib.suppress(FileNotFoundError):
                self.path.unlink()
        self.token = None


class DirectoryInfrastructure(Infrastructure):
    """
    The folder itself, which is all a directory remote needs.

    Provisioning is optional for this backend: the first upload creates the folder
    anyway. Doing it leaves a note in the folder saying what it is for.
    """

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    @override
    def state(self) -> ProvisioningState:
        if self.folder.is_dir():
            return ProvisioningState.READY
        exists = self.folder.exists()
        return ProvisioningState.BROKEN if exists else ProvisioningState.ABSENT

    @override
    def plan(self, description: str) -> str:
        return f"create the folder {self.folder}, with a note reading:\n{description}"

    @override
    def provision(self, description: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        note = self.folder / CREATED_FILE_NAME
        if not note.exists():
            note.write_text(description + "\n")

    @override
    def problems(self) -> list[str]:
        if not self.folder.is_dir():
            return [f"{self.folder} is not a folder"]
        if not os.access(self.folder, os.W_OK):
            return [f"{self.folder} cannot be written to"]
        return []


def open_backend(
    settings: DirectoryRemote,
) -> tuple[DirectoryStore, DirectoryLock, DirectoryInfrastructure]:
    """
    Open the folder a directory remote's settings name.
    """
    return (
        DirectoryStore(settings.path),
        DirectoryLock(settings.path, settings.lease_seconds),
        DirectoryInfrastructure(settings.path),
    )
