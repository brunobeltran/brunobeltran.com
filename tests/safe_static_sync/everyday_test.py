"""
Publishing, pulling and conflicts, as one or two laptops would meet them.
"""

import json
from pathlib import Path

import pytest

from safe_static_sync.backends.directory import DirectoryLock
from safe_static_sync.history import History
from safe_static_sync.identifiers import LivePath
from tests.safe_static_sync.laptop import HistoryReader, Laptop, LaptopFactory


def test_status_and_dry_run_report_without_touching_anything(
    laptop: LaptopFactory, remotes: Path
) -> None:
    a = laptop("a")
    a.replace("files/cv.txt", "cv v1")
    a.replace("images/me.txt", "portrait")

    assert "changed files/cv.txt: new bytes" in a.run("status")
    out = a.run("sync", "--dry-run")

    assert "publish images/me.txt" in out
    assert "publish files/cv.txt" in out
    assert not remotes.exists()
    assert not (a.site / "files/cv.txt").is_symlink()
    assert not (a.site / ".history.jsonl").exists()


def test_one_laptop_publishes_and_another_receives(
    laptop: LaptopFactory, remotes: Path, remote_history: HistoryReader
) -> None:
    a, b = laptop("a"), laptop("b")
    a.replace("files/cv.txt", "cv v1")
    a.replace("images/talks/slide.txt", "slide")

    out = a.run("sync")
    assert out.count("uploaded ") == 2
    assert (remotes / "x/files/cv.txt").read_text() == "cv v1"
    assert (a.site / ".history.jsonl").read_text() == remote_history().serialize()

    out = b.run("sync")
    assert "nothing to publish" in out
    assert out.count("downloaded ") == 2
    assert b.read("images/talks/slide.txt") == "slide"
    assert (b.site / "images/talks/slide.txt").is_symlink()
    assert "nothing to publish" in a.run("sync")


def test_the_published_history_is_canonical_text(
    laptop: LaptopFactory, remotes: Path
) -> None:
    a = laptop("a")
    a.replace("files/b.txt", "b")
    a.replace("files/a.txt", "a")
    a.run("sync")

    text = (remotes / "x/.history.jsonl").read_text()
    order = [(r["uuid"], r["kind"]) for r in map(json.loads, text.splitlines())]
    assert order == sorted(order)
    assert History.parse(text).serialize() == text


def test_replacing_deleting_and_copying_store_each_bytes_once(
    laptop: LaptopFactory, remotes: Path, remote_history: HistoryReader
) -> None:
    a = laptop("a")
    a.replace("files/cv.txt", "v1")
    a.run("sync")
    a.replace("files/cv.txt", "v2")
    a.replace("files/copy.txt", "v1")
    a.run("sync")
    (a.site / "files/copy.txt").unlink()
    a.run("sync")

    history = remote_history()
    copy = LivePath(root="files", path="copy.txt")
    assert len(history.blobs()) == 2
    assert [v.sha is None for v in history.versions_of(copy)] == [False, True]
    assert (remotes / "x/files/cv.txt").read_text() == "v2"
    assert not (remotes / "x/files/copy.txt").exists()
    assert len(a.run("history", "files/cv.txt").splitlines()) == 2
    assert "everything checks out" in a.run("verify")


def test_a_published_file_cannot_be_overwritten_through_its_link(
    laptop: LaptopFactory,
) -> None:
    a = laptop("a")
    a.replace("files/cv.txt", "cv v1")
    a.run("sync")

    with pytest.raises(PermissionError):
        (a.site / "files/cv.txt").write_text("scribbled over history")
    assert "no local changes" in a.run("status")


def test_a_file_already_published_elsewhere_is_simply_linked(
    laptop: LaptopFactory, remote_history: HistoryReader
) -> None:
    a, b = laptop("a"), laptop("b")
    a.replace("files/cv.txt", "v1")
    a.run("sync")
    b.replace("files/cv.txt", "v1")
    b.run("sync")

    assert (b.site / "files/cv.txt").is_symlink()
    assert len(remote_history().versions()) == 1


def conflicted(laptop: LaptopFactory) -> tuple[Laptop, Laptop]:
    a, b = laptop("a"), laptop("b")
    a.replace("files/cv.txt", "v1")
    a.run("sync")
    b.run("sync")
    a.replace("files/cv.txt", "from a")
    a.run("sync")
    b.replace("files/cv.txt", "from b")
    return a, b


def test_a_conflict_from_start_to_finish(laptop: LaptopFactory, remotes: Path) -> None:
    a, b = conflicted(laptop)
    b.replace("files/extra.txt", "new on b")
    folder = b.conflicts()

    out = b.run("sync", "--dry-run")
    assert "conflict files/cv.txt (sync: local / x)" in out
    assert "1 conflict(s) need a decision" in out
    assert not folder.exists()
    assert not (remotes / "x/files/extra.txt").exists()

    assert "publish files/extra.txt" in b.run("sync")
    assert (remotes / "x/files/extra.txt").read_text() == "new on b"
    assert (remotes / "x/files/cv.txt").read_text() == "from a"
    assert sorted(p.name for p in folder.iterdir()) == [
        "conflicts.json",
        "cv-local.txt",
        "cv-x.txt",
    ]
    assert (folder / "cv-local.txt").read_text() == "from b"
    assert (folder / "cv-x.txt").read_text() == "from a"
    assert b.read("files/cv.txt") == "from b"
    assert "pending conflict files/cv.txt" in b.run("status")
    assert "no pending conflict has a decision yet" in b.run("resolve")
    assert "1 conflict(s) need a decision" in b.run("sync")

    (folder / "cv-x.txt").unlink()
    assert "keep local" in b.run("resolve", "--dry-run")
    assert (remotes / "x/files/cv.txt").read_text() == "from a"

    b.run("resolve")
    assert (remotes / "x/files/cv.txt").read_text() == "from b"
    assert not folder.exists()

    a.run("sync")
    assert a.read("files/cv.txt") == "from b"
    history = a.run("history", "files/cv.txt").splitlines()
    assert len(history) == 3
    assert history == sorted(history, reverse=True)
    assert "everything checks out" in a.run("verify")


def test_keeping_the_remote_sets_the_local_bytes_aside(
    laptop: LaptopFactory, remotes: Path, remote_history: HistoryReader
) -> None:
    _, b = conflicted(laptop)
    b.run("sync")
    (b.conflicts() / "cv-local.txt").unlink()
    b.run("resolve")

    assert b.read("files/cv.txt") == "from a"
    assert (b.site / "files/.history/quarantine/cv.txt").read_text() == "from b"
    assert len(remote_history().versions()) == 2


def test_a_decision_can_be_typed_instead(laptop: LaptopFactory, remotes: Path) -> None:
    _, b = conflicted(laptop)
    b.run("sync")
    b.run("resolve", "-i", answers=("local",))
    assert (remotes / "x/files/cv.txt").read_text() == "from b"


def test_a_conflict_whose_remote_side_moved_again_must_be_decided_again(
    laptop: LaptopFactory, remotes: Path
) -> None:
    a, b = conflicted(laptop)
    b.run("sync")
    a.replace("files/cv.txt", "from a again")
    a.run("sync")
    folder = b.conflicts()
    (folder / "cv-local.txt").unlink()

    assert "changed again on the remote; decide again" in b.run("resolve")
    assert (folder / "cv-x.txt").read_text() == "from a again"
    assert (folder / "cv-local.txt").read_text() == "from b"
    assert (remotes / "x/files/cv.txt").read_text() == "from a again"

    (folder / "cv-x.txt").unlink()
    b.run("resolve")
    assert (remotes / "x/files/cv.txt").read_text() == "from b"
    assert not folder.exists()


def test_deleted_candidates_can_be_put_back(laptop: LaptopFactory) -> None:
    _, b = conflicted(laptop)
    b.run("sync")
    folder = b.conflicts()
    (folder / "cv-local.txt").unlink()
    (folder / "cv-x.txt").unlink()

    assert "candidates are left" in b.run("resolve", expect=1)
    b.run("conflicts")
    assert (folder / "cv-local.txt").read_text() == "from b"
    assert (folder / "cv-x.txt").read_text() == "from a"


def test_an_in_place_edit_of_one_path_is_a_new_version(
    laptop: LaptopFactory, remote_history: HistoryReader
) -> None:
    a = laptop("a")
    a.replace("files/notes.txt", "v1")
    a.run("sync")
    a.edit_in_place("files/notes.txt", "edited")
    a.run("sync")

    assert a.read("files/notes.txt") == "edited"
    first, second = remote_history().versions_of(
        LivePath(root="files", path="notes.txt")
    )
    assert second.prev == (first.uuid,)
    assert first.sha is not None
    original = remote_history().blob("files", first.sha)
    assert (a.site / "files/.history" / original.name).read_text() == "v1"


def test_an_in_place_edit_of_shared_bytes_asks_which_paths(
    laptop: LaptopFactory, remotes: Path
) -> None:
    a = laptop("a")
    a.replace("files/one.txt", "same")
    a.replace("files/two.txt", "same")
    a.run("sync")
    a.edit_in_place("files/one.txt", "edited")

    assert a.run("sync").count("conflict files/") == 2
    assert a.read("files/one.txt") == "same"
    a.run("resolve", "-i", answers=("1",))

    assert a.read("files/one.txt") == "edited"
    assert a.read("files/two.txt") == "same"
    assert (remotes / "x/files/one.txt").read_text() == "edited"
    assert (remotes / "x/files/two.txt").read_text() == "same"


@pytest.mark.parametrize(
    ("table", "complaint"),
    [
        (
            'type = "s4"',
            "remotes.bad: Input tag 's4' found using 'type' does not match",
        ),
        ('type = "directory"', "remotes.bad.directory.path: Field required"),
        (
            'type = "directory"\npath = "p"\nbukcet = "b"',
            "remotes.bad.directory.bukcet: Extra inputs are not permitted",
        ),
        ('type = "directory"\npath = 3', "remotes.bad.directory.path: Input"),
    ],
)
def test_a_badly_configured_remote_is_reported_not_crashed_on(
    laptop: LaptopFactory, table: str, complaint: str
) -> None:
    a = laptop("a")
    pyproject = a.site.parent / "pyproject.toml"
    good = pyproject.read_text()

    assert "no remote named 'nope'" in a.run("--remote", "nope", "sync", expect=1)
    pyproject.write_text(f"{good}\n[tool.safe-static-sync.remotes.bad]\n{table}\n")
    assert complaint in a.run("status", expect=1)


def test_provisioning_a_directory_remote_is_optional_and_repeatable(
    laptop: LaptopFactory, remotes: Path
) -> None:
    a = laptop("a")

    out = a.run("provision", "--dry-run")
    assert "remote x is absent" in out
    assert f"create the folder {remotes / 'x'}" in out
    assert not remotes.exists()

    assert "provisioned and fit for use" in a.run("provision")
    note = (remotes / "x/.created.txt").read_text()
    assert f"for a at {a.site.parent} to store the contents of site within" in note
    assert note.startswith("Created by ")
    assert note.rstrip().endswith("images, files.")

    assert "remote x is ready" in a.run("provision")
    assert (remotes / "x/.created.txt").read_text() == note
    a.replace("files/cv.txt", "v1")
    a.run("sync")
    assert "everything checks out" in a.run("verify")


def test_errors_are_one_line_and_fail_the_command(
    laptop: LaptopFactory, remotes: Path
) -> None:
    a = laptop("a")
    a.replace("files/cv.txt", "v1")
    DirectoryLock(remotes / "x", 900).acquire("someone@elsewhere")

    out = a.run("sync", expect=1).strip()
    assert out.startswith(
        "safe-static-sync: the remote is locked by someone@elsewhere since "
    )
    assert "\n" not in out
    assert "has no version" in a.run("history", "files/nope.txt", expect=1)
