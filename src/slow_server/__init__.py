"""
Serve a folder over a simulated slow connection, to watch how a page loads.

Run from the repository root, so that the default folder ``./site`` is the
website::

    uv run slow-server                 # slow 3G: 400 kbit/s, 400 ms latency
    uv run slow-server --profile 2g    # 50 kbit/s, 800 ms latency
    uv run slow-server --kbps 20 --latency 2         # 20 kbit/s, 2 s latency
    uv run slow-server --hold font=5 --hold jpg=10   # delay URLs containing the text
    uv run slow-server --dir ~/elsewhere/public

Then open http://localhost:8000/ and reload. Responses forbid caching, so
every reload repeats the whole slow load. Each request gets the full speed to
itself, so a page made of several files loads faster here than over one real
link of that speed.
"""

import argparse
import contextlib
import functools
import http.server
import pathlib
import time
from typing import BinaryIO, ClassVar, NamedTuple, override


class Profile(NamedTuple):
    """
    A connection to imitate.

    A ``kbps`` of 0 means unthrottled.
    """

    kbps: int
    latency_seconds: float


PROFILES = {
    "2g": Profile(kbps=50, latency_seconds=0.8),
    "3g": Profile(kbps=400, latency_seconds=0.4),
    "fast": Profile(kbps=0, latency_seconds=0.0),
}

# A throttled body goes out in this many evenly spaced pieces per second, so
# the browser sees a steady trickle and not one burst per second.
WRITES_PER_SECOND = 20


class SlowHandler(http.server.SimpleHTTPRequestHandler):
    """
    Static file handler that delays and throttles every response.

    ``http.server`` builds a new handler for each request, so the settings live on the
    class and ``main`` assigns them once before serving.
    """

    profile: ClassVar[Profile] = PROFILES["fast"]
    hold_seconds_by_url_text: ClassVar[dict[str, float]] = {}

    @override
    def end_headers(self) -> None:
        """
        Forbid caching, so that a reload downloads everything again.
        """
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    @override
    def send_head(self) -> BinaryIO | None:
        """
        Stall before any byte of the response is sent, for GET and HEAD alike.

        Every ``--hold`` text found in the URL adds its seconds to the latency.
        """
        holds = sum(
            seconds
            for url_text, seconds in self.hold_seconds_by_url_text.items()
            if url_text in self.path
        )
        time.sleep(self.profile.latency_seconds + holds)
        return super().send_head()

    @override
    def copyfile(self, source: BinaryIO, outputfile: BinaryIO) -> None:
        """
        Send the response body no faster than the profile's speed.
        """
        if not self.profile.kbps:
            super().copyfile(source, outputfile)
            return
        bytes_per_second = self.profile.kbps * 1000 // 8
        write_bytes = bytes_per_second // WRITES_PER_SECOND
        while data := source.read(write_bytes):
            outputfile.write(data)
            outputfile.flush()
            time.sleep(len(data) / bytes_per_second)

    @override
    def log_message(self, format: str, *args: object) -> None:
        """
        Log just the time and the message, to stdout.

        The stock version adds the client address and full date, on stderr. A request's
        line is stamped when its response starts, so after the wait and not on arrival.
        """
        print(f"{time.strftime('%H:%M:%S')} {format % args}")


def parse_hold(argument: str) -> tuple[str, float]:
    """
    Split one ``--hold`` value at its last ``=``, so the URL text may contain ``=``.

    >>> parse_hold("font.woff2?v=3=5")
    ('font.woff2?v=3', 5.0)
    """
    url_text, separator, seconds = argument.rpartition("=")
    if not separator or not url_text:
        raise argparse.ArgumentTypeError(f"expected TEXT=SECONDS, got {argument!r}")
    return url_text, float(seconds)


def main() -> None:
    """
    Run the ``slow-server`` command until interrupted.

    It listens on 127.0.0.1 only, so the folder is never offered to the network.
    """
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--profile", choices=PROFILES, default="3g")
    parser.add_argument(
        "--kbps", type=int, help="download speed in kbit/s (0 = unlimited)"
    )
    parser.add_argument(
        "--latency", type=float, help="seconds before each response starts"
    )
    parser.add_argument(
        "--hold",
        action="append",
        default=[],
        type=parse_hold,
        metavar="TEXT=SECONDS",
        help="extra delay for any URL containing TEXT (repeatable)",
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--dir",
        type=pathlib.Path,
        default=pathlib.Path("site"),
        help="folder to serve (default: ./site)",
    )
    arguments = parser.parse_args()

    if not arguments.dir.is_dir():
        parser.error(
            f"{arguments.dir} is not a folder; "
            "run from the repository root or pass --dir"
        )

    profile = PROFILES[arguments.profile]
    if arguments.kbps is not None:
        profile = profile._replace(kbps=arguments.kbps)
    if arguments.latency is not None:
        profile = profile._replace(latency_seconds=arguments.latency)
    SlowHandler.profile = profile
    SlowHandler.hold_seconds_by_url_text = dict(arguments.hold)

    handler = functools.partial(SlowHandler, directory=str(arguments.dir))
    with http.server.ThreadingHTTPServer(
        ("127.0.0.1", arguments.port), handler
    ) as server:
        speed = f"{profile.kbps} kbit/s" if profile.kbps else "unthrottled"
        holds = SlowHandler.hold_seconds_by_url_text or "none"
        print(
            f"http://localhost:{arguments.port}/ serving {arguments.dir} "
            f"({speed}, {profile.latency_seconds:g}s latency, holds: {holds})"
        )
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
