#!/usr/bin/env python3
"""ffmpeg wrapper for vod2pod: feeds googlevideo input through ranged requests.

YouTube throttles a single open-ended GET of a stream URL to about 2x playback
speed (measured 2026-11-29: 28 KB/s), which makes offline downloads of long
episodes take hours. The same URL fetched in bounded Range requests is served
at full speed (5 MB/s). vod2pod hardcodes its ffmpeg arguments and ffmpeg has
no option to split one input into ranged requests, so this wrapper is mounted
over `ffmpeg` in PATH: it serves the input from a loopback proxy that fetches
the upstream in chunks, and points the real ffmpeg at that proxy. ffmpeg keeps
seeking with its own Range requests, so `-ss` stays fast.

Any other input is passed to the real ffmpeg untouched.
"""

import ctypes
import os
import re
import signal
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REAL_FFMPEG = "/usr/bin/ffmpeg"
# Each chunk is read into memory before it is written to ffmpeg, so a slow
# client never holds an upstream connection open mid-transfer.
CHUNK_SIZE = 4 * 1024 * 1024
FETCH_ATTEMPTS = 3
FETCH_TIMEOUT_SECONDS = 30
PR_SET_PDEATHSIG = 1

upstream_url = ""


def is_throttled_input(url):
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    return (
        parts.scheme == "https"
        and host.endswith(".googlevideo.com")
        and parts.path == "/videoplayback"
    )


def fetch(start, end):
    """Return (bytes of [start, end], total size of the upstream file)."""
    request = urllib.request.Request(
        upstream_url, headers={"Range": f"bytes={start}-{end}"}
    )
    last_error = None
    for _ in range(FETCH_ATTEMPTS):
        try:
            with urllib.request.urlopen(
                request, timeout=FETCH_TIMEOUT_SECONDS
            ) as response:
                data = response.read()
                total = int(response.headers["Content-Range"].rsplit("/", 1)[1])
                return data, total
        except urllib.error.HTTPError:
            raise
        except (OSError, KeyError, ValueError) as error:
            last_error = error
    raise last_error


class RangeProxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.close_connection = True
        match = re.fullmatch(
            r"bytes=(\d+)-(\d*)", self.headers.get("Range", "").strip()
        )
        start = int(match[1]) if match else 0
        end = int(match[2]) if match and match[2] else None
        first_end = start + CHUNK_SIZE - 1
        if end is not None:
            first_end = min(first_end, end)
        try:
            data, total = fetch(start, first_end)
        except urllib.error.HTTPError as error:
            self.send_error(error.code)
            return
        if end is None or end >= total:
            end = total - 1

        self.send_response(206 if match else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if match:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.send_header("Connection", "close")
        self.end_headers()

        position = start
        try:
            while data:
                self.wfile.write(data)
                position += len(data)
                if position > end:
                    break
                data, _ = fetch(position, min(end, position + CHUNK_SIZE - 1))
        except (BrokenPipeError, ConnectionResetError):
            pass


def die_with_parent():
    # vod2pod stops a transcode by killing its child, which is this wrapper.
    ctypes.CDLL("libc.so.6").prctl(PR_SET_PDEATHSIG, signal.SIGKILL)


def main():
    global upstream_url
    args = sys.argv[1:]
    try:
        input_index = args.index("-i") + 1
        url = args[input_index]
    except (ValueError, IndexError):
        url = ""
    if not is_throttled_input(url):
        os.execv(REAL_FFMPEG, [REAL_FFMPEG] + args)

    upstream_url = url
    server = ThreadingHTTPServer(("127.0.0.1", 0), RangeProxy)
    server.daemon_threads = True
    args[input_index] = f"http://127.0.0.1:{server.server_address[1]}/"
    # Fork before the first thread starts; the listening socket already
    # queues ffmpeg's connection.
    process = subprocess.Popen([REAL_FFMPEG] + args, preexec_fn=die_with_parent)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for signal_number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signal_number, lambda *_: process.terminate())
    sys.exit(process.wait())


if __name__ == "__main__":
    main()
