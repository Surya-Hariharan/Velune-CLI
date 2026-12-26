"""Authenticated loopback API for a single experimental serve-chat worker."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import subprocess
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

MAX_RECORD = 1 << 20


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def reject_constant(_value):
    raise ValueError("non-finite number")


class Worker:
    def __init__(self, command):
        self.command = command
        self.child = None
        # Whether the last request still has records to read.
        self.busy = False

    def close(self):
        child, self.child = self.child, None
        self.busy = False
        if child is not None:
            if child.poll() is None:
                child.kill()
            child.wait()
            child.stdin.close()
            child.stdout.close()

    def send(self, line):
        self.child.stdin.write(line)
        self.child.stdin.flush()

    def read(self):
        try:
            line = self.child.stdout.readline(8 * MAX_RECORD)
            if not line.endswith(b"\n"):
                raise OSError("worker closed")
            event = json.loads(line)
        except (OSError, ValueError, RecursionError):
            self.close()
            raise
        if "error" in event or event.get("done"):
            self.busy = False
        return event

    def start(self):
        if self.child is not None and self.child.poll() is None:
            return
        self.close()
        self.child = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        if self.read().get("ready") is not True:
            self.close()
            raise OSError("worker unavailable")

    def events(self, body):
        self.start()
        self.busy = True
        self.send(body)
        while self.busy:
            yield self.read()

    def cancel(self):
        """Stops a request nobody waits for. The worker keeps its model and the conversation."""
        try:
            if self.busy:
                self.send(b'{"cancel":true}\n')
            while self.busy:
                self.read()
        except (OSError, ValueError, RecursionError):
            self.close()


def handler(worker, secret, alias):
    class Chat(BaseHTTPRequestHandler):
        # No prompt, authentication or URL logging.
        def log_message(self, *args):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(20)

        def reply(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            supplied = self.headers.get("Authorization", "").encode("latin-1")
            if not hmac.compare_digest(supplied, b"Bearer " + secret):
                self.reply(401, {"error": {"message": "Unauthorized"}})
                return False
            return True

        def do_GET(self):
            if not self.authorized():
                return
            if self.path != "/v1/models":
                self.reply(404, {"error": {"message": "Unknown endpoint"}})
                return
            self.reply(
                200,
                {"object": "list", "data": [{"id": alias, "object": "model", "owned_by": "local"}]},
            )

        def do_POST(self):
            if not self.authorized():
                return
            if self.path != "/v1/chat/completions":
                self.reply(404, {"error": {"message": "Unknown endpoint"}})
                return
            try:
                if (
                    "Transfer-Encoding" in self.headers
                    or len(self.headers.get_all("Content-Length", [])) != 1
                ):
                    raise ValueError
                if self.headers.get_content_type() != "application/json":
                    raise ValueError
                length = int(self.headers["Content-Length"])
                if not 0 < length <= MAX_RECORD:
                    raise ValueError
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError
                request = json.loads(
                    raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant
                )
                if not isinstance(request, dict) or request.pop("model", None) != alias:
                    raise ValueError
                stream = request.pop("stream", False)
                if not isinstance(stream, bool):
                    raise ValueError
                include_usage = False
                if "stream_options" in request:
                    options = request.pop("stream_options")
                    if (
                        not stream
                        or not isinstance(options, dict)
                        or set(options) - {"include_usage"}
                    ):
                        raise ValueError
                    include_usage = options.get("include_usage", False)
                    if not isinstance(include_usage, bool):
                        raise ValueError
                turn = None
                messages = request.get("messages")
                if (
                    "tools" in request
                    or "tool_choice" in request
                    or (
                        isinstance(messages, list)
                        and any(
                            isinstance(m, dict) and (m.get("role") == "tool" or "tool_calls" in m)
                            for m in messages
                        )
                    )
                ):
                    try:
                        from velune.providers.engine_tools import ToolTurn
                    except ImportError:
                        self.reply(
                            503,
                            {"error": {"message": "Tool calls require Velune CLI dependencies"}},
                        )
                        return
                    turn = ToolTurn(request)
                body = (
                    json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
                )
                if len(body) > MAX_RECORD:
                    raise ValueError
            except (ValueError, RecursionError):
                self.reply(400, {"error": {"message": "Invalid request or model"}})
                return
            try:
                self.respond(body, stream, include_usage, turn)
            except (OSError, ValueError, RecursionError):
                # A disconnected client must never leave output for the next request.
                worker.cancel()
                if not getattr(self, "started", False):
                    self.reply(503, {"error": {"message": "Chat worker unavailable"}})

        def sse(self, event):
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
            self.wfile.flush()

        def respond(self, body, stream, include_usage, turn):
            common = {
                "id": "chatcmpl-" + uuid.uuid4().hex,
                "created": int(time.time()),
                "model": alias,
            }

            def chunk(delta, reason=None):
                return {
                    **common,
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
                }

            fragments = []
            self.started = False
            for event in worker.events(body):
                if "error" in event:
                    if self.started:
                        self.sse(event)
                        self.wfile.write(b"data: [DONE]\n\n")
                    else:
                        code = event["error"]["code"]
                        self.reply(
                            400 if code in {"INVALID_REQUEST", "CONTEXT_EXCEEDED"} else 503, event
                        )
                    return
                calls = []
                if turn and turn.validators:
                    from velune.providers.engine_tools import wire_call

                    if "delta" in event:
                        fragments.append(event["delta"])
                        continue
                    if event.get("done"):
                        try:
                            content, parsed = turn.finish(
                                "".join(fragments), event["finish_reason"]
                            )
                        except (ValueError, RecursionError):
                            self.reply(422, {"error": {"message": "Invalid model tool response"}})
                            return
                        calls = [wire_call(call) for call in parsed]
                        fragments = [content]
                if stream and not self.started:
                    self.started = True
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.sse(chunk({"role": "assistant"}))
                if "delta" in event:
                    if stream:
                        self.sse(chunk({"content": event["delta"]}))
                    else:
                        fragments.append(event["delta"])
                elif event.get("done"):
                    reason = "tool_calls" if calls else event["finish_reason"]
                    prompt = event["prompt_tokens"]
                    count = event["completion_tokens"]
                    usage = {
                        "prompt_tokens": prompt,
                        "completion_tokens": count,
                        "total_tokens": prompt + count,
                    }
                    if stream:
                        if calls:
                            self.sse(
                                chunk(
                                    {"tool_calls": [dict(c, index=i) for i, c in enumerate(calls)]}
                                )
                            )
                        elif fragments:
                            self.sse(chunk({"content": "".join(fragments)}))
                        self.sse(chunk({}, reason))
                        if include_usage:
                            self.sse(
                                {
                                    **common,
                                    "object": "chat.completion.chunk",
                                    "choices": [],
                                    "usage": usage,
                                }
                            )
                        self.wfile.write(b"data: [DONE]\n\n")
                    else:
                        self.reply(
                            200,
                            {
                                **common,
                                "object": "chat.completion",
                                "choices": [
                                    {
                                        "index": 0,
                                        "message": {
                                            "role": "assistant",
                                            "content": None if calls else "".join(fragments),
                                            **({"tool_calls": calls} if calls else {}),
                                        },
                                        "finish_reason": reason,
                                    }
                                ],
                                "usage": usage,
                            },
                        )
                    return
                else:
                    raise ValueError("unknown worker event")

    return Chat


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--alias", default="local-lfm2")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--context", type=int, default=2048)
    parser.add_argument(
        "--profile", choices=["laptop", "cpu", "portable"], help="Require guarded resource limits"
    )
    parser.add_argument("--memory-mib", type=int, default=3000)
    parser.add_argument(
        "--gpu-graph",
        choices=["auto", "on", "off"],
        default="auto",
        help="Run the model on the GPU (auto: if the card and the model are suitable)",
    )
    parser.add_argument("--gpu-guard", choices=["on", "off"], help="Enable GPU thermal pacing")
    parser.add_argument("--gpu-mib", type=int, default=0, help="Lower the limit for GPU weights")
    parser.add_argument("--threads", type=int)
    parser.add_argument("--prefetch", choices=["off", "on", "1", "2", "3", "4"])
    parser.add_argument(
        "--tuning", type=Path, help="Local selection.json from a matching benchmark"
    )
    args = parser.parse_args()
    if args.profile in ("portable", "cpu"):
        if args.gpu_graph == "on" or args.gpu_guard is not None:
            parser.error("Portable and CPU profiles manage their own guards")
        if args.profile == "cpu":
            args.gpu_graph = "off"
    if args.profile == "laptop":
        if args.gpu_graph == "off" or args.gpu_guard == "off":
            parser.error("--profile laptop requires GPU graph and guard")
        args.gpu_graph = "on"
    if args.gpu_guard == "on" and args.gpu_graph != "on":
        parser.error("--gpu-guard on requires --gpu-graph on")
    if args.tuning and args.gpu_graph != "off":
        parser.error("--tuning is measured on the processor, so it needs --gpu-graph off")
    if args.tuning:
        from energy import apply_selection

        try:
            apply_selection(args, json.loads(args.tuning.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    secret = os.environ.pop("VELUNE_CHAT_TOKEN", "")
    if not secret.isascii() or len(secret) < 32 or any(ord(c) < 33 or ord(c) > 126 for c in secret):
        parser.error(
            "Set VELUNE_CHAT_TOKEN to a random printable ASCII bearer token of at least 32 characters"
        )
    if not 0 <= args.gpu_mib < 2**32:
        parser.error("GPU budget must be a nonnegative 32-bit integer")
    if args.gpu_mib and args.gpu_graph == "off":
        parser.error("--gpu-mib cannot be used with --gpu-graph off")
    if args.threads is not None and args.threads < 1:
        parser.error("--threads must be positive")
    command = [
        str(args.engine.resolve(strict=True)),
        "serve-chat",
        str(args.model.resolve(strict=True)),
        f"--context={args.context}",
        f"--memory-mib={args.memory_mib}",
        f"--gpu-graph={args.gpu_graph}",
    ]
    if args.profile:
        command.append(f"--profile={args.profile}")
    if args.gpu_guard == "on":
        command.append("--gpu-guard=on")
    if args.gpu_mib:
        command.append(f"--gpu-mib={args.gpu_mib}")
    if args.threads is not None:
        command.append(f"--threads={args.threads}")
    if args.prefetch:
        command.append(f"--prefetch={args.prefetch}")
    worker = Worker(command)
    try:
        with HTTPServer(
            ("127.0.0.1", args.port), handler(worker, secret.encode(), args.alias)
        ) as server:
            worker.start()
            print(
                json.dumps(
                    {"base_url": f"http://127.0.0.1:{server.server_port}/v1", "model": args.alias}
                ),
                flush=True,
            )
            server.serve_forever()
    finally:
        worker.close()


if __name__ == "__main__":
    main()
