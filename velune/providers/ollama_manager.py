"""Ollama pull / delete helpers with live progress rendering, and an opt-in
launcher for a daemon that serves a model store on another drive."""

from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx
from rich.console import Console
from rich.live import Live
from rich.text import Text

from velune.core.tls import ssl_context

_log = logging.getLogger("velune.providers.ollama_manager")

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SERVE_READY_TIMEOUT = 15.0

# The one daemon this process launched, if any. Velune stops this and nothing
# else: an Ollama the user started (tray app, service, terminal) is never touched.
_started_proc: subprocess.Popen | None = None


@dataclass(slots=True)
class ServeResult:
    ok: bool
    message: str
    #: True only when Velune itself launched the daemon (so Velune must stop it).
    started: bool = False


def ollama_executable() -> str | None:
    """Path to the ``ollama`` binary, or None when it is not installed / not on PATH."""
    found = shutil.which("ollama")
    if found:
        return found
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidate = Path(local) / "Programs" / "Ollama" / "ollama.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def serve_command_hint(store_root: Path | str) -> str:
    """The command a user can run themselves to serve *store_root*."""
    if sys.platform == "win32":
        return f'$env:OLLAMA_MODELS="{store_root}"; ollama serve'
    return f'OLLAMA_MODELS="{store_root}" ollama serve'


def stop_started_server() -> bool:
    """Stop the daemon Velune launched (and its runner children). True if one was stopped."""
    global _started_proc
    proc, _started_proc = _started_proc, None
    if proc is None or proc.poll() is not None:
        return False
    try:
        import psutil

        parent = psutil.Process(proc.pid)
        procs = [*parent.children(recursive=True), parent]
        for p in procs:
            try:
                p.terminate()
            except psutil.Error:
                pass
        _, alive = psutil.wait_procs(procs, timeout=5)
        for p in alive:
            try:
                p.kill()
            except psutil.Error:
                pass
    except Exception as exc:  # psutil missing or the process vanished: best effort
        _log.debug("psutil stop failed (%s); terminating directly", exc)
        try:
            proc.terminate()
        except OSError:
            pass
    return True


def _ollama_base() -> str:
    """Resolve the Ollama base URL (config override, ``OLLAMA_HOST``, default)."""
    from velune.providers.endpoints import ollama_base_url

    return ollama_base_url()


RECOMMENDED_MODELS: list[dict] = [
    {
        "model_id": "qwen2.5-coder:7b",
        "size_gb": 4.7,
        "description": "Best coding model at 7B — recommended default",
        "skill": "coding",
        "ram_needed": "8 GB",
    },
    {
        "model_id": "qwen2.5-coder:14b",
        "size_gb": 9.0,
        "description": "Better coding quality, needs 16 GB RAM",
        "skill": "coding",
        "ram_needed": "16 GB",
    },
    {
        "model_id": "phi4",
        "size_gb": 9.1,
        "description": "Microsoft Phi-4 — excellent reasoning + coding",
        "skill": "reasoning",
        "ram_needed": "16 GB",
    },
    {
        "model_id": "deepseek-r1:8b",
        "size_gb": 4.9,
        "description": "DeepSeek R1 reasoning — strong for complex tasks",
        "skill": "reasoning",
        "ram_needed": "8 GB",
    },
    {
        "model_id": "llama3.2:3b",
        "size_gb": 2.0,
        "description": "Fastest local model — good for 8 GB machines",
        "skill": "general",
        "ram_needed": "4 GB",
    },
    {
        "model_id": "mistral:7b",
        "size_gb": 4.1,
        "description": "Fast general purpose — good instruction following",
        "skill": "general",
        "ram_needed": "8 GB",
    },
    {
        "model_id": "nomic-embed-text",
        "size_gb": 0.3,
        "description": "Embedding model — required for semantic memory",
        "skill": "embedding",
        "ram_needed": "1 GB",
    },
    {
        "model_id": "codellama:13b",
        "size_gb": 7.4,
        "description": "Meta CodeLlama — strong at multi-language coding",
        "skill": "coding",
        "ram_needed": "16 GB",
    },
    {
        "model_id": "gemma2:9b",
        "size_gb": 5.4,
        "description": "Google Gemma 2 — balanced quality at 9B",
        "skill": "general",
        "ram_needed": "8 GB",
    },
    {
        "model_id": "qwen2.5:72b",
        "size_gb": 47.0,
        "description": "Flagship 72B — requires 48 GB RAM or 24 GB VRAM",
        "skill": "general",
        "ram_needed": "48 GB",
    },
]


class OllamaManager:
    def __init__(self) -> None:
        # Sane default so non-streaming calls (e.g. delete) cannot hang forever.
        # Long-running calls (model pull) override per-request below.
        self._client = httpx.AsyncClient(
            verify=ssl_context(), timeout=httpx.Timeout(60.0, connect=5.0)
        )

    async def is_running(self) -> bool:
        try:
            r = await self._client.get(f"{_ollama_base()}/api/tags", timeout=2.0)
            return r.status_code == 200
        except Exception:
            return False

    async def start_serving(self, store_root: Path | str) -> ServeResult:
        """Launch ``ollama serve`` against *store_root*, if nothing is serving yet.

        Refuses (and changes nothing) when a daemon is already answering — it may
        be the user's, and Velune does not stop processes it did not start — when
        the configured host is remote, or when ``ollama`` cannot be found.
        """
        global _started_proc
        store = Path(store_root)
        if await self.is_running():
            return ServeResult(
                False,
                "Ollama is already running, and it was not started with this folder. "
                "Quit Ollama (tray icon → Quit), then connect again.",
            )
        from velune.providers.endpoints import ollama_socket_address

        host, _port = ollama_socket_address()
        if host not in _LOOPBACK_HOSTS:
            return ServeResult(
                False,
                f"Ollama is configured for a remote host ({host}); it cannot be started here.",
            )
        exe = ollama_executable()
        if exe is None:
            return ServeResult(
                False, "The ollama program was not found. Install it from ollama.com."
            )

        env = os.environ.copy()
        env["OLLAMA_MODELS"] = str(store)
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        try:
            proc = subprocess.Popen(
                [exe, "serve"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
        except OSError as exc:
            return ServeResult(False, f"Could not start Ollama: {exc}")
        _started_proc = proc
        atexit.register(stop_started_server)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + _SERVE_READY_TIMEOUT
        while loop.time() < deadline:
            code = proc.poll()
            if code is not None:
                _started_proc = None
                return ServeResult(
                    False,
                    f"Ollama exited immediately (code {code}). Is another copy using port 11434?",
                )
            if await self.is_running():
                return ServeResult(True, f"Ollama is now serving {store}", started=True)
            await asyncio.sleep(0.5)
        stop_started_server()
        return ServeResult(False, "Ollama did not become ready in time, so it was stopped again.")

    async def list_local_models(self) -> list[str]:
        try:
            r = await self._client.get(f"{_ollama_base()}/api/tags", timeout=5.0)
            if r.status_code == 200:
                return [m["name"] for m in r.json().get("models", [])]
            return []
        except Exception:
            return []

    async def pull_model(self, model_id: str, console: Console) -> bool:
        console.print(f"[cyan]Pulling {model_id} from Ollama registry...[/cyan]")
        console.print("[dim]This may take several minutes for large models.[/dim]\n")

        current_status: list[str] = ["Initializing..."]
        current_percent: list[int] = [0]
        completed: list[bool] = [False]
        error_msg: list[str | None] = [None]

        async def do_pull() -> None:
            try:
                async with self._client.stream(
                    "POST",
                    f"{_ollama_base()}/api/pull",
                    json={"name": model_id, "stream": True},
                    timeout=None,  # model downloads can take many minutes
                ) as response:
                    if response.status_code != 200:
                        error_msg[0] = f"HTTP {response.status_code}"
                        return
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            data = json.loads(line)
                            status = data.get("status", "")
                            current_status[0] = status
                            total = data.get("total", 0)
                            done = data.get("completed", 0)
                            if total > 0:
                                current_percent[0] = int((done / total) * 100)
                            if status == "success":
                                completed[0] = True
                                return
                        except json.JSONDecodeError:
                            continue
            except Exception as e:
                error_msg[0] = str(e)

        def render_progress() -> Text:
            t = Text()
            pct = current_percent[0]
            filled = int(pct / 5)
            bar = "█" * filled + "░" * (20 - filled)
            t.append(f"  [{bar}] ", style="cyan")
            t.append(f"{pct:3d}%  ", style="bold white")
            t.append(current_status[0][:60], style="dim")
            return t

        pull_task = asyncio.create_task(do_pull())

        with Live(
            render_progress(),
            console=console,
            refresh_per_second=4,
            vertical_overflow="visible",
        ) as live:
            while not pull_task.done():
                live.update(render_progress())
                await asyncio.sleep(0.25)

        await pull_task

        if error_msg[0]:
            console.print(f"[red]Pull failed: {error_msg[0]}[/red]")
            return False

        if completed[0]:
            console.print(f"\n[green]{model_id} downloaded successfully.[/green]")
            return True

        console.print("[yellow]Pull completed with unknown status.[/yellow]")
        return True

    async def delete_model(self, model_id: str) -> bool:
        try:
            r = await self._client.delete(
                f"{_ollama_base()}/api/delete",
                json={"name": model_id},
            )
            return r.status_code == 200
        except Exception:
            return False

    async def close(self) -> None:
        await self._client.aclose()
