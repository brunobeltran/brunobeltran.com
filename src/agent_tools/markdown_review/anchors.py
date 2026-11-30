"""
Render Markdown and map unambiguous selections to UTF-8 source ranges.
"""

import re
from collections import defaultdict
from typing import TypedDict, cast

from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from markdown_it.utils import EnvType

_ENTITY = re.compile(r"&(?:#\w+|[A-Za-z][A-Za-z0-9]*);")


class Block(TypedDict):
    """
    Visible text and source byte offsets for its browser UTF-16 boundaries.

    An ambiguous boundary maps to None.
    """

    text: str
    starts: list[int | None]
    ends: list[int | None]


def _byte_offsets(text: str) -> list[int]:
    offsets = [0]
    for character in text:
        offsets.append(offsets[-1] + len(character.encode("utf-8")))
    return offsets


def _match(text: str, source: str, start: int) -> list[int | None]:
    # A character is safe to map only when left-to-right and right-to-left
    # alignments agree. Hidden syntax and repeated text can create ambiguity.
    first: list[int] = []
    index = 0
    for character in text:
        index = source.find(character, index)
        if index == -1:
            return [None] * len(text)
        first.append(index)
        index += 1

    offsets = _byte_offsets(source)
    mapped: list[int | None] = [None] * len(text)
    index = len(source)
    for position in reversed(range(len(text))):
        index = source.rfind(text[position], 0, index)
        if index == first[position]:
            mapped[position] = start + offsets[index]
    return mapped


def _boundaries(text: str, offsets: list[int | None]) -> Block:
    starts: list[int | None] = []
    ends: list[int | None] = [None]
    for character, offset in zip(text, offsets, strict=True):
        starts.append(offset)
        if ord(character) > 0xFFFF:
            starts.append(None)
            ends.append(None)
        ends.append(None if offset is None else offset + len(character.encode("utf-8")))
    starts.append(None)
    return Block(text=text, starts=starts, ends=ends)


def _visible(children: list[Token]) -> str:
    return "".join(
        "\n" if child.type in {"softbreak", "hardbreak"} else child.content
        for child in children
        if child.type in {"text", "code_inline", "softbreak", "hardbreak"}
    )


def _has_normalized_newlines_or_nulls(raw: str) -> bool:
    return "\0" in raw or "\r" in raw.replace("\r\n", "")


def _has_normalized_inline_text(tokens: list[Token], raw: str) -> bool:
    if _has_normalized_newlines_or_nulls(raw) or _ENTITY.search(raw):
        return True
    return any(
        child.markup == "autolink"
        or (child.type == "code_inline" and "\n" in token.content)
        for token in tokens
        for child in token.children or []
    )


def _annotate_inline(
    tokens: list[Token],
    raw: str,
    offset: int,
    parser: MarkdownIt,
    env: EnvType,
    blocks: dict[str, Block],
) -> None:
    renderer = cast("RendererHTML", parser.renderer)
    visible = [_visible(token.children or []) for token in tokens]
    joined = "".join(visible)
    mapped: list[int | None] = (
        [None] * len(joined)
        if _has_normalized_inline_text(tokens, raw)
        else _match(joined, raw, offset)
    )
    position = 0
    for token, text in zip(tokens, visible, strict=True):
        identifier = str(len(blocks))
        end = position + len(text)
        blocks[identifier] = _boundaries(text, mapped[position:end])
        position = end
        fragment = renderer.renderInline(token.children or [], parser.options, env)
        token.children = [
            Token(
                type="html_inline",
                tag="",
                nesting=0,
                content=f'<span data-review-block="{identifier}">{fragment}</span>',
            )
        ]


def render(source: str) -> tuple[str, dict[str, Block]]:
    """
    Render Markdown with HTML disabled and offsets for supported preview text.
    """
    parser = MarkdownIt("commonmark", {"html": False}).enable(
        ("table", "strikethrough")
    )
    env: EnvType = {}
    tokens = parser.parse(source, env)
    # Match markdown-it's CR, CRLF and LF line accounting without rewriting the
    # original bytes or treating Unicode line separators as Markdown newlines.
    lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", source)
    byte_offsets = [0]
    for line in lines:
        byte_offsets.append(byte_offsets[-1] + len(line.encode("utf-8")))

    groups: dict[tuple[int, int], list[Token]] = defaultdict(list)
    blocks: dict[str, Block] = {}
    for token in tokens:
        if token.map is None:
            continue
        first, last = token.map
        if token.type == "inline":
            groups[first, last].append(token)
        elif token.type in {"fence", "code_block"}:
            # A fence's opening line is metadata, even if it repeats code text.
            content_first = first + (token.type == "fence")
            raw = "".join(lines[content_first:last])
            text = token.content
            identifier = str(len(blocks))
            mapped: list[int | None] = (
                [None] * len(text)
                if _has_normalized_newlines_or_nulls(raw) or "\t" in raw
                else _match(text, raw, byte_offsets[content_first])
            )
            blocks[identifier] = _boundaries(text, mapped)
            token.attrSet("data-review-block", identifier)

    for (first, last), group in groups.items():
        _annotate_inline(
            group, "".join(lines[first:last]), byte_offsets[first], parser, env, blocks
        )
    return cast("RendererHTML", parser.renderer).render(
        tokens, parser.options, env
    ), blocks
