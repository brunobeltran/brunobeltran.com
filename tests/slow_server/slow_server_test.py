"""
The slow server, tested by timing real requests against it.
"""

import functools
import http.client
import http.server
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from slow_server import Profile, SlowHandler, main, parse_hold

# Starts a server with a profile and holds, and gives the port it listens on.
type Serve = Callable[[Profile, dict[str, float]], int]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "page.html").write_text("<p>hello</p>")
    (tmp_path / "big.bin").write_bytes(b"x" * 5000)
    return tmp_path


@pytest.fixture
def serve(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Serve]:
    servers: list[http.server.ThreadingHTTPServer] = []

    def start(profile: Profile, holds: dict[str, float]) -> int:
        monkeypatch.setattr(SlowHandler, "profile", profile)
        monkeypatch.setattr(SlowHandler, "hold_seconds_by_url_text", holds)
        monkeypatch.setattr(SlowHandler, "log_message", lambda *_: None)
        handler = functools.partial(SlowHandler, directory=str(folder))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server.server_address[1]

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def fetch(port: int, path: str) -> tuple[http.client.HTTPResponse, bytes, float, float]:
    """
    Get a path and give the response, its body, and when it started and ended.

    Both times are seconds since the request was sent.
    """
    sent = time.monotonic()
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", path)
    response = connection.getresponse()
    started = time.monotonic() - sent
    body = response.read()
    connection.close()
    return response, body, started, time.monotonic() - sent


def test_an_unthrottled_profile_serves_at_once_and_forbids_caching(
    serve: Serve,
) -> None:
    port = serve(Profile(kbps=0, latency_seconds=0.0), {})

    response, body, _, ended = fetch(port, "/page.html")

    assert response.status == 200
    assert body == b"<p>hello</p>"
    assert response.getheader("Cache-Control") == "no-store"
    assert ended < 0.2


def test_latency_and_every_matching_hold_delay_the_start_of_a_response(
    serve: Serve,
) -> None:
    port = serve(Profile(kbps=0, latency_seconds=0.2), {"page": 0.2, ".html": 0.1})

    _, _, held_start, _ = fetch(port, "/page.html")
    _, _, plain_start, _ = fetch(port, "/big.bin")

    assert 0.5 <= held_start < 0.8
    assert 0.2 <= plain_start < 0.4


def test_the_body_arrives_no_faster_than_the_profile_allows(serve: Serve) -> None:
    port = serve(Profile(kbps=80, latency_seconds=0.0), {})

    _, body, started, ended = fetch(port, "/big.bin")

    assert len(body) == 5000
    assert 0.4 <= ended - started < 1.0


def test_each_request_gets_the_full_speed_to_itself(serve: Serve) -> None:
    port = serve(Profile(kbps=80, latency_seconds=0.0), {})
    durations: list[float] = []

    def download() -> None:
        _, _, started, ended = fetch(port, "/big.bin")
        durations.append(ended - started)

    threads = [threading.Thread(target=download) for _ in range(3)]
    began = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert time.monotonic() - began < 1.0
    assert all(duration >= 0.4 for duration in durations)


def test_a_download_the_browser_abandons_is_not_an_error(
    serve: Serve, capsys: pytest.CaptureFixture[str]
) -> None:
    port = serve(Profile(kbps=8, latency_seconds=0.0), {})

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", "/big.bin")
    connection.getresponse().read(10)
    connection.close()
    time.sleep(0.5)

    assert "Traceback" not in capsys.readouterr().err
    response, _, _, _ = fetch(port, "/page.html")
    assert response.status == 200


def test_hold_values_split_at_their_last_equals_sign() -> None:
    assert parse_hold("woff2=5") == ("woff2", 5.0)
    assert parse_hold("a.css?v=3=0.5") == ("a.css?v=3", 0.5)


@pytest.mark.parametrize("value", ["woff2", "=5"])
def test_a_hold_without_text_and_seconds_is_refused(value: str) -> None:
    with pytest.raises(Exception, match="expected TEXT=SECONDS"):
        parse_hold(value)


def test_a_folder_that_does_not_exist_stops_the_command_before_it_serves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["slow-server"])

    with pytest.raises(SystemExit) as exit_:
        main()

    assert exit_.value.code == 2
    assert "site is not a folder" in capsys.readouterr().err
