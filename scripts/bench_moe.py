"""Preview or run one cold-request MoE comparison. Run with python -m scripts.bench_moe."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from time import perf_counter

import httpx

from velune.core.errors.provider import ProviderConnectionError
from velune.providers import engine_manager as manager
from velune.providers import engine_resources as r
from velune.providers.engine_models import EngineModels
from velune.providers.engine_select import is_moe_file
from velune.providers.ollama_store import MANIFEST_DIRS, OllamaModelStore

PROMPT = "List integers from 1 through 50 separated by spaces. Output only the numbers."
LIMIT = 32


def smallest(root: Path) -> tuple[str, Path, tuple[str, ...]]:
    store = OllamaModelStore(root)
    candidates = [
        (m.model_path.stat().st_size, m.name, m.model_path)
        for m in store.list_models()
        if m.model_path and m.model_path.is_file() and is_moe_file(m.model_path)
    ]
    if not candidates:
        raise ValueError("No local MoE model file found")
    _, name, path = min(candidates)
    digests = set()
    for directory in MANIFEST_DIRS:
        tree = root / directory
        for file in tree.rglob("*"):
            if not file.is_file() or store._reconstruct_name(file.relative_to(tree)) != name:
                continue
            raw = file.read_bytes()
            # Hash only manifests that independently identify this exact weight.
            # A multi-format index alone cannot prove which format the daemon uses.
            weights = [
                layer["digest"].replace(":", "-")
                for layer in json.loads(raw).get("layers", [])
                if layer["mediaType"] == "application/vnd.ollama.image.model"
            ]
            if weights == [path.name]:
                digests.add(hashlib.sha256(raw).hexdigest())
    if not digests:
        raise ValueError("Cannot verify a single GGUF against an Ollama manifest")
    return name, path, tuple(sorted(digests))


def snapshot():
    try:
        return r.sample_gpus(require_busy=True, energy=True)
    except ProviderConnectionError:
        # Activity and memory are mandatory. Energy counters are optional.
        return r.sample_gpus(require_busy=True)


async def measure(client, route, payload, policy):
    guard = r.preflight(policy)
    before = snapshot()
    initial = r.host_memory()
    guard.check(initial, before, startup=True)
    ram = initial.free
    peak_mib = 0
    samples = []
    start = perf_counter()
    task = asyncio.create_task(client.post(route, json=payload))
    try:
        while True:
            await asyncio.wait([task], timeout=0.25)
            devices = snapshot()
            host = r.host_memory()
            guard.check(host, devices)
            if devices.keys() != before.keys():
                raise RuntimeError("GPU inventory changed")
            if ram - host.free > policy.ram_limit_mib * r.MIB:
                raise RuntimeError("System RAM consumption exceeded the comparison budget")
            for key, gpu in devices.items():
                if before[key].memory.free - gpu.memory.free > policy.vram_limit_mib * r.MIB:
                    raise RuntimeError("GPU memory consumption exceeded the comparison budget")
                peak_mib = max(peak_mib, (gpu.memory.total - gpu.memory.free) / r.MIB)
            now = perf_counter()
            samples.append((now, max(g.busy for g in devices.values())))
            if now - start >= 60:
                raise TimeoutError("Comparison request exceeded 60 seconds")
            if task.done():
                break
        data = task.result().raise_for_status().json()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    if route == "/api/chat":
        tokens, output = data["eval_count"], data["message"]["content"]
    else:
        tokens, output = (
            data["usage"]["completion_tokens"],
            data["choices"][0]["message"]["content"],
        )
    if type(tokens) is not int or not 0 < tokens <= LIMIT or not output.strip():
        raise ValueError("Invalid token count or empty response")
    seconds = now - start
    previous = start
    activity = 0.0
    for stamp, busy in samples:
        activity += (stamp - previous) * busy
        previous = stamp
    return {
        "output": output,
        "tokens": tokens,
        "seconds": seconds,
        "tokens_per_second": tokens / seconds,
        "peak_device_mib": peak_mib,
        "samples": len(samples),
        "mean_busy_percent": activity / seconds if seconds >= 2 and len(samples) >= 4 else None,
        **r.energy_delta(before, devices, tokens),
    }


def comparison(base, trial):
    def ratio(key):
        if not base.get(key) or trial.get(key) is None:
            return None
        return 100 * (1 - trial[key] / base[key])

    return {
        "activity_reduction_percent": ratio("mean_busy_percent"),
        "gpu_joules_per_token_reduction_percent": ratio("gpu_window_joules_per_output_token"),
        "throughput_retained_percent": 100 * trial["tokens_per_second"] / base["tokens_per_second"],
        "same_output": trial["output"] == base["output"],
    }


async def check_ollama(ollama, name, digests):
    tags = (await ollama.get("/api/tags")).raise_for_status().json()["models"]
    if not any(m["name"] == name and m["digest"].removeprefix("sha256:") in digests for m in tags):
        raise ValueError("Local Ollama server and on-disk manifest disagree")
    if (await ollama.get("/api/ps")).raise_for_status().json()["models"]:
        raise RuntimeError("Ollama already has a loaded model")


async def pair(name, path, digests, policy):
    if manager.is_running():
        raise RuntimeError("Run in a fresh process")
    messages = [{"role": "user", "content": PROMPT}]
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:11434", trust_env=False, timeout=60
    ) as ollama:
        await check_ollama(ollama, name, digests)
        base = await measure(
            ollama,
            "/api/chat",
            {
                "model": name,
                "messages": messages,
                "stream": False,
                "keep_alive": 0,
                "options": {"temperature": 0, "num_predict": LIMIT},
            },
            policy,
        )
        for _ in range(20):
            if not (await ollama.get("/api/ps")).raise_for_status().json()["models"]:
                break
            await asyncio.sleep(0.5)
        else:
            raise RuntimeError("Ollama has not unloaded. Skipping Rust.")
    r.preflight(policy)
    if r.ResourcePolicy.read(manager.engine_home()) != policy:
        raise RuntimeError("Resource settings changed during the comparison")
    try:
        connection = await manager.ensure_running()
        async with EngineModels(connection) as models:
            model, reason = await models.model_for_file(path)
        if model is None:
            raise RuntimeError(reason)
        async with httpx.AsyncClient(
            base_url=connection.origin, headers=connection.headers, trust_env=False, timeout=60
        ) as engine:
            trial = await measure(
                engine,
                "/v1/chat/completions",
                {
                    "model": model.model_id,
                    "messages": messages,
                    "stream": False,
                    "temperature": 0,
                    "max_tokens": LIMIT,
                },
                policy,
            )
    finally:
        manager.stop()
    return {"ollama": base, "velune": trial, **comparison(base, trial)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    name, path, digests = smallest(args.root)
    print(
        json.dumps(
            {"model": name, "weights_mib": path.stat().st_size / r.MIB, "manifests": digests}
        )
    )
    policy = r.ResourcePolicy.read(manager.engine_home())
    issues = []
    if not policy or not all(
        (
            policy.expert_balance,
            policy.strict,
            policy.ram_limit_mib,
            policy.vram_limit_mib,
            policy.ram_reserve_mib,
            policy.vram_reserve_mib,
            policy.gpu_busy_percent,
        )
    ):
        issues.append(
            "Requires a strict balancing policy with explicit memory caps, reserves and GPU cutoff"
        )
    try:
        manager._require_pacing(balance=True)
    except ProviderConnectionError as exc:
        issues.append(str(exc))
    if issues:
        print(*issues, sep="\n")
    if args.run:
        if issues or policy is None:
            raise SystemExit("Comparison blocked before generation")
        print(json.dumps(asyncio.run(pair(name, path, digests, policy)), indent=2))


if __name__ == "__main__":
    main()
