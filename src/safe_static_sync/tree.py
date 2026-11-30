"""
Everything this package does to files in the working tree.

What each kind of file means is decided elsewhere, in :py:mod:`safe_static_sync.scan`;
this module only reads and changes them, in the layout given by
:py:mod:`safe_static_sync.layout`.
"""

import hashlib
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

from safe_static_sync.config import Config
from safe_static_sync.history import Blob, History
from safe_static_sync.identifiers import LivePath
from safe_static_sync.layout import Layout

IGNORED_FILE_NAMES = frozenset({".gitkeep"})
"""
Files that keep an otherwise empty root in git and are not content.
"""

BLOB_FILE_MODE = 0o444
"""
Read-only for everyone, so that history is not edited by accident.
"""

WRITABLE_FILE_MODE = 0o644
"""
The ordinary mode, given back to files that leave history for quarantine.
"""


def file_sha(path: Path) -> str:
    """
    Give the SHA-256 of a file's bytes as lowercase hex, reading it in pieces.
    """
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class WorkingTree:
    """
    The files of one project on this computer.
    """

    def __init__(self, config: Config) -> None:
        self.layout = Layout(config=config)
        self.roots = config.roots

    def read_cache(self) -> History:
        """
        Read this computer's copy of the history; a missing file is an empty history.
        """
        if not self.layout.cache.is_file():
            return History()
        return History.parse(self.layout.cache.read_text())

    def write_cache(self, history: History) -> None:
        """
        Replace this computer's copy of the history in one step.

        The new text is written beside the old and renamed over it, so a run that dies
        midway leaves the old cache whole.
        """
        cache = self.layout.cache
        cache.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache.with_name(cache.name + ".part")
        temporary.write_text(history.serialize())
        temporary.replace(cache)

    def live_entries(self, root: str) -> Iterator[tuple[LivePath, Path]]:
        """
        Yield what the user has in a root, with the live path of each.

        That is every file and symlink outside the history folder, except names in
        :py:data:`~safe_static_sync.tree.IGNORED_FILE_NAMES`. Symlinks are yielded as
        they are, never followed.
        """
        top = self.layout.root(root)
        if not top.is_dir():
            return
        history_name = self.layout.history(root).name
        for folder, folder_names, file_names in top.walk():
            if folder == top and history_name in folder_names:
                folder_names.remove(history_name)
            linked_folders = [n for n in folder_names if (folder / n).is_symlink()]
            for name in sorted([*file_names, *linked_folders]):
                if name not in IGNORED_FILE_NAMES:
                    entry = folder / name
                    yield (
                        LivePath(root=root, path=entry.relative_to(top).as_posix()),
                        entry,
                    )

    def linked_blob(self, root: str, entry: Path, history: History) -> Blob | None:
        """
        Give the blob an entry links to, or None if it is no link to a recorded blob.
        """
        if not entry.is_symlink():
            return None
        target = (entry.parent / entry.readlink()).resolve(strict=False)
        folder = self.layout.history(root).resolve(strict=False)
        if not target.is_relative_to(folder):
            return None
        return history.blob_named(root, target.relative_to(folder).as_posix())

    def link(self, at: LivePath, blob: Blob) -> None:
        """
        Make a live path a relative symlink to a blob, replacing whatever is there.
        """
        live = self.layout.live(at)
        target = self.layout.blob(blob).relative_to(live.parent, walk_up=True)
        if live.is_symlink() and live.readlink() == target:
            return
        live.parent.mkdir(parents=True, exist_ok=True)
        live.unlink(missing_ok=True)
        live.symlink_to(target)

    def remove_live(self, at: LivePath) -> None:
        """
        Remove a live path and any folders that emptied because of it.
        """
        live = self.layout.live(at)
        live.unlink(missing_ok=True)
        top = self.layout.root(at.root)
        for folder in live.parents:
            if folder == top or not folder.is_dir() or any(folder.iterdir()):
                break
            folder.rmdir()

    def download_path(self, blob: Blob) -> Path:
        """
        Give the place a blob is downloaded to before it has been checked.
        """
        path = self.layout.blob(blob)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path.with_name(path.name + ".part")

    def install_blob(self, blob: Blob) -> bool:
        """
        Move a finished download into place as a blob, if its bytes are right.

        Returns
        -------
        bool
            False, with the download deleted, if its sha is not the blob's.
        """
        downloaded = self.download_path(blob)
        if file_sha(downloaded) != blob.sha:
            downloaded.unlink()
            return False
        downloaded.replace(self.layout.blob(blob))
        self.seal_blob(blob)
        return True

    def adopt_blob(self, blob: Blob, source: Path) -> None:
        """
        Copy a file into place as a blob, trusting that it holds the blob's bytes.

        Unlike a download, the copy is not hashed again: the caller hashed ``source``
        when it made the blob's record.
        """
        path = self.layout.blob(blob)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, path)
        self.seal_blob(blob)

    def seal_blob(self, blob: Blob) -> None:
        """
        Give a blob's file the mtime in its record and make it read-only.

        The mtime is what later lets the file be recognised without hashing it.
        """
        path = self.layout.blob(blob)
        path.chmod(WRITABLE_FILE_MODE)
        os.utime(path, ns=(blob.mtime_ns, blob.mtime_ns))
        path.chmod(BLOB_FILE_MODE)

    def remove_blob(self, blob: Blob) -> None:
        """
        Delete a blob's file from this computer, if it is here.
        """
        self.layout.blob(blob).unlink(missing_ok=True)

    def quarantine_path(self, root: str, file_name: str) -> Path:
        """
        Choose an unused place in a root's quarantine for a file of this name.
        """
        folder = self.layout.quarantine(root)
        candidate = folder / file_name
        attempt = 1
        while candidate.exists() or candidate.is_symlink():
            attempt += 1
            candidate = folder / f"{attempt}-{file_name}"
        return candidate

    def quarantine(self, file: Path, destination: Path) -> None:
        """
        Move a file into quarantine and make it writable.

        ``destination`` comes from
        :py:meth:`~safe_static_sync.tree.WorkingTree.quarantine_path`; it is chosen
        earlier than the move so that a dry run can report it.
        """
        destination.parent.mkdir(parents=True, exist_ok=True)
        file.rename(destination)
        destination.chmod(WRITABLE_FILE_MODE)
