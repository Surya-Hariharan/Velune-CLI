"""Opt-in direct client for the Rust serve-chat JSON lines protocol."""

from __future__ import annotations

import asyncio
import atexit
import hashlib
import json
import os
import subprocess
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from velune.core.errors.provider import InferenceError, ProviderConnectionError
from velune.core.types.inference import InferenceRequest, InferenceResponse, StreamChunk
from velune.core.types.model import ModelDescriptor
from velune.core.types.provider import ProviderCapabilities, ProviderHealth
from velune.providers import engine_manager, engine_resources
from velune.providers.adapters._messages import openai_messages
from velune.providers.adapters.velune_engine import descriptor
from velune.providers.endpoints import ollama_base_url
from velune.providers.engine_tools import ToolTurn, compact
from velune.providers.local_import import read_gguf_metadata
from velune.providers.ollama_locations import OllamaLocationRegistry

_CONTEXT = 4096
_LIMIT = 1 << 20


def catalog() -> list[tuple[ModelDescriptor, Path]]:
    """Only resolve configured local files. Model IDs are never interpreted as paths."""
    candidates = []
    if urlsplit(ollama_base_url()).hostname in ("localhost", "127.0.0.1", "::1"):
        for store in OllamaLocationRegistry().active_stores():
            for stored in store.list_models():
                if stored.model_path:
                    candidates.append((stored.name, stored.model_path, store.root / "blobs"))
    if configured := os.environ.get("VELUNE_NATIVE_MODEL"):
        path = Path(configured)
        if path.is_absolute():
            candidates.append((path.name, path, None))
    models = []
    for name, path, root in candidates:
        try:
            path = path.resolve(strict=True)
            if not path.is_file() or (root and path.parent != root.resolve(strict=True)):
                continue
            meta = read_gguf_metadata(path)
            if meta.get("architecture") != "lfm2moe" or not meta.get("expert_count"):
                continue
            stat = path.stat()
            key = compact([name, str(path), stat.st_size, stat.st_mtime_ns])
            model = descriptor(
                {
                    "id": "native-" + hashlib.sha256(key.encode()).hexdigest()[:24],
                    "name": name,
                    "context_length": min(_CONTEXT, meta.get("context_length", _CONTEXT)),
                }
            )
            models.append((model, path))
        except (OSError, ValueError, RuntimeError):
            continue
    return models


async def native_models() -> list[ModelDescriptor]:
    return [model for model, _ in await asyncio.to_thread(catalog)]


def _portable_ceiling_mib(ram: engine_resources.Memory) -> int:
    # Snapshot before launch. The worker rechecks after opening the model.
    reserve = max(3 << 30, ram.total * 15 // 100)
    room = min(ram.total, ram.free) - reserve
    base = 3584 if room >= 4352 << 20 else 2688
    extra = min(max(0, ram.total - (16 << 30)) // 3, max(0, ram.free - (8 << 30)) // 2)
    return min(16 << 10, max(base, 2688 + (extra >> 20)))


def _launch(path: Path, context: int, ceiling_mib: int) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [
            str(engine_manager.native_binary()),
            "serve-chat",
            str(path),
            f"--context={context}",
            "--profile=portable",
            f"--memory-mib={ceiling_mib}",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=engine_manager._environment(""),
    )


async def _read(child: subprocess.Popen[bytes]) -> dict[str, Any]:
    assert child.stdout is not None
    line = await asyncio.wait_for(asyncio.to_thread(child.stdout.readline, _LIMIT + 1), timeout=120)
    if not line.endswith(b"\n") or len(line) > _LIMIT:
        raise ProviderConnectionError("Rust worker stopped or exceeded its record limit")
    record = json.loads(line)
    if not isinstance(record, dict):
        raise ProviderConnectionError("Invalid Rust worker event")
    if "error" in record:
        raise InferenceError(
            str(record["error"].get("message", "Rust worker rejected the request"))
        )
    return record


class _Worker:
    """One cached model per CLI process. Discard the pipe on interrupted turns."""

    def __init__(self) -> None:
        self.child: subprocess.Popen[bytes] | None = None
        self.key = ""
        self.resources: dict[str, Any] = {}
        self.lock = threading.RLock()
        self.turn = asyncio.Lock()

    def running(self) -> bool:
        with self.lock:
            return self.child is not None and self.child.poll() is None

    def stop(self) -> bool:
        with self.lock:
            child, self.child = self.child, None
            if child is None:
                return False
            active = child.poll() is None
            if active:
                if not self.turn.locked() and child.stdin:
                    try:
                        child.stdin.close()
                        child.wait(timeout=2)
                    except (OSError, subprocess.TimeoutExpired):
                        child.kill()
                else:
                    child.kill()
            child.wait(timeout=5)
            if child.stdin:
                child.stdin.close()
            if child.stdout:
                child.stdout.close()
            return active

    async def start(self, model: ModelDescriptor, path: Path) -> subprocess.Popen[bytes]:
        with self.lock:
            if self.child and self.running() and self.key == model.model_id:
                return self.child
            self.stop()
            ceiling_mib = _portable_ceiling_mib(engine_resources.host_memory())
            self.child = child = _launch(path, model.context_length, ceiling_mib)
            self.key = model.model_id
        ready = await _read(child)
        plan = ready.get("resources", {})
        gpu = (
            ready.get("mode") == "gpu-graph"
            and plan.get("profile") == "laptop"
            and plan.get("placement") in ("gpu", "hybrid")
            and (ready.get("device_memory") or {}).get("guard_enabled") is True
        )
        cpu = (
            ready.get("mode") == "processor"
            and plan.get("profile") == "cpu"
            and plan.get("placement") == "cpu"
            and ready.get("device_memory") is None
        )
        if not (
            ready.get("ready") is True
            and (gpu or cpu)
            and ready.get("context") == model.context_length
            and plan.get("load_guard") is True
            and 1 <= plan.get("threads", 0) <= 6
            and 0 < plan.get("process_budget_bytes", 0) <= (ceiling_mib << 20)
        ):
            raise ProviderConnectionError(
                "Rust worker did not confirm the guarded laptop or CPU profile"
            )
        self.resources = plan
        return child


worker = _Worker()
atexit.register(worker.stop)


class NativeEngineProvider:
    provider_id = "velune-engine"
    SUPPORTS_STREAMING_TOOL_CALLS = True
    FIRST_CHUNK_TIMEOUT_S = 900.0

    def get_capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            supports_streaming=True,
            supports_function_calling=True,
            supports_embeddings=False,
            max_context_window=_CONTEXT,
        )

    async def initialize(self) -> None:
        if not engine_manager.native_enabled():
            raise ProviderConnectionError("Native engine disabled")
        if issue := engine_manager.installation_issue():
            raise ProviderConnectionError(issue)

    async def authenticate(self) -> None:
        await self.initialize()

    async def shutdown(self) -> None:
        await asyncio.to_thread(worker.stop)

    async def reconnect(self) -> None:
        await self.shutdown()
        await self.initialize()

    async def health_check(self) -> ProviderHealth:
        return (
            ProviderHealth.UNAVAILABLE
            if engine_manager.installation_issue()
            else ProviderHealth.HEALTHY
        )

    async def embed(self, texts: list[str], model_id: str) -> list[list[float]]:
        raise InferenceError("The Velune engine does not create embeddings.")

    async def list_models(self) -> list[ModelDescriptor]:
        await self.initialize()
        return await native_models()

    async def stream(self, request: InferenceRequest) -> AsyncIterator[StreamChunk]:
        async with worker.turn:
            await self.initialize()
            match = next(
                (
                    (m, p)
                    for m, p in await asyncio.to_thread(catalog)
                    if m.model_id == request.model_id
                ),
                None,
            )
            if match is None:
                raise InferenceError(
                    "Native model unavailable or changed. Select it again with /model."
                )
            body: dict[str, Any] = {
                "messages": openai_messages(request.messages),
                "tools": request.tools or [],
                "tool_choice": request.tool_choice if request.tool_choice is not None else "auto",
                "temperature": request.temperature,
                "top_p": request.top_p,
            }
            if request.max_tokens is not None:
                body["max_tokens"] = request.max_tokens
            if request.stop_sequences:
                body["stop"] = request.stop_sequences
            complete = False
            try:
                turn = ToolTurn(body)
                data = compact(body).encode() + b"\n"
                if len(data) > _LIMIT:
                    raise InferenceError("Native chat request exceeds 1 MiB")
                child = await worker.start(*match)
                assert child.stdin is not None
                await asyncio.wait_for(asyncio.to_thread(child.stdin.write, data), timeout=10)
                await asyncio.wait_for(asyncio.to_thread(child.stdin.flush), timeout=10)
                fragments = []
                while True:
                    record = await _read(child)
                    if "delta" in record:
                        if turn.validators:
                            fragments.append(record["delta"])
                        else:
                            yield StreamChunk(content=record["delta"])
                    elif record.get("done"):
                        reason = record["finish_reason"]
                        usage = {k: record[k] for k in ("prompt_tokens", "completion_tokens")}
                        complete = True
                        content, calls = turn.finish("".join(fragments), reason)
                        if content:
                            yield StreamChunk(content=content)
                        yield StreamChunk(
                            content="",
                            finish_reason="tool_calls" if calls else reason,
                            metadata={
                                "resources": dict(worker.resources),
                                "usage": usage,
                                "tool_calls": calls,
                                "reused_tokens": record.get("reused_tokens", 0),
                            },
                        )
                        return
                    else:
                        raise InferenceError("Unexpected native event")
            except (ValueError, RecursionError, KeyError, TypeError) as exc:
                raise InferenceError(f"Invalid native chat request or response: {exc}") from exc
            except OSError as exc:
                raise ProviderConnectionError("Rust worker unavailable or timed out") from exc
            finally:
                if not complete:
                    await self.shutdown()

    async def infer(self, request: InferenceRequest) -> InferenceResponse:
        start = time.monotonic()
        parts = []
        last = None
        async for chunk in self.stream(request):
            parts.append(chunk.content)
            last = chunk
        if last is not None and last.finish_reason:
            chunk = last
            usage = chunk.metadata["usage"]
            return InferenceResponse(
                content="".join(parts),
                model_id=request.model_id,
                finish_reason=chunk.finish_reason,
                tokens_used=sum(usage.values()),
                **usage,
                tool_calls=chunk.metadata["tool_calls"] or None,
                latency_ms=(time.monotonic() - start) * 1000,
                cache_read_tokens=chunk.metadata["reused_tokens"],
            )
        raise InferenceError("Native worker closed before completion")
