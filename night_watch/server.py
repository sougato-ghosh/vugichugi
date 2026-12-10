"""Threaded HTTP server exposing GET /health and POST /decide."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .compiler import RuleCompiler
from .session import SessionManager


class NightWatchHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 256

    def __init__(self, server_address: tuple[str, int], manager: SessionManager) -> None:
        self.manager = manager
        super().__init__(server_address, NightWatchRequestHandler)


class NightWatchRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Keep logs quiet unless explicitly enabled for speed under load
        if os.environ.get("NIGHT_WATCH_LOG_HTTP") == "1":
            super().log_message(format, *args)

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)

    def _read_body(self) -> bytes:
        te = self.headers.get("Transfer-Encoding", "").lower()
        if "chunked" in te:
            chunks: list[bytes] = []
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                size_str = line.strip().split(b";", 1)[0]
                size = int(size_str, 16)
                if size == 0:
                    # consume trailing headers/CRLF
                    while True:
                        trailer = self.rfile.readline()
                        if not trailer or trailer in (b"\r\n", b"\n"):
                            break
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)  # CRLF after chunk
            return b"".join(chunks)

        cl_header = self.headers.get("Content-Length")
        if not cl_header:
            return b""
        try:
            length = int(cl_header)
        except ValueError:
            return b""
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": "NOT_FOUND"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path != "/decide":
            self._send_json(404, {"error": "NOT_FOUND"})
            return
        raw_body = self._read_body()
        status, resp_body = self.server.manager.handle_raw_request(raw_body)  # type: ignore[attr-defined]
        self._send_json(status, resp_body)


def create_server(
    host: str = "0.0.0.0",
    port: int = 8000,
    compiler: RuleCompiler | None = None,
) -> NightWatchHTTPServer:
    comp = compiler or RuleCompiler()
    manager = SessionManager(comp)
    return NightWatchHTTPServer((host, port), manager)


def run_server() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    server = create_server(host=host, port=port)
    print(f"Night Watch server listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
