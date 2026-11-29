"""
Reading the ``[tool.safe-static-sync]`` table of the nearest ``pyproject.toml``.
"""

import tomllib
from pathlib import Path
from typing import Annotated, Literal

import pydantic

from safe_static_sync.errors import SafeStaticSyncError

RESERVED_REMOTE_NAME = "local"
"""
The label conflicts use for this computer's working tree, which no remote may take.
"""

DEFAULT_LEASE_SECONDS = 900.0
"""
How long a lock lease lasts when a remote's settings do not say.
"""


class ConfigError(SafeStaticSyncError):
    """
    The configuration is missing or does not make sense.
    """


KEYS_BY_FIELD = {
    "history_name": "history",
}
"""
Fields whose key in ``pyproject.toml`` is not simply their name with hyphens.
"""


def _key(field_name: str) -> str:
    return KEYS_BY_FIELD.get(field_name, field_name.replace("_", "-"))


class Settings(pydantic.BaseModel):
    """
    What every table of the configuration has in common.

    Keys are spelled with hyphens in ``pyproject.toml``, a key that is not a field is an
    error, and nothing changes after it has been read.
    """

    model_config = pydantic.ConfigDict(
        frozen=True, extra="forbid", alias_generator=_key, populate_by_name=True
    )


class DirectoryRemote(Settings):
    """
    Settings of a remote that is a folder on this computer or a mounted drive.

    ``path`` is absolute: a relative one in the configuration is taken from the folder
    of ``pyproject.toml``, and ``~`` is expanded.
    """

    type: Literal["directory"] = "directory"
    path: Path
    lease_seconds: float = DEFAULT_LEASE_SECONDS

    @pydantic.field_validator("path")
    @classmethod
    def _make_absolute(cls, path: Path, info: pydantic.ValidationInfo) -> Path:
        project_dir: Path = (info.context or {}).get("project_dir", Path.cwd())
        return project_dir / path.expanduser()


class S3DynamoDBRemote(Settings):
    """
    Settings of a remote made of an S3 bucket and a DynamoDB lock table.

    ``prefix`` is put before every object key. A ``region`` of None leaves the choice to
    the AWS configuration of whoever runs the command.
    """

    type: Literal["s3-dynamodb"] = "s3-dynamodb"
    bucket: str
    lock_table: str
    prefix: str = ""
    region: str | None = None
    lease_seconds: float = DEFAULT_LEASE_SECONDS


type RemoteSettings = Annotated[
    DirectoryRemote | S3DynamoDBRemote, pydantic.Field(discriminator="type")
]
"""
The settings of one remote; its ``type`` says which kind, as in the configuration.
"""


class Config(Settings):
    """
    One project's settings, with every path made absolute.

    ``default_remote`` is the name of the remote commands use when none is named. The
    history's file name is the ``history`` key of the configuration.
    """

    project_dir: Path
    base: Path
    roots: tuple[str, ...]
    history_name: str = ".history.jsonl"
    default_remote: str | None = None
    remotes: dict[str, RemoteSettings] = {}

    @pydantic.field_validator("base")
    @classmethod
    def _make_absolute(cls, base: Path, info: pydantic.ValidationInfo) -> Path:
        project_dir: Path = info.data["project_dir"]
        return project_dir / base

    @pydantic.field_validator("remotes")
    @classmethod
    def _refuse_reserved_name(
        cls, remotes: dict[str, RemoteSettings]
    ) -> dict[str, RemoteSettings]:
        if RESERVED_REMOTE_NAME in remotes:
            raise ValueError(f"a remote may not be named {RESERVED_REMOTE_NAME!r}")
        return remotes

    def remote_name(self, requested: str | None = None) -> str:
        """
        Choose the remote to talk to: the one asked for, else the default.

        With neither, a project that defines exactly one remote uses that one.

        Raises
        ------
        ConfigError
            If no remote is defined, the name is unknown, or several are defined and
            none is asked for or set as the default.
        """
        if not self.remotes:
            raise ConfigError(
                "no remote is defined; add a [tool.safe-static-sync.remotes.NAME] table"
            )
        name = requested or self.default_remote
        if name is None and len(self.remotes) == 1:
            name = next(iter(self.remotes))
        if name is None:
            raise ConfigError(
                "several remotes are defined; set `default-remote` to pick one"
            )
        if name not in self.remotes:
            raise ConfigError(f"no remote named {name!r} is defined")
        return name


def find_pyproject(start: Path) -> Path:
    """
    Find the nearest ``pyproject.toml`` at or above ``start`` that configures this tool.

    Raises
    ------
    ConfigError
        If there is none.
    """
    for folder in (start, *start.parents):
        candidate = folder / "pyproject.toml"
        if candidate.is_file():
            table = tomllib.loads(candidate.read_text()).get("tool", {})
            if "safe-static-sync" in table:
                return candidate
    raise ConfigError(
        f"no pyproject.toml with a [tool.safe-static-sync] table at or above {start}"
    )


def load(start: Path | None = None) -> Config:
    """
    Load the configuration that applies to ``start`` (default: the current directory).

    Raises
    ------
    ConfigError
        If no ``pyproject.toml`` at or above ``start`` configures this tool, or its
        table has a missing, misspelled or ill-typed key. The message names each.
    """
    pyproject = find_pyproject((start or Path.cwd()).resolve())
    table = tomllib.loads(pyproject.read_text())["tool"]["safe-static-sync"]
    project_dir = pyproject.parent
    try:
        return Config.model_validate(
            {**table, "project_dir": project_dir}, context={"project_dir": project_dir}
        )
    except pydantic.ValidationError as error:
        faults = "; ".join(
            f"{'.'.join(str(part) for part in fault['loc'])}: {fault['msg']}"
            for fault in error.errors()
        )
        raise ConfigError(f"{pyproject}: {faults}") from error
