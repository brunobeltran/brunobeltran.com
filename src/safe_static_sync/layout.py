"""
Where each thing lives on this computer's disk.

The layout is specified in the package docstring under "Layout"; this module is the one
place that turns it into paths, and touches no file.
"""

import dataclasses
from pathlib import Path

from safe_static_sync.config import Config
from safe_static_sync.history import Blob
from safe_static_sync.identifiers import LivePath

_HISTORY_DIR_NAME = ".history"
_CONFLICTS_DIR_NAME = "conflicts"
_QUARANTINE_DIR_NAME = "quarantine"


@dataclasses.dataclass(frozen=True, kw_only=True)
class Layout:
    """
    The paths of one project's working tree.
    """

    config: Config

    @property
    def cache(self) -> Path:
        """
        The file holding this computer's copy of the history.
        """
        return self.config.base / self.config.history_name

    def root(self, root: str) -> Path:
        """
        Give the folder the user works in for one root.
        """
        return self.config.base / root

    def history(self, root: str) -> Path:
        """
        Give the folder holding a root's blobs, conflicts and quarantine.
        """
        return self.root(root) / _HISTORY_DIR_NAME

    def conflicts(self, root: str) -> Path:
        """
        Give the folder that lists a root's pending conflicts.
        """
        return self.history(root) / _CONFLICTS_DIR_NAME

    def quarantine(self, root: str) -> Path:
        """
        Give the folder for a root's bytes that are not a version of anything.
        """
        return self.history(root) / _QUARANTINE_DIR_NAME

    def blob(self, blob: Blob) -> Path:
        """
        Give the file that holds a blob's bytes on this computer.
        """
        return self.history(blob.root) / blob.name

    def live(self, at: LivePath) -> Path:
        """
        Give the place in the working tree where a live path appears.
        """
        return self.root(at.root) / at.path
