"""
The commands that are rarely needed: merging two remotes, scrubbing, long runs.
"""

import time
from pathlib import Path

import pytest

from safe_static_sync.backends import LockHeldError
from safe_static_sync.backends.directory import DirectoryLock
from safe_static_sync.commands.scrub import CONFIRMATION_SENTENCE
from safe_static_sync.history import Version
from safe_static_sync.identifiers import LivePath
from safe_static_sync.session import Session
from tests.safe_static_sync.laptop import (
    HistoryReader,
    Laptop,
    LaptopFactory,
    SlowUploads,
    published,
)

CV = LivePath(root="files", path="cv.txt")


def diverged(laptop: LaptopFactory) -> tuple[Laptop, Laptop]:
    """
    Give two laptops whose remotes x and y share v1 of a file and then part ways.
    """
    a, b = laptop("a"), laptop("b")
    a.replace("files/cv.txt", "v1")
    a.run("sync")
    b.run("--remote", "y", "merge", "x")
    a.replace("files/cv.txt", "v2 on x")
    a.replace("files/only-x.txt", "x")
    a.run("sync")
    b.replace("files/cv.txt", "v3 on y")
    b.run("--remote", "y", "sync")
    return a, b


def test_merge_takes_what_is_new_and_asks_about_two_headed_paths(
    laptop: LaptopFactory, remotes: Path, remote_history: HistoryReader
) -> None:
    _, b = diverged(laptop)

    out = b.run("--remote", "y", "merge", "x", "--dry-run")
    assert "1 conflict(s)" in out
    assert not (remotes / "y/files/only-x.txt").exists()

    b.run("--remote", "y", "merge", "x")
    assert b.read("files/only-x.txt") == "x"
    assert (remotes / "y/files/only-x.txt").read_text() == "x"
    assert (remotes / "y/files/cv.txt").read_text() == "v3 on y"
    folder = b.conflicts()
    assert (folder / "cv-x.txt").read_text() == "v2 on x"
    assert (folder / "cv-y.txt").read_text() == "v3 on y"
    assert "resolve the pending conflicts" in b.run(
        "--remote", "y", "merge", "x", expect=1
    )

    (folder / "cv-y.txt").unlink()
    b.run("--remote", "y", "resolve")

    history = remote_history("y")
    assert len(published(history, CV)[0].prev) == 2
    assert len(list(history.for_file(CV))) == 4
    assert (remotes / "y/files/cv.txt").read_text() == "v2 on x"
    assert b.read("files/cv.txt") == "v2 on x"
    assert "(merge)" in b.run("history", "files/cv.txt").splitlines()[0]
    assert "everything checks out" in b.run("--remote", "y", "verify")


def test_a_cache_from_another_remote_is_refused(laptop: LaptopFactory) -> None:
    a, _ = diverged(laptop)
    out = a.run("--remote", "y", "sync", expect=1)
    assert "belongs to another history; use `merge`" in out


def published_secret(
    laptop: LaptopFactory, remote_history: HistoryReader
) -> tuple[Laptop, Laptop, Version, str]:
    a, b = laptop("a"), laptop("b")
    a.replace("files/secret.txt", "oops")
    a.replace("files/keep.txt", "fine")
    a.run("sync")
    b.run("sync")
    return a, b, *published(remote_history(), LivePath(root="files", path="secret.txt"))


def test_scrub_destroys_bytes_everywhere_but_keeps_the_records(
    laptop: LaptopFactory, remotes: Path, remote_history: HistoryReader
) -> None:
    a, b, version, sha = published_secret(laptop, remote_history)
    blob = remote_history().blob("files", sha)
    answers = (version.uuid, sha[:8], CONFIRMATION_SENTENCE)

    assert "interactive terminal" in a.run("scrub", version.uuid, expect=1)
    assert "(live)" in a.run("scrub", version.uuid, "--dry-run")
    assert (remotes / "x/files/secret.txt").exists()
    assert "scrubbed" in a.run("scrub", version.uuid, answers=answers)

    history = remote_history()
    assert history.is_scrubbed("files", sha)
    assert history.version(version.uuid) == version
    assert history.current_blob(version.at) is None
    assert not (a.site / "files/.history" / blob.name).exists()
    assert not (a.site / "files/secret.txt").exists()
    left = [p.name for p in (remotes / "x").rglob("*") if p.is_file()]
    assert not any("secret" in name for name in left)
    assert "(scrubbed)" in a.run("history", "files/secret.txt")

    assert (b.site / "files/.history" / blob.name).exists()
    b.run("sync")
    assert not (b.site / "files/.history" / blob.name).exists()
    assert not (b.site / "files/secret.txt").exists()
    assert b.read("files/keep.txt") == "fine"

    a.replace("files/again.txt", "oops")
    assert "cannot be recorded there again" in a.run("sync", expect=1)


def test_a_wrong_confirmation_destroys_nothing(
    laptop: LaptopFactory, remote_history: HistoryReader
) -> None:
    a, _, version, _ = published_secret(laptop, remote_history)

    out = a.run("scrub", version.uuid, expect=1, answers=(version.uuid, "wrong"))

    assert "nothing was destroyed" in out
    assert a.read("files/secret.txt") == "oops"
    assert remote_history().scrubs() == []


def six_files(laptop: LaptopFactory, lease: float) -> Laptop:
    a = laptop("a", lease=lease)
    for number in range(6):
        a.replace(f"files/{number}.txt", f"file {number}")
    return a


def test_a_run_longer_than_the_lease_keeps_the_lock_by_renewing(
    laptop: LaptopFactory,
    remotes: Path,
    remote_history: HistoryReader,
    slow_uploads: SlowUploads,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = six_files(laptop, lease=0.6)
    slow_uploads(0.25)
    renewals = []
    real_renew = DirectoryLock.renew

    def renew(self: DirectoryLock) -> None:
        renewals.append(time.monotonic())
        with pytest.raises(LockHeldError):
            DirectoryLock(remotes / "x", 0.6).acquire("intruder")
        real_renew(self)

    monkeypatch.setattr(DirectoryLock, "renew", renew)
    started = time.monotonic()
    a.run("sync")

    assert time.monotonic() - started > 2 * 0.6
    assert len(renewals) >= 3
    assert len(remote_history().versions()) == 6


def test_without_renewal_the_same_run_loses_the_lock_and_commits_nothing(
    laptop: LaptopFactory,
    remotes: Path,
    slow_uploads: SlowUploads,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = six_files(laptop, lease=0.6)
    slow_uploads(0.25)
    monkeypatch.setattr(Session, "keep_lock", lambda self: None)

    out = a.run("sync", expect=1)

    assert "the lock was lost before it could be renewed" in out
    assert not (remotes / "x/.history.jsonl").exists()
    assert not (a.site / ".history.jsonl").exists()
    assert not (a.site / "files/0.txt").is_symlink()
    monkeypatch.undo()
    assert "nothing to publish" in laptop("b").run("sync")


def test_one_operation_longer_than_the_lease_fails_cleanly(
    laptop: LaptopFactory, remotes: Path, slow_uploads: SlowUploads
) -> None:
    a = six_files(laptop, lease=0.3)
    slow_uploads(0.5)

    out = a.run("sync", expect=1)

    assert "the lock was lost before it could be renewed" in out
    assert not (remotes / "x/.history.jsonl").exists()
