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
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from platformdirs import user_data_dir

from velune.core.errors.provider import ProviderConnectionError
from velune.core.tls import ssl_context
from velune.providers import engine_resources as resources

_log = logging.getLogger("velune.providers.engine_manager")

#: Folder of an engine build, for development or a drive with more room.
ENGINE_DIR_ENV = "VELUNE_ENGINE_DIR"
HOW_TO_GET = (
    "Install a matching Velune CLI platform wheel or build the Rust engine from "
    "https://github.com/Surya-Hariharan/Velune-CLI/tree/main/engine. "
    f"Use {ENGINE_DIR_ENV} for a custom folder."
)
_TOKEN_ENV = "VELUNE_ENGINE_TOKEN"
_READY_PREFIX = "VELUNE_ENGINE_READY "
_DUTY_ENV = "VELUNE_ROUND_DUTY_FILE"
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
    policy: resources.ResourcePolicy | None = None
    cancelled: threading.Event = field(default_factory=threading.Event)
    busy: threading.Event = field(default_factory=threading.Event)
    failure: str | None = None


_running: _Running | None = None
_start_lock = threading.Lock()
_resource_failure: str | None = None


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
    if not isinstance(items, list):
        return []
    return [
        item
        for item in items
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and isinstance(item.get("context_length"), int)
    ]


def write_json(path: Path, value: Any) -> None:
    """Replace *path* in one step, so a crash cannot leave half a file."""
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(value, indent=2), encoding="utf-8")
    os.replace(partial, path)


def _binary() -> Path:
    name = "velune-engine.exe" if sys.platform == "win32" else "velune-engine"
    return engine_home() / "installation" / "bin" / name


def _bundled_binary() -> Path:
    name = "velune-engine.exe" if sys.platform == "win32" else "velune-engine"
    return Path(__file__).resolve().parents[1] / "bin" / name


def native_enabled() -> bool:
    if os.environ.get("VELUNE_NATIVE_ENGINE"):
        return True
    # Preserve configured server installations. CPU builds use guarded streaming.
    return (
        sys.platform in ("win32", "linux", "darwin")
        and not os.environ.get(ENGINE_DIR_ENV)
        and not (engine_home() / "installation").exists()
        and _bundled_binary().is_file()
    )


def native_binary() -> Path:
    override = os.environ.get("VELUNE_NATIVE_ENGINE")
    return Path(override) if override else _bundled_binary()


def engine_main() -> int:
    """Expose the installed Rust executable without searching PATH or the working directory."""
    binary = native_binary()
    if not binary.is_absolute() or not binary.is_file() or binary.is_symlink():
        print(HOW_TO_GET, file=sys.stderr)
        return 1
    try:
        return subprocess.call([str(binary), *sys.argv[1:]])
    except OSError as exc:
        print(f"Cannot launch Velune engine: {exc}", file=sys.stderr)
        return 1


def installation_issue() -> str | None:
    """Check the native layout without starting a process or probing the GPU."""
    if native_enabled():
        binary = native_binary()
        if (
            not binary.is_absolute()
            or not binary.is_file()
            or (not os.environ.get("VELUNE_NATIVE_ENGINE") and binary.is_symlink())
            or not os.access(binary, os.X_OK)
            or (sys.platform == "win32" and binary.suffix.lower() != ".exe")
        ):
            return "Set VELUNE_NATIVE_ENGINE to the absolute path of the trusted Rust executable"
        try:
            if resources.ResourcePolicy.read(engine_home()):
                return "The native laptop profile cannot apply resources.json. Use the installed backend for custom limits"
        except ProviderConnectionError as exc:
            return str(exc)
        return None
    root = engine_home() / "installation"
    if not root.exists():
        return f"The Velune engine is not installed at {root}"
    manifest = root / "installation.json"
    required = [_binary(), root / "catalog" / "model-planner-inputs.bundle"]
    runtime = root / "runtime"
    if sys.platform == "win32":
        required.extend([runtime / "nvrtc64_120_0.dll", runtime / "nvrtc-builtins64_129.dll"])
    try:
        if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 65536:
            return f"Missing or invalid engine declaration at {manifest}"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or set(data) != {"schemaVersion", "nativeBuild"}
            or type(data["schemaVersion"]) is not int
            or data["schemaVersion"] != 1
            or not isinstance(data["nativeBuild"], str)
            or not data["nativeBuild"].strip()
        ):
            return f"Invalid engine declaration at {manifest}"
        if sys.platform in ("win32", "linux") and (runtime.is_symlink() or not runtime.is_dir()):
            return f"Missing or invalid engine runtime at {runtime}"
        for path in required:
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                return f"Missing or invalid engine file at {path}"
    except ValueError as exc:
        return f"Invalid engine declaration at {manifest} ({exc})"
    except OSError as exc:
        return f"Cannot validate the engine installation at {root} ({exc})"
    return None


def is_installed() -> bool:
    return installation_issue() is None


def is_running() -> bool:
    if native_enabled():
        from velune.providers.native_engine import worker

        return worker.running()
    return _running is not None and _running.process.poll() is None


def energy_window() -> resources.EnergyWindow | None:
    running = _running
    if running and running.policy and running.policy.measure_energy:
        return resources.EnergyWindow()
    return None


def strict_resources() -> bool:
    if (
        native_enabled()
        or _resource_failure
        or (_running and _running.policy and _running.policy.strict)
    ):
        return True
    try:
        policy = resources.ResourcePolicy.read(engine_home())
    except ProviderConnectionError:
        return True
    return bool(policy and policy.strict)


async def ensure_running() -> EngineConnection:
    """The running engine, started first if needed."""
    connection = await asyncio.to_thread(_ensure_running)
    # Delay new work during a spike without blocking cancellation or shutdown.
    running = _running
    if running and running.connection == connection and running.busy.is_set():
        for _ in range(40):
            if running.failure or running.cancelled.is_set() or running.process.poll() is not None:
                raise ProviderConnectionError(running.failure or "The engine stopped.")
            if not running.busy.is_set():
                break
            await asyncio.sleep(0.1)
        else:
            raise ProviderConnectionError(
                "GPU activity has not returned below the configured limit."
            )
    return connection


def _ensure_running() -> EngineConnection:
    global _running
    with _start_lock:
        policy = resources.ResourcePolicy.read(engine_home())
        if _resource_failure:
            raise ProviderConnectionError(_resource_failure)
        if _running is not None and _running.process.poll() is None:
            if policy != _running.policy:
                raise ProviderConnectionError(
                    "Resource settings changed. Restart Velune to apply them."
                )
            return _running.connection
        _running = None
        if issue := installation_issue():
            raise ProviderConnectionError(issue)
        _running = _start(policy)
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
    env.pop(_DUTY_ENV, None)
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


def _require_pacing(*, balance: bool = False) -> None:
    try:
        result = subprocess.run(
            [str(_binary()), "version", "--json"],
            check=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=30,
            env=_environment(""),
        )
        capabilities = json.loads(result.stdout)["capabilities"]
        if balance and "expert_balance_v1" not in capabilities:
            raise ProviderConnectionError(
                "This engine lacks expert balancing. Install a newer engine build."
            )
        if "round_pacing_v1" in capabilities:
            return
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise ProviderConnectionError("Could not verify the engine's pacing support.") from exc
    raise ProviderConnectionError("This engine predates GPU pacing. Install a newer engine build.")


def _watch(running: _Running, guard: resources.PressureGuard, duty_path: Path | None) -> None:
    try:
        _monitor(running, guard, duty_path)
    finally:
        if duty_path:
            duty_path.unlink(missing_ok=True)


def _monitor(running: _Running, guard: resources.PressureGuard, duty_path: Path | None) -> None:
    import psutil

    global _resource_failure
    primed = False
    while not running.cancelled.wait(1.0) and running.process.poll() is None:
        try:
            devices = (
                resources.sample_gpus(require_busy=guard.monitor_activity)
                if guard.limits.get("devices")
                else {}
            )
            previous = guard.feedback()
            cpu = psutil.cpu_percent(interval=None) if guard.balance else None
            # The first non-blocking sample on this thread has no history.
            guard.check(resources.host_memory(), devices, cpu_busy=cpu if primed else None)
            primed = True
            feedback = guard.feedback()
            if duty_path and feedback != previous:
                # The duty and CPU price bytes are independently bounded by Rust.
                with duty_path.open("r+b", buffering=0) as output:
                    if output.write(feedback) != len(feedback):
                        raise OSError("Incomplete scheduler feedback write")
            if guard.busy:
                running.busy.set()
            else:
                running.busy.clear()
        except Exception as exc:
            if running.cancelled.is_set() or running.process.poll() is not None:
                return
            running.failure = f"Engine stopped by resource guard. {exc} Restart Velune to retry."
            _resource_failure = running.failure
            _log.warning("%s", running.failure)
            _kill(running.process)
            return


def _start(policy: resources.ResourcePolicy | None = None) -> _Running:
    home = engine_home()
    home.mkdir(parents=True, exist_ok=True)
    _write_models_config()
    token = secrets.token_urlsafe(32)
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    log_path = home / "engine.log"
    command = _command(home)
    guard = None
    limits_path = None
    duty_path = None
    env = _environment(token)
    try:
        if policy:
            if policy.gpu_target_percent:
                _require_pacing(balance=policy.expert_balance)
            guard = resources.preflight(policy)
            if guard.duty is not None:
                with tempfile.NamedTemporaryFile(dir=home, suffix=".duty", delete=False) as duty:
                    duty_path = Path(duty.name)
                    duty.write(guard.feedback())
                env[_DUTY_ENV] = str(duty_path.resolve())
            with tempfile.NamedTemporaryFile(dir=home, suffix=".json", mode="w", delete=False) as f:
                limits_path = Path(f.name)
                json.dump(guard.limits, f)
            command.extend(
                [
                    f"--memory-limits-config={limits_path}",
                    f"--model-idle-timeout-minutes={policy.idle_minutes}",
                ]
            )
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                command,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                creationflags=flags,
                # The engine ends its whole process group when Velune disappears.
                start_new_session=sys.platform != "win32",
            )
    except OSError as exc:
        if duty_path:
            duty_path.unlink(missing_ok=True)
        if limits_path:
            limits_path.unlink(missing_ok=True)
        raise ProviderConnectionError(f"Could not start the Velune engine: {exc}") from exc

    running = _Running(process, EngineConnection("", token), policy)
    lines: queue.Queue[str | None] = queue.Queue(maxsize=1)
    try:
        threading.Thread(
            target=_read_output, args=(process, lines), name="velune-engine-output", daemon=True
        ).start()
        if guard:
            threading.Thread(
                target=_watch,
                args=(running, guard, duty_path),
                name="velune-resource-guard",
                daemon=True,
            ).start()
        record = lines.get(timeout=_READY_TIMEOUT_S)
        origin = _loopback_origin(record)
        running.connection = EngineConnection(origin, token)
        if guard:
            _verify_resources(running.connection, guard)
        if running.failure:
            raise ProviderConnectionError(running.failure)
    except Exception as exc:
        running.cancelled.set()
        _kill(process)
        if running.failure:
            raise ProviderConnectionError(running.failure) from exc
        if isinstance(exc, ProviderConnectionError):
            raise
        raise ProviderConnectionError(
            f"The Velune engine did not start. Details are in {log_path}"
        ) from exc
    finally:
        if limits_path:
            try:
                limits_path.unlink(missing_ok=True)
            except OSError:
                _log.warning("Could not remove temporary memory limits at %s", limits_path)
    _log.info("Engine ready at %s", origin)
    return running


def _verify_resources(connection: EngineConnection, guard: resources.PressureGuard) -> None:
    import httpx

    with httpx.Client(
        verify=ssl_context(), base_url=connection.origin, trust_env=False, timeout=10
    ) as client:
        response = client.get("/api/v1/hardware", headers=connection.headers)
        response.raise_for_status()
        resources.verify(guard.limits, response.json(), require_busy=guard.monitor_activity)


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
    if native_enabled():
        from velune.providers.native_engine import worker

        return worker.stop()
    with _start_lock:
        running, _running = _running, None
        if running is not None:
            running.cancelled.set()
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
