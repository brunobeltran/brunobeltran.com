"""
Turn names mentioned in docstrings into links to the documentation of those names.

A name written as an inline literal in a docstring is replaced by a cross-reference
when it resolves to exactly one documented object, in this repository's built docs or
in an inventory of a package the docs link to. By default the replacements are only
listed; ``--write`` applies them::

    uv run sphinx-build -W docs site/tools
    uv run docstring-links src
    uv run docstring-links src --write

Build the docs first: the built inventory is the list of what can be linked to. A
module docstring that doubles as ``--help`` text is left alone, since a terminal
would show the link markup as it is written.
"""

import argparse
import ast
import dataclasses
import posixpath
import re
import runpy
import textwrap
import urllib.request
from collections.abc import Iterator
from pathlib import Path

from sphinx.util.inventory import InventoryFile

from agent_tools.docstring_review import Documented, documented, python_files


@dataclasses.dataclass(frozen=True, kw_only=True)
class Scope:
    """
    Where a docstring is, which decides what an unqualified name in it refers to.

    ``own_names`` are names the docstring uses for its own parameters or fields, which
    are never links.
    """

    module: str
    owner: str | None
    own_names: frozenset[str]


@dataclasses.dataclass(frozen=True, kw_only=True)
class Replacement:
    """
    One literal to be replaced, for reporting.
    """

    where: str
    literal: str
    link: str


type Inventory = dict[str, str]
"""
The role to link each documented name with, by the name's full dotted path.
"""

ROLE_BY_OBJECT_TYPE = {
    "py:module": "mod",
    "py:class": "class",
    "py:exception": "exc",
    "py:function": "func",
    "py:method": "meth",
    "py:attribute": "attr",
    "py:property": "attr",
    "py:type": "type",
    "py:data": "data",
}
"""
The role that links to each kind of object an inventory lists.
"""

ROLES_LINKED_BY_BARE_NAME = frozenset({"class", "exc", "func", "type"})
"""
Kinds of object whose bare name is distinctive enough to link from anywhere.

Methods, attributes and modules are linked only when written with their owner or when
they belong to the class or module the docstring is in.
"""

INLINE_LITERAL = re.compile(r"(?<![`:])``([A-Za-z_][\w.]*)(\(\))?``(?!`)")
"""
Matches one inline literal that looks like a name, with or without ``()``.
"""

LINE_LIMIT = 88
"""
The project's line length, which a replacement must not push a line past.
"""


def read_inventory(file: Path) -> Inventory:
    """
    Read the Python objects out of a built ``objects.inv``.
    """
    with file.open("rb") as stream:
        loaded = InventoryFile.load(stream, "", posixpath.join)
    return {
        name: ROLE_BY_OBJECT_TYPE[object_type]
        for object_type, items in loaded.items()
        if object_type in ROLE_BY_OBJECT_TYPE
        for name in items
    }


def fetch_inventories(conf: Path, cache: Path) -> Inventory:
    """
    Gather every inventory named by ``intersphinx_mapping`` in a Sphinx ``conf.py``.

    Each is downloaded once into ``cache`` and read from there afterwards.

    Raises
    ------
    ValueError
        If a mapping's address is not an ``https`` one.
    """
    mapping = runpy.run_path(str(conf))["intersphinx_mapping"]
    gathered: Inventory = {}
    cache.mkdir(parents=True, exist_ok=True)
    for name, (address, _) in mapping.items():
        if not address.startswith("https://"):
            raise ValueError(f"refusing to fetch {address}")
        file = cache / f"{name}.inv"
        if not file.is_file():
            request = urllib.request.Request(  # noqa: S310
                f"{address}/objects.inv", headers={"User-Agent": "docstring-links"}
            )
            with urllib.request.urlopen(request) as response:  # noqa: S310
                file.write_bytes(response.read())
        gathered.update(read_inventory(file))
    return gathered


def _module_name(file: Path) -> str:
    parts = list(file.with_suffix("").parts)
    parts = parts[parts.index("src") + 1 :] if "src" in parts else parts
    return ".".join(part for part in parts if part != "__init__")


def _own_names(node: Documented) -> frozenset[str]:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        arguments = node.args
        every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        return frozenset(argument.arg for argument in every)
    if isinstance(node, ast.ClassDef):
        fields = [n for n in node.body if isinstance(n, ast.AnnAssign)]
        return frozenset(f.target.id for f in fields if isinstance(f.target, ast.Name))
    return frozenset()


def resolve(
    literal: str, scope: Scope, ours: Inventory, theirs: Inventory
) -> str | None:
    """
    Give the cross-reference a literal should become, or None to leave it alone.

    Names of this repository win over outside ones. An unqualified name is tried as a
    member of the docstring's own class, then of its module, then as the only class,
    exception, function or type alias of that name anywhere in the docs. A module is
    linked only when written with its full dotted path, because a bare module name is as
    often the name of a command or a folder. Links are always written in full, since a
    docstring inherited by a subclass in another module is read from there.
    """
    if literal in scope.own_names:
        return None
    nearby = [f"{scope.module}.{scope.owner}.{literal}" if scope.owner else "", literal]
    nearby.insert(1, f"{scope.module}.{literal}")
    for name in nearby:
        is_bare_module = ours.get(name) == "mod" and "." not in literal
        if name in ours and not is_bare_module:
            return f":py:{ours[name]}:`~{name}`"
    ending = "." + literal
    matches = [name for name in ours if name.endswith(ending)]
    is_distinctive = "." in literal or all(
        ours[name] in ROLES_LINKED_BY_BARE_NAME for name in matches
    )
    if len(matches) == 1 and is_distinctive:
        return f":py:{ours[matches[0]]}:`~{matches[0]}`"
    outside = theirs.get(literal)
    if outside is not None and ("." in literal or outside == "exc"):
        return f":py:{outside}:`{literal}`"
    return None


def _literal_block_lines(lines: list[str]) -> set[int]:
    """
    Find the lines of a docstring that are literal blocks or doctests.

    Text there is shown exactly as written, so nothing in it can be a link.
    """
    skipped: set[int] = set()
    block_indent: int | None = None
    for number, line in enumerate(lines):
        indent = len(line) - len(line.lstrip())
        if block_indent is not None and (not line.strip() or indent > block_indent):
            skipped.add(number)
            continue
        block_indent = indent if line.rstrip().endswith("::") else None
        if line.lstrip().startswith((">>>", "...")):
            skipped.add(number)
    return skipped


def _is_prose(lines: list[str]) -> bool:
    indents = {len(line) - len(line.lstrip()) for line in lines}
    starts = tuple("*-=|+.>")
    is_markup = any(
        line.lstrip().startswith(starts)
        or (line.lstrip().startswith(":") and not line.lstrip().startswith(":py:"))
        for line in lines
    )
    return len(indents) == 1 and not is_markup


def _refill(lines: list[str], changed: set[int]) -> list[str]:
    """
    Re-wrap the plain paragraphs that a replacement pushed past the line limit.

    A paragraph is left as it is when it is a list, a table or anything else whose line
    breaks carry meaning.
    """
    result: list[str] = []
    start = 0
    while start < len(lines):
        end = start
        while end < len(lines) and lines[end].strip():
            end += 1
        paragraph = lines[start:end]
        too_long = any(len(line) > LINE_LIMIT for line in paragraph)
        touched = any(number in changed for number in range(start, end))
        if paragraph and too_long and touched and _is_prose(paragraph):
            indent = paragraph[0][: len(paragraph[0]) - len(paragraph[0].lstrip())]
            wrapped = textwrap.wrap(
                " ".join(line.strip() for line in paragraph),
                width=LINE_LIMIT - len(indent),
                break_long_words=False,
                break_on_hyphens=False,
            )
            paragraph = [indent + line for line in wrapped]
        result.extend(paragraph)
        result.extend(lines[end : end + 1])
        start = end + 1
    return result


def link_docstring(
    lines: list[str], scope: Scope, ours: Inventory, theirs: Inventory
) -> tuple[list[str], list[tuple[str, str]]]:
    """
    Replace the linkable literals in one docstring's lines.

    Returns
    -------
    tuple
        The new lines, and each ``(literal, link)`` pair that was replaced.
    """
    skipped = _literal_block_lines(lines)
    made: list[tuple[str, str]] = []
    changed: set[int] = set()
    result = list(lines)
    for number, line in enumerate(lines):
        if number in skipped:
            continue

        def substitute(match: re.Match[str]) -> str:
            link = resolve(match.group(1), scope, ours, theirs)
            if link is None:
                return match.group(0)
            made.append((match.group(1), link))
            return link

        result[number] = INLINE_LITERAL.sub(substitute, line)
        if result[number] != line:
            changed.add(number)
    return _refill(result, changed), made


def _scopes(file: Path, tree: ast.Module) -> Iterator[tuple[Documented, Scope]]:
    module = _module_name(file)
    for identifier, node in documented(tree, file):
        dotted = identifier.partition("::")[2]
        if isinstance(node, ast.Module):
            owner = ""
        elif isinstance(node, ast.ClassDef):
            owner = dotted
        else:
            owner = dotted.rpartition(".")[0]
        scope = Scope(module=module, owner=owner or None, own_names=_own_names(node))
        yield node, scope


def link_file(
    file: Path, ours: Inventory, theirs: Inventory
) -> tuple[str, list[Replacement]]:
    """
    Link every docstring of one source file.

    Returns
    -------
    tuple
        The file's new text, and what was replaced in it.
    """
    source = file.read_text()
    tree = ast.parse(source)
    is_help_text = "description=__doc__" in source
    lines = source.splitlines()
    replacements: list[Replacement] = []
    found = sorted(_scopes(file, tree), key=lambda pair: pair[0].body[0].lineno)
    for node, scope in reversed(found):
        if isinstance(node, ast.Module) and is_help_text:
            continue
        quoted = node.body[0]
        first, last = quoted.lineno - 1, (quoted.end_lineno or quoted.lineno) - 1
        new, made = link_docstring(lines[first : last + 1], scope, ours, theirs)
        lines[first : last + 1] = new
        where = f"{file}:{quoted.lineno}"
        replacements.extend(
            Replacement(where=where, literal=literal, link=link)
            for literal, link in made
        )
    return "\n".join(lines) + "\n", replacements


def main() -> None:
    """
    Run the ``docstring-links`` command.
    """
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("paths", nargs="+", type=Path, help="files or folders to link")
    parser.add_argument("--write", action="store_true", help="apply the replacements")
    parser.add_argument("--docs", type=Path, default=Path("docs"))
    parser.add_argument("--built", type=Path, default=Path("site/tools"))
    parser.add_argument(
        "--inventories",
        type=Path,
        default=Path("tmp/docstring-links/inventories"),
        help="where downloaded inventories are kept between runs",
    )
    arguments = parser.parse_args()
    ours = read_inventory(arguments.built / "objects.inv")
    theirs = fetch_inventories(arguments.docs / "conf.py", arguments.inventories)
    total = 0
    for file in python_files(arguments.paths):
        text, replacements = link_file(file, ours, theirs)
        for replacement in reversed(replacements):
            print(
                f"{replacement.where}: ``{replacement.literal}`` -> {replacement.link}"
            )
        total += len(replacements)
        if arguments.write and replacements:
            file.write_text(text)
    print(f"{total} link(s) {'written' if arguments.write else 'possible'}")
