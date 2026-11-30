"""
Open a local Markdown review page, list its comments, or reply from the terminal.
"""

import argparse
import contextlib
import functools
import json
import secrets
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from socket import socket
from typing import override

from pydantic import BaseModel, Field, ValidationError

from agent_tools.markdown_review.anchors import render
from agent_tools.markdown_review.store import (
    Comment,
    ReviewError,
    StaleRevisionError,
    Store,
    locate,
    make_anchor,
    revision,
)

_HOST = "127.0.0.1"
_MAX_REQUEST = 256 * 1024
_ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}


class _Submission(BaseModel):
    author: str = Field(max_length=100)
    body: str = Field(max_length=32_000)
    revision: str | None = None
    start: int | None = None
    end: int | None = None
    parent: str | None = None

    def save(self, document: Path) -> Comment:
        store = Store(document)
        if self.parent is not None:
            return store.append(self.author, self.body, parent=self.parent)
        if self.revision is None or self.start is None or self.end is None:
            raise ReviewError("Select the source text you want to comment on.")
        anchor = make_anchor(document.read_bytes(), self.revision, self.start, self.end)
        return store.append(self.author, self.body, anchor=anchor)


def _comments(document: Path, source: bytes, current: str) -> list[dict[str, object]]:
    result = []
    for message in Store(document).read():
        data = message.model_dump(mode="json")
        data["location"] = (
            locate(message.anchor, source, current)
            if message.anchor is not None
            else None
        )
        result.append(data)
    return result


def _review(document: Path) -> dict[str, object]:
    source = document.read_bytes()
    text = source.decode("utf-8")
    current = revision(source)
    html, blocks = render(text)
    return {
        "filename": document.name,
        "source": text,
        "revision": current,
        "html": html,
        "blocks": blocks,
        "comments": _comments(document, source, current),
    }


class _Handler(BaseHTTPRequestHandler):
    def __init__(
        self,
        request: socket,
        client_address: tuple[str, int],
        server: ThreadingHTTPServer,
        *,
        document: Path,
        token: str,
    ) -> None:
        self.document = document
        self.token = token
        self.authority = f"{_HOST}:{server.server_port}"
        super().__init__(request, client_address, server)

    @override
    def log_message(self, format: str, *args: object) -> None:
        pass

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        self._send(status, json.dumps(payload).encode(), "application/json")

    def _error(self, status: HTTPStatus, message: str) -> None:
        self._json(status, {"error": message})

    def do_GET(self) -> None:
        """
        Serve the review page, its assets, or the current review data.
        """
        if self.headers.get("Host") != self.authority:
            self._error(
                HTTPStatus.FORBIDDEN, "Open the local URL printed by the command."
            )
        elif self.path == "/api/review":
            try:
                self._json(HTTPStatus.OK, _review(self.document))
            except (OSError, UnicodeError, ReviewError) as error:
                self._error(HTTPStatus.BAD_REQUEST, str(error))
        elif self.path in _ASSETS:
            asset, content_type = _ASSETS[self.path]
            body = files(__package__).joinpath(asset).read_bytes()
            if self.path == "/":
                body = body.replace(b"__REVIEW_TOKEN__", self.token.encode())
            self._send(HTTPStatus.OK, body, content_type)
        else:
            self._error(HTTPStatus.NOT_FOUND, "Page not found.")

    def do_POST(self) -> None:
        """
        Save one message from this server's browser page.
        """
        if (
            self.headers.get("Host") != self.authority
            or self.headers.get("Origin") != f"http://{self.authority}"
            or not secrets.compare_digest(
                self.headers.get("X-Review-Token", "").encode("latin-1"),
                self.token.encode(),
            )
        ):
            self._error(
                HTTPStatus.FORBIDDEN, "Reload the local review page before posting."
            )
            return
        if self.path != "/api/comments":
            self._error(HTTPStatus.NOT_FOUND, "Page not found.")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= _MAX_REQUEST:
                raise ReviewError("The comment is empty or too large.")
            submission = _Submission.model_validate_json(self.rfile.read(length))
            comment = submission.save(self.document)
        except StaleRevisionError as error:
            self._error(HTTPStatus.CONFLICT, str(error))
        except ValidationError:
            self._error(
                HTTPStatus.BAD_REQUEST,
                "Provide valid comment text and a selection or reply.",
            )
        except (OSError, ValueError) as error:
            self._error(HTTPStatus.BAD_REQUEST, str(error))
        else:
            self._json(HTTPStatus.CREATED, {"comment": comment.model_dump(mode="json")})


def _serve(document: Path, *, port: int, open_browser: bool) -> None:
    handler = functools.partial(
        _Handler, document=document, token=secrets.token_hex(24)
    )
    with ThreadingHTTPServer((_HOST, port), handler) as server:
        url = f"http://{_HOST}:{server.server_port}"
        print(f"Review {document.name} at {url}", flush=True)
        if open_browser:
            opener = threading.Thread(target=webbrowser.open, args=(url,), daemon=True)
            opener.start()
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()


def main() -> None:
    """
    Run the browser review server or work with its threads from the terminal.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path, help="path to a UTF-8 Markdown file")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--list", action="store_true", help="print messages as JSON for an agent"
    )
    modes.add_argument(
        "--reply", metavar="ID", help="reply to a message ID from --list"
    )
    parser.add_argument("--author", help="author name for --reply")
    parser.add_argument("--message", help="reply text (reads stdin when omitted)")
    parser.add_argument(
        "--port", type=int, default=0, help="local port (default: pick a free port)"
    )
    parser.add_argument(
        "--no-open", action="store_true", help="print the URL without opening it"
    )
    args = parser.parse_args()
    document = args.document.resolve()
    try:
        if not document.is_file():
            raise ReviewError(f"Expected a Markdown file at {document}.")
        source = document.read_bytes()
        source.decode("utf-8")
        if args.list:
            print(
                json.dumps(
                    _comments(document, source, revision(source)),
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif args.reply:
            if not args.author:
                parser.error("--reply requires --author")
            body = args.message if args.message is not None else sys.stdin.read()
            comment = Store(document).append(args.author, body, parent=args.reply)
            print(comment.model_dump_json(indent=2))
        else:
            _serve(document, port=args.port, open_browser=not args.no_open)
    except (OSError, UnicodeError, ReviewError) as error:
        parser.exit(1, f"markdown-review: {error}\n")
