"""Start and stop the Velune engine, a local server for models larger than GPU memory.

The engine is a separate program. Velune runs it as a private child process: it listens on
loopback only, on a port the system picks, and answers only to a token made for this run. It
stops when Velune stops, even after a crash, because it watches the pipe Velune holds open.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import queue
import secrets
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from platformdirs import user_data_dir

from velune.core.errors.provider import ProviderConnectionError

_log = logging.getLogger("velune.providers.engine_manager")

#: Folder of an engine build, for development or a drive with more room.
ENGINE_DIR_ENV = "VELUNE_ENGINE_DIR"
HOW_TO_GET = (
    "The Velune engine is optional and has no download yet. To build it, follow "
    "https://github.com/Surya-Hariharan/Velune-CLI/tree/main/engine, then set "
    f"{ENGINE_DIR_ENV} to its folder."
)
_TOKEN_ENV = "VELUNE_ENGINE_TOKEN"  # noqa: S105 - the variable's name, not a secret
_READY_PREFIX = "VELUNE_ENGINE_READY "
#: The first start reads the hardware and scans for models.
_READY_TIMEOUT_S = 90.0
_STOP_TIMEOUT_S = 12.0


@dataclass(frozen=True, slots=True)
class EngineConnection:
    """Where the running engine listens and the token it accepts."""

    origin: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass(slots=True)
class _Running:
    process: subprocess.Popen[bytes]
    connection: EngineConnection


_running: _Running | None = None
_start_lock = threading.Lock()


def engine_home() -> Path:
    """Folder that holds the engine, its models and its cache."""
    override = os.environ.get(ENGINE_DIR_ENV)
    return Path(override) if override else Path(user_data_dir("Velune")) / "engine"


def models_config_path() -> Path:
    """The models the user added. The engine does not remember them between runs."""
    return engine_home() / "local-models.json"


def ollama_roots() -> list[dict[str, Any]]:
    """Every Ollama model folder on this computer, as the engine wants them described."""
    from velune.providers.ollama_locations import OllamaLocationRegistry

    return [
        {"kind": "Ollama", "path": str(store.root), "enabled": True}
        for store in OllamaLocationRegistry().active_stores()
    ]


def with_ollama_roots(config: dict[str, Any]) -> dict[str, Any]:
    """*config* with the current Ollama folders; everything else in it is kept."""
    others = [root for root in config.get("roots", []) if root.get("kind") != "Ollama"]
    return {"added": [], "hidden": [], "drafters": [], **config, "roots": others + ollama_roots()}


def _write_models_config() -> None:
    """Tell the next engine where Ollama's models are, so it runs those files in place."""
    path = models_config_path()
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        config = {}
    except (OSError, ValueError) as exc:
        _log.warning("Leaving the unreadable engine model list alone: %s", exc)
        return
    write_json(path, with_ollama_roots(config))


def save_model_list(items: list[dict[str, Any]]) -> None:
    """Keep the last model list, so an engine that is not running still shows its models."""
    write_json(engine_home() / "models.json", items)


def saved_model_list() -> list[dict[str, Any]]:
    try:
        items = json.loads((engine_home() / "models.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return items if isinstance(items, list) else []


def write_json(path: Path, value: Any) -> None:
    """Replace *path* in one step, so a crash cannot leave half a file."""
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(value, indent=2), encoding="utf-8")
    os.replace(partial, path)


def _binary() -> Path:
    name = "velune-engine.exe" if sys.platform == "win32" else "velune-engine"
    return engine_home() / "installation" / "bin" / name


def is_installed() -> bool:
    return _binary().is_file() and (engine_home() / "installation" / "installation.json").is_file()


def is_running() -> bool:
    return _running is not None and _running.process.poll() is None


async def ensure_running() -> EngineConnection:
    """The running engine, started first if needed."""
    return await asyncio.to_thread(_ensure_running)


def _ensure_running() -> EngineConnection:
    global _running
    with _start_lock:
        if _running is not None and _running.process.poll() is None:
            return _running.connection
        _running = None
        if not is_installed():
            raise ProviderConnectionError("The Velune engine is not installed.")
        _running = _start()
        atexit.register(stop)
        return _running.connection


def _environment(token: str) -> dict[str, str]:
    """Velune's environment without API keys or anything that turns on trace export."""
    from velune.providers.keystore import all_provider_env_vars

    hidden = set(all_provider_env_vars())
    env = {
        name: value
        for name, value in os.environ.items()
        if name.upper() not in hidden and "OTEL" not in name.upper()
    }
    env[_TOKEN_ENV] = token
    return env


def _command(home: Path) -> list[str]:
    command = [
        str(_binary()),
        "serve",
        "--bind=127.0.0.1:0",
        "--exit-on-stdin-eof",
        f"--installation={home / 'installation' / 'installation.json'}",
        f"--model-store={home / 'models'}",
        f"--cache-root={home / 'cache'}",
    ]
    if models_config_path().is_file():
        command.append(f"--local-models-config={models_config_path()}")
    return command


def _start() -> _Running:
    home = engine_home()
    home.mkdir(parents=True, exist_ok=True)
    _write_models_config()
    token = secrets.token_urlsafe(32)
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    log_path = home / "engine.log"
    try:
        with log_path.open("wb") as log:
            process = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                _command(home),
                env=_environment(token),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                creationflags=flags,
                # The engine ends its whole process group when Velune disappears.
                start_new_session=sys.platform != "win32",
            )
    except OSError as exc:
        raise ProviderConnectionError(f"Could not start the Velune engine: {exc}") from exc

    lines: queue.Queue[str | None] = queue.Queue(maxsize=1)
    threading.Thread(
        target=_read_output, args=(process, lines), name="velune-engine-output", daemon=True
    ).start()
    try:
        record = lines.get(timeout=_READY_TIMEOUT_S)
        origin = _loopback_origin(record)
    except (queue.Empty, ValueError) as exc:
        _kill(process)
        raise ProviderConnectionError(
            f"The Velune engine did not start. Details are in {log_path}"
        ) from exc
    _log.info("Engine ready at %s", origin)
    return _Running(process, EngineConnection(origin, token))


def _read_output(process: subprocess.Popen[bytes], ready: queue.Queue[str | None]) -> None:
    """Pass on the ready line, then keep emptying the pipe so the engine never blocks on it."""
    assert process.stdout is not None
    found = False
    for raw in process.stdout:
        line = raw.decode("utf-8", "replace").strip()
        if not found and line.startswith(_READY_PREFIX):
            found = True
            ready.put(line[len(_READY_PREFIX) :])
    if not found:
        ready.put(None)


def _loopback_origin(record: str | None) -> str:
    if record is None:
        raise ValueError("the engine exited before it was ready")
    data = json.loads(record)
    origin = data.get("origin") if isinstance(data, dict) else None
    if not isinstance(origin, str) or urlsplit(origin).hostname != "127.0.0.1":
        raise ValueError("the engine reported an unexpected address")
    return origin


def stop() -> bool:
    """Stop the engine Velune started. True if one was running."""
    global _running
    with _start_lock:
        running, _running = _running, None
        if running is None or running.process.poll() is not None:
            return False
        process = running.process
        assert process.stdin is not None
        try:
            # Ask first: an orderly stop frees GPU memory and finishes cache writes.
            process.stdin.write(b'{"type":"shutdown"}\n')
            process.stdin.flush()
            process.wait(timeout=_STOP_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired):
            _kill(process)
        return True


def _kill(process: subprocess.Popen[bytes]) -> None:
    """End the engine and the worker process that holds the model."""
    import psutil

    try:
        parent = psutil.Process(process.pid)
        family = [*parent.children(recursive=True), parent]
    except psutil.Error:
        return
    for member in family:
        try:
            member.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(family, timeout=5)
