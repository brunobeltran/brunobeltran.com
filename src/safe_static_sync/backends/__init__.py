"""
The two interfaces a remote must supply, and how a configured remote is opened.

A backend is a module with an ``open_backend(settings)`` function that returns an
``(ObjectStore, Lock, Infrastructure)`` triple, a settings class in ``config`` and a
branch in :py:func:`~safe_static_sync.backends.open_remote`.
"""

import abc
import dataclasses
import enum
import logging
from pathlib import Path
from typing import override

from safe_static_sync.config import DirectoryRemote, RemoteSettings
from safe_static_sync.errors import SafeStaticSyncError

logger = logging.getLogger(__name__)


class LockHeldError(SafeStaticSyncError):
    """
    Another run holds the remote's lock.
    """

    def __init__(self, owner: str, since: str) -> None:
        super().__init__(f"the remote is locked by {owner} since {since}")
        self.owner = owner
        self.since = since


class LockLostError(SafeStaticSyncError):
    """
    The lease ran out, or was taken over, before this run could renew it.
    """


class ProvisioningError(SafeStaticSyncError):
    """
    A remote's resources do not exist yet, or cannot be brought into existence.
    """


class ProvisioningState(enum.StrEnum):
    """
    How far along the resources behind a remote are.

    :py:attr:`~safe_static_sync.backends.ProvisioningState.BROKEN` means an earlier
    attempt failed partway and has to be cleaned up by hand before another can succeed.
    """

    ABSENT = "absent"
    """
    Nothing has been created.
    """

    IN_PROGRESS = "in progress"
    """
    Creation or an update is under way, here or from another computer.
    """

    READY = "ready"
    """
    Everything exists and can be provisioned over.
    """

    BROKEN = "broken"
    """
    An earlier attempt failed partway and has to be cleaned up by hand.
    """


class Infrastructure(abc.ABC):
    """
    The resources a remote's store and lock need in order to exist at all.

    Everything a backend needs to know to create them comes from its ``remotes`` table,
    so that the configuration is the only description of the remote.
    """

    @abc.abstractmethod
    def state(self) -> ProvisioningState:
        """
        Tell whether the resources exist, without changing anything.
        """

    @abc.abstractmethod
    def plan(self, description: str) -> str:
        """
        Render what provisioning would create, for a person to read first.
        """

    @abc.abstractmethod
    def provision(self, description: str) -> None:
        """
        Create whatever is missing; do nothing to what already matches.

        ``description`` records who created the resources and what for. It is
        stored with them the first time and never overwritten afterwards.

        Raises
        ------
        ProvisioningError
            If the resources are in a state that cannot be provisioned over.
        """

    @abc.abstractmethod
    def problems(self) -> list[str]:
        """
        List what is wrong with the resources; an empty list means they are fit.

        This covers their existence and settings, including any that decide what the
        remote costs to keep, and not the objects stored in them.
        """


class ObjectStore(abc.ABC):
    """
    Where a remote keeps bytes, addressed by ``/``-separated keys.

    Objects move to and from files, never through memory. Listing is deliberately
    absent: the history names every object.
    """

    @abc.abstractmethod
    def download(self, key: str, destination: Path) -> None:
        """
        Stream an object into a file.

        Raises
        ------
        KeyError
            If there is no such object.
        """

    @abc.abstractmethod
    def upload(self, key: str, source: Path) -> None:
        """
        Create or replace an object from a file.
        """

    @abc.abstractmethod
    def copy(self, source: str, destination: str) -> None:
        """
        Copy one object over another without the bytes leaving the remote.
        """

    @abc.abstractmethod
    def delete(self, key: str) -> None:
        """
        Remove an object; removing one that is absent is not an error.
        """

    @abc.abstractmethod
    def destroy(self, key: str) -> None:
        """
        Remove an object beyond recovery, with every retained generation of it.
        """

    @abc.abstractmethod
    def stat(self, key: str) -> int | None:
        """
        Give an object's size in bytes, or None if it is absent.
        """


class ReadOnlyStore(ObjectStore):
    """
    A view of another store that refuses every write.

    A dry run talks to its remote through one of these, so that a mistake in a command
    raises instead of publishing.
    """

    def __init__(self, store: ObjectStore) -> None:
        self._store = store

    @override
    def download(self, key: str, destination: Path) -> None:
        self._store.download(key, destination)

    @override
    def stat(self, key: str) -> int | None:
        return self._store.stat(key)

    def _refuse(self, key: str) -> None:
        raise PermissionError(f"a dry run tried to change {key} on the remote")

    @override
    def upload(self, key: str, source: Path) -> None:
        self._refuse(key)

    @override
    def copy(self, source: str, destination: str) -> None:
        self._refuse(destination)

    @override
    def delete(self, key: str) -> None:
        self._refuse(key)

    @override
    def destroy(self, key: str) -> None:
        self._refuse(key)


class LoggedStore(ObjectStore):
    """
    A view of another store that logs each call before passing it on.

    Reads are logged at ``DEBUG`` and changes to the remote at ``INFO``.
    """

    def __init__(self, store: ObjectStore) -> None:
        self._store = store

    @override
    def download(self, key: str, destination: Path) -> None:
        logger.debug("download %s", key)
        self._store.download(key, destination)

    @override
    def stat(self, key: str) -> int | None:
        logger.debug("stat %s", key)
        return self._store.stat(key)

    @override
    def upload(self, key: str, source: Path) -> None:
        logger.info("upload %s from %s", key, source)
        self._store.upload(key, source)

    @override
    def copy(self, source: str, destination: str) -> None:
        logger.info("copy %s over %s", source, destination)
        self._store.copy(source, destination)

    @override
    def delete(self, key: str) -> None:
        logger.info("delete %s", key)
        self._store.delete(key)

    @override
    def destroy(self, key: str) -> None:
        logger.info("destroy %s", key)
        self._store.destroy(key)


class Lock(abc.ABC):
    """
    A lease that lets one run at a time publish to a remote.

    ``lease_seconds`` is how long one acquisition or renewal lasts.
    """

    lease_seconds: float

    @abc.abstractmethod
    def acquire(self, owner: str) -> None:
        """
        Take the lock for one lease period; an expired lease may be taken over.

        Raises
        ------
        LockHeldError
            If another owner holds an unexpired lease.
        """

    @abc.abstractmethod
    def renew(self) -> None:
        """
        Start a fresh lease period for a lock this process holds.

        Succeeding is also the proof that the lock is still held, which is why it
        is called immediately before the history is published.

        Raises
        ------
        LockLostError
            If the lease already ran out or another owner took the lock.
        """

    @abc.abstractmethod
    def release(self) -> None:
        """
        Give the lock up; releasing a lock that was lost is not an error.
        """


class LoggedLock(Lock):
    """
    A view of another lock that logs each time it is taken, renewed or given up.
    """

    def __init__(self, lock: Lock) -> None:
        self._lock = lock
        self.lease_seconds = lock.lease_seconds

    @override
    def acquire(self, owner: str) -> None:
        self._lock.acquire(owner)
        logger.info("lock acquired by %s for %ss", owner, self.lease_seconds)

    @override
    def renew(self) -> None:
        self._lock.renew()
        logger.info("lock renewed")

    @override
    def release(self) -> None:
        self._lock.release()
        logger.info("lock released")


@dataclasses.dataclass(frozen=True, kw_only=True)
class Remote:
    """
    A named remote: its storage, its lock, and the resources behind both.
    """

    name: str
    store: ObjectStore
    lock: Lock
    infrastructure: Infrastructure


def open_remote(name: str, settings: RemoteSettings) -> Remote:
    """
    Open the remote that some settings describe.

    A backend's module is imported only here and only when a remote of its kind is
    opened, so a project needs the dependencies of the backends it uses and no others.
    """
    store: ObjectStore
    lock: Lock
    infrastructure: Infrastructure
    if isinstance(settings, DirectoryRemote):
        from safe_static_sync.backends import directory

        store, lock, infrastructure = directory.open_backend(settings)
    else:
        from safe_static_sync.backends import s3_dynamodb

        store, lock, infrastructure = s3_dynamodb.open_backend(settings)
    return Remote(
        name=name,
        store=LoggedStore(store),
        lock=LoggedLock(lock),
        infrastructure=infrastructure,
    )
