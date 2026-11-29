"""
Exercise Markdown review anchors and the file-per-message sidecar.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agent_tools.markdown_review.anchors import Block, render
from agent_tools.markdown_review.store import (
    ReviewError,
    StaleRevisionError,
    Store,
    locate,
    make_anchor,
    revision,
)


def block_for(blocks: dict[str, Block], text: str) -> Block:
    return next(block for block in blocks.values() if block["text"] == text)


def test_preview_offsets_use_source_bytes_and_exclude_emphasis_delimiters() -> None:
    source = "# Title\r\n\r\nA 🚀 **strong** claim.\r\n"
    raw = source.encode()
    html, blocks = render(source)
    assert "<strong>strong</strong>" in html
    block = block_for(blocks, "A 🚀 strong claim.")
    assert block["starts"][3] is None
    assert block["ends"][3] is None
    assert raw[block["starts"][2] : block["ends"][4]] == "🚀".encode()
    assert raw[block["starts"][5] : block["ends"][11]] == b"strong"


def test_equal_table_cells_map_to_distinct_source_ranges() -> None:
    source = "| A | B |\n|---|---|\n| same | same |\n"
    html, blocks = render(source)
    same = [block for block in blocks.values() if block["text"] == "same"]
    assert "<table>" in html
    assert [block["starts"][0] for block in same] == [
        source.index("same"),
        source.rindex("same"),
    ]


def test_ambiguous_hidden_markup_requests_a_source_selection() -> None:
    _, blocks = render("[x](https://example.test/xyz)yz\n\nEscaped &amp; entity.")
    assert block_for(blocks, "xyz")["starts"][0] is None
    assert block_for(blocks, "Escaped & entity.")["starts"][8] is None


def test_normalized_inline_code_cannot_anchor_to_a_hidden_link_title() -> None:
    html, blocks = render('[`foo\nbar`](<x> "bar")')
    assert "<code>foo bar</code>" in html
    assert block_for(blocks, "foo bar")["starts"][4] is None


def test_normalized_autolink_cannot_anchor_to_a_hidden_image_path() -> None:
    _, blocks = render("<https://x.test/%61>![x](<a>)")
    assert block_for(blocks, "https://x.test/a")["starts"][15] is None


def test_source_revision_and_unicode_boundaries_are_checked() -> None:
    source = "a🚀b".encode()
    with pytest.raises(StaleRevisionError):
        make_anchor(source, revision(b"old"), 1, 5)
    with pytest.raises(ReviewError, match="splits a Unicode character"):
        make_anchor(source, revision(source), 1, 4)
    anchor = make_anchor(source, revision(source), 1, 5)
    assert anchor.quote == "🚀"


def test_relocation_uses_context_and_does_not_guess_which_duplicate() -> None:
    source = b"before the selected sentence after"
    start = source.index(b"selected")
    anchor = make_anchor(source, revision(source), start, start + 8)
    moved = b"Some text added. " + source
    assert locate(anchor, moved, revision(moved)) == {
        "start": start + 17,
        "end": start + 25,
    }
    duplicated = source + b"\n\n" + source
    assert locate(anchor, duplicated, revision(duplicated)) is None
    edited = source.replace(b"selected", b"removed")
    assert locate(anchor, edited, revision(edited)) is None


def test_parallel_replies_leave_the_source_and_existing_messages_intact(
    tmp_path: Path,
) -> None:
    document = tmp_path / "doc.md"
    source = b"Review this.\r\n"
    document.write_bytes(source)
    store = Store(document)
    anchor = make_anchor(source, revision(source), 0, 6)
    root = store.append("Reviewer", "Could this be clearer?", anchor=anchor)
    root_file = store.folder / f"{root.id}.json"
    original = root_file.read_bytes()
    with ThreadPoolExecutor(2) as executor:
        left = executor.submit(store.append, "Left", "One idea", parent=root.id)
        right = executor.submit(store.append, "Right", "Another idea", parent=root.id)
        left_message, right_message = left.result(), right.result()
    nested = store.append("Reviewer", "Let's do this", parent=left_message.id)
    assert document.read_bytes() == source
    assert root_file.read_bytes() == original
    assert len(list(store.folder.iterdir())) == 4
    assert {message.thread for message in store.read()} == {root.id}
    assert nested.parent == left_message.id
    assert right_message.parent == root.id
    assert json.loads(original)["anchor"]["quote"] == "Review"


def test_sidecar_must_stay_beside_the_document(tmp_path: Path) -> None:
    document = tmp_path / "doc.md"
    store = Store(document)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    store.folder.symlink_to(elsewhere, target_is_directory=True)
    source = b"Text"
    anchor = make_anchor(source, revision(source), 0, len(source))
    with pytest.raises(ReviewError, match="sidecar must be a directory"):
        store.append("Reviewer", "Comment", anchor=anchor)
    assert not list(elsewhere.iterdir())
