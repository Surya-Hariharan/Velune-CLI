"""Small real HTTP servers that speak (or pretend to speak) the OpenAI API, on loopback."""

from __future__ import annotations

import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class OpenAIServer:
    """Lists *models* at ``/v1/models``; any other GET is *routes*, else 404.

    With ``catch_all=200`` every unknown path answers 200, as a web app does.
    """

    def __init__(self, models, *, host="127.0.0.1", port=0, owner="", routes=None, catch_all=404):
        self.chats: list[str] = []
        self.name = owner or "server"
        server = self
        routes = dict(routes or {})
        routes["/v1/models"] = {"data": [{"id": m, "owned_by": owner} for m in models]}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def _send(self, body, code=200):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):  # noqa: N802
                if self.path in routes:
                    self._send(routes[self.path])
                else:
                    self._send(b"<html></html>", catch_all)

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                server.chats.append(body["model"])
                text = f"from {server.name}"
                self._send({"choices": [{"message": {"content": text}, "finish_reason": "stop"}]})

        class Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
            daemon_threads = True
            # On Windows this option would let two servers share a port; on POSIX it only
            # allows a restart on the port a test just used.
            allow_reuse_address = os.name != "nt"

        self._httpd = Server((host, port), Handler)
        self.port = self._httpd.server_address[1]
        self.host = f"[{host}]" if ":" in host else host
        self.url = f"http://{self.host}:{self.port}/v1"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.stop()

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()


def ipv6_loopback_works() -> bool:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False
