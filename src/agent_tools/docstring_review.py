"""
Prepare docstrings for review out of context, and apply the reviewer's rewrites.

A reviewer who has read the surrounding code cannot judge a docstring the way a
newcomer would, so ``bundle`` writes one Markdown file in which every documented
module, class and function stands alone under an id, and ``apply`` writes a
reviewer's replacements back by id::

    uv run docstring-review bundle src/safe_static_sync > tmp/review/bundle.md
    uv run docstring-review bundle src/safe_static_sync/cli.py > tmp/review/bundle.md
    uv run docstring-review apply tmp/review/rewrites.json

``rewrites.json`` is a list of ``{"id": ..., "docstring": ...}`` objects, where the
docstring is the new text without its quotes or indentation.
"""

import argparse
import ast
import json
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

type Documented = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
"""
A syntax node of a kind that can carry a docstring.
"""

DOCUMENTED_NODES = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
"""
The syntax node classes of :py:type:`Documented`, for ``isinstance`` checks.
"""


def documented(tree: ast.Module, path: Path) -> Iterator[tuple[str, Documented]]:
    """
    Yield every node of a module that has a docstring, with its review id.

    The id is the file path, then ``::`` and the dotted name inside the module; the
    module itself has no dotted name.
    """

    def walk(node: Documented, name: str) -> Iterator[tuple[str, Documented]]:
        if ast.get_docstring(node) is not None:
            yield (f"{path}::{name}" if name else str(path)), node
        for child in node.body:
            if isinstance(child, DOCUMENTED_NODES):
                yield from walk(child, f"{name}.{child.name}" if name else child.name)

    yield from walk(tree, "")


def _signature(source: str, node: Documented) -> str:
    if isinstance(node, ast.Module):
        return ""
    first_body_line = node.body[0].lineno
    lines = source.splitlines()[node.lineno - 1 : first_body_line - 1]
    return textwrap.dedent("\n".join(lines))


def _outline(source: str, node: ast.Module | ast.ClassDef) -> str:
    """
    Show a module or class the way the reviewer of its docstring may see it.

    That is its own statements plus each member's signature and summary line, and no
    function bodies.
    """
    parts = []
    for child in node.body:
        if isinstance(child, DOCUMENTED_NODES):
            docstring = ast.get_docstring(child) or "(no docstring)"
            summary = docstring.strip().splitlines()[0]
            parts.append(f"{_signature(source, child).strip()}\n    # {summary}")
        elif not isinstance(child, ast.Expr | ast.Import | ast.ImportFrom):
            parts.append(ast.get_source_segment(source, child) or "")
    return "\n".join(parts)


def python_files(paths: list[Path]) -> list[Path]:
    """
    Give the Python files that ``paths`` name, sorted.

    A file stands for itself, whatever its suffix, and a folder for every ``*.py`` file
    beneath it. A path that does not exist is an error, not an empty result.
    """
    missing = [path for path in paths if not path.exists()]
    if missing:
        raise FileNotFoundError(", ".join(map(str, missing)))
    return sorted(
        file
        for path in paths
        for file in ([path] if path.is_file() else path.rglob("*.py"))
    )


def bundle(paths: list[Path]) -> str:
    """
    Render every documented node under ``paths`` as one self-contained review item.
    """
    items = []
    for file in python_files(paths):
        source = file.read_text()
        for identifier, node in documented(ast.parse(source), file):
            if isinstance(node, ast.Module | ast.ClassDef):
                docstring = ast.get_docstring(node, clean=True)
                shown = f'"""\n{docstring}\n"""\n\n{_outline(source, node)}'
            else:
                shown = textwrap.dedent(
                    ast.get_source_segment(source, node, padded=True) or ""
                )
            items.append(f"## {identifier}\n\n```python\n{shown}\n```\n")
    return "\n".join(items)


def _replace(source: str, node: Documented, docstring: str) -> str:
    quoted = node.body[0]
    lines = source.splitlines(keepends=True)
    first, last = quoted.lineno - 1, (quoted.end_lineno or quoted.lineno) - 1
    indent = lines[first][: len(lines[first]) - len(lines[first].lstrip())]
    after_quotes = lines[last].rstrip("\n").rsplit('"""', 1)[1]
    body = textwrap.indent(
        docstring.strip("\n"), indent, lambda line: bool(line.strip())
    )
    new = f'{indent}"""\n{body}\n{indent}"""{after_quotes}\n'
    return "".join([*lines[:first], new, *lines[last + 1 :]])


def apply(rewrites: list[dict[str, str]]) -> list[str]:
    """
    Replace docstrings by id and list the ids that matched nothing.

    Each file is re-parsed after every replacement, because a rewrite moves the lines of
    everything below it.
    """
    unmatched = []
    for rewrite in rewrites:
        file = Path(rewrite["id"].partition("::")[0])
        source = file.read_text()
        nodes = dict(documented(ast.parse(source), file))
        node = nodes.get(rewrite["id"])
        if node is None:
            unmatched.append(rewrite["id"])
        else:
            file.write_text(_replace(source, node, rewrite["docstring"]))
    return unmatched


def main() -> None:
    """
    Run the ``docstring-review`` command.
    """
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    bundler = commands.add_parser("bundle", help="print the review file")
    bundler.add_argument("paths", nargs="+", type=Path)
    applier = commands.add_parser("apply", help="write rewrites back")
    applier.add_argument("rewrites", type=Path)
    arguments = parser.parse_args()
    if arguments.command == "bundle":
        print(bundle(arguments.paths))
        return
    unmatched = apply(json.loads(arguments.rewrites.read_text()))
    for identifier in unmatched:
        print(f"no such docstring: {identifier}", file=sys.stderr)
    sys.exit(1 if unmatched else 0)
