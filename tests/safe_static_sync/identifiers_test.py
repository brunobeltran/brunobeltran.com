from collections.abc import Callable
from pathlib import Path

import pytest

from safe_static_sync.backends import ReadOnlyStore
from safe_static_sync.backends.directory import DirectoryStore
from safe_static_sync.history import HistoryError, record_from_json
from safe_static_sync.identifiers import LivePath, blob_name, mint_uuid


def test_uuids_sort_in_minting_order_whatever_the_clock_says() -> None:
    first = mint_uuid()
    second = mint_uuid(first)
    far_future = "f0000000-0000-7000-8000-000000000000"
    assert first < second
    assert mint_uuid(far_future) > far_future


def test_blob_names_carry_the_month_the_timestamp_and_the_flattened_path() -> None:
    uuid = "01a2216e-db78-7c3e-9b1d-2f4a6c8e0b13"
    sha = "9a02c4e1" + "0" * 56
    assert blob_name(uuid, sha, LivePath(root="files", path="a/b")) == (
        "2026-11/01a2216edb78-9a02c4e1-a-b"
    )
    assert blob_name(uuid, sha, LivePath(root="files", path="a/b.tar.gz")).endswith(
        "-a-b.tar.gz"
    )


def test_a_dry_run_store_reads_but_refuses_every_write(tmp_path: Path) -> None:
    real = DirectoryStore(tmp_path / "remote")
    source = tmp_path / "file"
    source.write_text("bytes")
    real.upload("a", source)
    guarded = ReadOnlyStore(real)

    assert guarded.stat("a") == 5
    guarded.download("a", tmp_path / "copy")
    writes: list[Callable[[], None]] = [
        lambda: guarded.upload("b", source),
        lambda: guarded.copy("a", "b"),
        lambda: guarded.delete("a"),
        lambda: guarded.destroy("a"),
    ]
    for write in writes:
        with pytest.raises(PermissionError, match="dry run"):
            write()
    assert real.stat("a") == 5
    assert real.stat("b") is None


@pytest.mark.parametrize(
    "line", ["not json", "[]", '{"kind": "nope"}', '{"kind": "version"}']
)
def test_an_unreadable_history_line_is_a_history_error(line: str) -> None:
    with pytest.raises(HistoryError, match="not a history record"):
        record_from_json(line)
