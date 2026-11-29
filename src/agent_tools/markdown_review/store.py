"""
Keep review messages beside the Markdown, in one immutable JSON file each.
"""

import hashlib
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

from pydantic import AwareDatetime, BaseModel, ValidationError

_CONTEXT_LENGTH = 32


class ReviewError(ValueError):
    """
    A selection, message, or sidecar cannot be used as submitted.
    """


class StaleRevisionError(ReviewError):
    """
    The Markdown changed since the reviewer loaded it.
    """


class Location(TypedDict):
    """
    A half-open range of UTF-8 byte offsets in the current Markdown.
    """

    start: int
    end: int


class Anchor(BaseModel):
    """
    The range, selected source, and surrounding text when a thread began.
    """

    revision: str
    start: int
    end: int
    quote: str
    prefix: str
    suffix: str


class Comment(BaseModel):
    """
    A thread starter or a reply to one earlier message.
    """

    id: str
    thread: str
    parent: str | None
    author: str
    body: str
    created_at: AwareDatetime
    anchor: Anchor | None = None


def revision(source: bytes) -> str:
    """
    Identify the exact bytes a reviewer saw.
    """
    return hashlib.sha256(source).hexdigest()


def make_anchor(source: bytes, expected: str, start: int, end: int) -> Anchor:
    """
    Check a submitted range and capture its exact source and surrounding context.
    """
    current = revision(source)
    if expected != current:
        raise StaleRevisionError(
            "The Markdown changed. Reload it and select the text again."
        )
    if not 0 <= start < end <= len(source):
        raise ReviewError("Select a nonempty range in the Markdown.")
    try:
        quote = source[start:end].decode("utf-8")
        prefix = source[:start].decode("utf-8")[-_CONTEXT_LENGTH:]
        suffix = source[end:].decode("utf-8")[:_CONTEXT_LENGTH]
    except UnicodeDecodeError as error:
        raise ReviewError("The selection splits a Unicode character.") from error
    if not quote.strip():
        raise ReviewError("Select some text in the Markdown.")
    return Anchor(
        revision=current,
        start=start,
        end=end,
        quote=quote,
        prefix=prefix,
        suffix=suffix,
    )


def _unique_index(haystack: bytes, needle: bytes) -> int:
    index = haystack.find(needle)
    return -1 if index < 0 or haystack.find(needle, index + 1) >= 0 else index


def locate(anchor: Anchor, source: bytes, current: str) -> Location | None:
    """
    Recover a current location when the exact range or unique context still matches.
    """
    quote = anchor.quote.encode()
    if not quote:
        return None
    if anchor.revision == current:
        if source[anchor.start : anchor.end] != quote:
            return None
        return Location(start=anchor.start, end=anchor.end)

    prefix = anchor.prefix.encode()
    suffix = anchor.suffix.encode()
    context_index = _unique_index(source, prefix + quote + suffix)
    if context_index >= 0:
        start = context_index + len(prefix)
        return Location(start=start, end=start + len(quote))

    start = _unique_index(source, quote)
    if start < 0:
        return None
    end = start + len(quote)
    if (prefix and source[:start].endswith(prefix)) or (
        suffix and source[end:].startswith(suffix)
    ):
        return Location(start=start, end=end)
    return None


class Store:
    """
    The comment history for one Markdown file.
    """

    def __init__(self, document: Path) -> None:
        self.folder = document.with_name(document.name + ".comments")

    def _check_folder(self) -> None:
        if self.folder.is_symlink() or (
            self.folder.exists() and not self.folder.is_dir()
        ):
            raise ReviewError(f"The sidecar must be a directory: {self.folder.name}.")

    def read(self) -> list[Comment]:
        """
        Load messages in chronological order, breaking ties by ID.
        """
        self._check_folder()
        messages = []
        for path in sorted(self.folder.glob("*.json")):
            if path.is_symlink() or not path.is_file():
                raise ReviewError(f"The review message must be a file: {path.name}.")
            try:
                message = Comment.model_validate_json(path.read_bytes())
            except ValidationError as error:
                raise ReviewError(f"Invalid review message in {path.name}.") from error
            if message.id != path.stem:
                raise ReviewError(f"The comment ID does not match {path.name}.")
            messages.append(message)
        return sorted(messages, key=lambda message: (message.created_at, message.id))

    def append(
        self,
        author: str,
        body: str,
        *,
        anchor: Anchor | None = None,
        parent: str | None = None,
    ) -> Comment:
        """
        Save a new thread or reply without changing any existing message.
        """
        if not author.strip() or not body.strip():
            raise ReviewError("Enter an author and a comment.")
        if (anchor is None) == (parent is None):
            raise ReviewError("A message must have a selection or a reply target.")
        identifier = uuid.uuid4().hex
        thread = identifier
        if parent is not None:
            original = next(
                (message for message in self.read() if message.id == parent), None
            )
            if original is None:
                raise ReviewError("The comment you are replying to no longer exists.")
            thread = original.thread
        message = Comment(
            id=identifier,
            thread=thread,
            parent=parent,
            author=author.strip(),
            body=body.strip(),
            created_at=datetime.now(UTC),
            anchor=anchor,
        )
        self._check_folder()
        self.folder.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=self.folder, mode="w", encoding="utf-8", delete_on_close=False
        ) as draft:
            draft.write(message.model_dump_json(indent=2) + "\n")
            draft.close()
            self.folder.joinpath(f"{identifier}.json").hardlink_to(draft.name)
        return message
