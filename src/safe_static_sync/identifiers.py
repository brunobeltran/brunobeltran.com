"""
The names things go by: live paths, upload-event uuids, and blob file names.
"""

import dataclasses
import datetime
import secrets
import time
import uuid as uuid_module
from pathlib import PurePosixPath


@dataclasses.dataclass(frozen=True, order=True, kw_only=True)
class LivePath:
    """
    Where a file appears to the user: a root and a ``/``-separated path inside it.

    Written ``root/path``, it is also the remote key the path's current bytes are
    published under.
    """

    root: str
    path: str

    def __str__(self) -> str:
        """
        Give ``root/path``.
        """
        return f"{self.root}/{self.path}"

    @classmethod
    def parse(cls, text: str) -> LivePath:
        """
        Read ``root/path``; everything after the first slash is the path.
        """
        root, _, path = text.partition("/")
        return cls(root=root, path=path)

    @property
    def suffix(self) -> str:
        """
        The final suffix with its dot, or ``""`` when there is none.
        """
        return PurePosixPath(self.path).suffix

    @property
    def flattened(self) -> str:
        """
        The path without its suffix, with ``-`` in place of ``/``.

        Two different paths can flatten to the same text, so this is for file names
        people read and is never parsed back.
        """
        return "-".join(PurePosixPath(self.path).with_suffix("").parts)


def timestamp_hex(uuid: str) -> str:
    """
    Give the 48-bit millisecond timestamp of a UUIDv7 as 12 hex digits.
    """
    return uuid.replace("-", "")[:12]


def month_of(uuid: str) -> str:
    """
    Give the UTC calendar month of a UUIDv7 as ``YYYY-MM``.
    """
    seconds = int(timestamp_hex(uuid), 16) / 1000
    moment = datetime.datetime.fromtimestamp(seconds, tz=datetime.UTC)
    return moment.strftime("%Y-%m")


def mint_uuid(after: str | None = None) -> str:
    """
    Make a UUIDv7 (RFC 9562) whose timestamp is later than that of ``after``.

    The clock is overridden when it has not moved past ``after``, so that uuids keep
    sorting in the order they were minted even across computers whose clocks disagree.
    """
    milliseconds = time.time_ns() // 1_000_000
    if after is not None:
        milliseconds = max(milliseconds, int(timestamp_hex(after), 16) + 1)
    value = (
        (milliseconds << 80)
        | (0x7 << 76)
        | (secrets.randbits(12) << 64)
        | (0b10 << 62)
        | secrets.randbits(62)
    )
    return str(uuid_module.UUID(int=value))


def blob_name(uuid: str, sha: str, at: LivePath) -> str:
    """
    Name a blob after the upload event and live path that first stored its bytes.

    The name is relative to the root's history folder.

    >>> at = LivePath(root="files", path="cv/me.pdf")
    >>> blob_name("01a2216e-db78-7c3e-9b1d-2f4a6c8e0b13", "9a02c4e1" + "0" * 56, at)
    '2026-11/01a2216edb78-9a02c4e1-cv-me.pdf'
    """
    stem = f"{timestamp_hex(uuid)}-{sha[:8]}-{at.flattened}"
    return f"{month_of(uuid)}/{stem}{at.suffix}"
