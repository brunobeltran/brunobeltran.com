"""
One configured project: its settings, its working tree, and its remotes.
"""

import dataclasses
from pathlib import Path

from safe_static_sync import config as config_module
from safe_static_sync.backends import Remote, open_remote
from safe_static_sync.config import Config
from safe_static_sync.tree import WorkingTree


@dataclasses.dataclass(frozen=True, kw_only=True)
class Project:
    """
    The settings and working tree that every command starts from.
    """

    config: Config
    tree: WorkingTree

    @classmethod
    def load(cls, start: Path | None = None) -> Project:
        """
        Load the project that ``start`` (default: the current directory) is inside.

        Raises
        ------
        ConfigError
            If no ``pyproject.toml`` at or above ``start`` configures this tool, if the
            one that does lacks a required key, or if a remote is named ``local``.
        """
        config = config_module.load(start)
        return cls(config=config, tree=WorkingTree(config))

    def remote(self, name: str | None = None) -> Remote:
        """
        Open a remote by name, or the configured default when no name is given.

        Raises
        ------
        ConfigError
            If the name is unknown, no default can be inferred, or the remote's
            table names no known backend or lacks a key its backend requires.
        """
        chosen = self.config.remote_name(name)
        return open_remote(chosen, self.config.remotes[chosen])
