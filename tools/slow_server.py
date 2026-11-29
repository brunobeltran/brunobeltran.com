#!/usr/bin/env python3
"""Serve site/ over a simulated slow connection, to watch how the page loads.

    tools/slow_server.py                 # ~slow 3G: 400 kbit/s, 400 ms latency
    tools/slow_server.py --profile 2g    # 50 kbit/s, 800 ms latency
    tools/slow_server.py --kbps 20 --latency 2
    tools/slow_server.py --hold font=5 --hold jpg=10   # stall chosen files

Then open http://localhost:8000/ and reload. Every response is sent with
caching disabled, so each reload replays the full slow load. Each request
is throttled independently, like parallel connections on a slow link.
"""
import argparse
import functools
import http.server
import pathlib
import time

PROFILES = {"2g": (50, 0.8), "3g": (400, 0.4), "fast": (0, 0.0)}


class SlowHandler(http.server.SimpleHTTPRequestHandler):
    kbps = 0
    latency = 0.0
    holds = {}

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_head(self):
        delay = self.latency + sum(t for key, t in self.holds.items() if key in self.path)
        time.sleep(delay)
        return super().send_head()

    def copyfile(self, source, outputfile):
        if not self.kbps:
            return super().copyfile(source, outputfile)
        chunk = max(self.kbps * 1000 // 8 // 20, 64)  # 20 writes per second
        while data := source.read(chunk):
            outputfile.write(data)
            outputfile.flush()
            time.sleep(len(data) * 8 / (self.kbps * 1000))

    def log_message(self, fmt, *args):
        print(f"{time.strftime('%H:%M:%S')} {fmt % args}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", choices=PROFILES, default="3g")
    ap.add_argument("--kbps", type=float, help="download speed in kbit/s (0 = unlimited)")
    ap.add_argument("--latency", type=float, help="seconds before each response starts")
    ap.add_argument("--hold", action="append", default=[], metavar="TEXT=SECONDS",
                    help="extra delay for any URL containing TEXT (repeatable)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--dir", default=pathlib.Path(__file__).resolve().parent.parent / "site")
    a = ap.parse_args()

    kbps, latency = PROFILES[a.profile]
    SlowHandler.kbps = int(a.kbps if a.kbps is not None else kbps)
    SlowHandler.latency = a.latency if a.latency is not None else latency
    SlowHandler.holds = {k: float(v) for k, v in (h.split("=", 1) for h in a.hold)}

    handler = functools.partial(SlowHandler, directory=str(a.dir))
    with http.server.ThreadingHTTPServer(("127.0.0.1", a.port), handler) as srv:
        speed = f"{SlowHandler.kbps} kbit/s" if SlowHandler.kbps else "unthrottled"
        print(f"http://localhost:{a.port}/  ({speed}, {SlowHandler.latency:g}s latency, holds: {SlowHandler.holds or 'none'})")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
