"""Compare a local Ollama model with predict. Requires psutil.

Run with a matching model blob, Ollama tag, bundled llama-server, engine
binary and a raw prompt file. Use a private output directory for text and IDs.
The ollama_auto arm allows Ollama to select its own device placement.
"""

import argparse
import hashlib
import json
import subprocess
import threading
import time
import urllib.request
from copy import copy
from pathlib import Path

import psutil
from compare_with_llama import call, running_server
from energy import Meter, choose, configuration

MIB = 1 << 20
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def ollama(route, body=None):
    payload = None if body is None else json.dumps(body).encode()
    with HTTP.open("http://127.0.0.1:11434/api/" + route, payload, timeout=360) as response:
        return json.load(response)


def usable_vram():
    """Conservative single-device estimate. No credit for unknown hardware."""
    try:
        import pynvml as nv
    except ImportError:
        return 0
    try:
        nv.nvmlInit()
        try:
            # An offline check cannot select the runtime adapter on a multi-GPU host.
            if nv.nvmlDeviceGetCount() != 1:
                return 0
            info = nv.nvmlDeviceGetMemoryInfo(nv.nvmlDeviceGetHandleByIndex(0))
            return max(0, info.free - (info.total * 15 + 99) // 100)
        finally:
            nv.nvmlShutdown()
    except (nv.NVMLError, OSError):
        return 0


def device_required(mib):
    """Mirror planner::DevicePlan. The selected adapter is checked again at load."""
    weights = mib * MIB
    return weights + max(512 * MIB, (weights + 2) // 3)


def ollama_fits(arm, size, memory):
    # Reserve host RAM even for fully offloaded models. Leave room for KV and scratch.
    host = memory.available - max(1 << 30, memory.total * 15 // 100)
    device = usable_vram() if arm == "ollama_auto" else 0
    return host >= 512 * MIB and size + (1 << 30) <= host + device


def monitor_gpu(stopped, data):
    """Measure device activity independently of the host pressure guard."""
    try:
        import pynvml as nv
    except ImportError:
        return
    try:
        nv.nvmlInit()
    except (nv.NVMLError, OSError):
        return
    try:
        devices = [nv.nvmlDeviceGetHandleByIndex(i) for i in range(nv.nvmlDeviceGetCount())]
        samples = [[] for _ in devices]
        baseline = [nv.nvmlDeviceGetMemoryInfo(device).used for device in devices]
        peak = baseline.copy()
        while not stopped.wait(0.2):
            for i, device in enumerate(devices):
                try:
                    peak[i] = max(peak[i], nv.nvmlDeviceGetMemoryInfo(device).used)
                    samples[i].append(nv.nvmlDeviceGetUtilizationRates(device).gpu)
                except (nv.NVMLError, OSError):
                    continue
        data["gpu_samples"] = [
            {
                "index": i,
                "samples": len(values),
                "peak_delta_mib": (peak[i] - baseline[i]) / MIB,
                "mean_busy_percent": sum(values) / len(values) if values else None,
                "peak_busy_percent": max(values, default=None),
            }
            for i, values in enumerate(samples)
        ]
    except (nv.NVMLError, OSError):
        data["gpu_samples"] = None
    finally:
        nv.nvmlShutdown()


def benchmark(args, arm, text, ids):
    process = None
    memory = psutil.virtual_memory()
    before = memory.available // MIB
    if arm.startswith("ollama") and not ollama_fits(arm, Path(args.model).stat().st_size, memory):
        return {
            "arm": arm,
            "start_free_mib": before,
            "skipped": "Insufficient estimated memory headroom",
        }
    if (
        not arm.startswith("ollama")
        and args.gpu_mib
        and device_required(args.gpu_mib) > usable_vram()
    ):
        return {
            "arm": arm,
            "gpu_mib": args.gpu_mib,
            "skipped": "Insufficient measured GPU headroom",
        }
    data = {"rss_mib": 0, "low_free_mib": before, "start_free_mib": before}
    stopped = threading.Event()

    def monitor():
        while not stopped.wait(0.2):
            free = psutil.virtual_memory().available // MIB
            data["low_free_mib"] = min(data["low_free_mib"], free)
            if process:
                try:
                    cpu = process.cpu_times()
                    data["cpu_seconds"] = cpu.user + cpu.system
                    memory = process.memory_info()
                    rss = memory.rss // MIB
                    data["rss_mib"] = max(data["rss_mib"], rss)
                    if hasattr(memory, "private"):
                        data["private_mib"] = max(data.get("private_mib", 0), memory.private // MIB)
                    if free < 700:
                        process.kill()
                except psutil.Error:
                    pass

    if ollama("ps")["models"]:
        raise RuntimeError("Ollama is busy. Leave the existing session untouched.")
    meter = Meter() if getattr(args, "tune", None) else None
    if meter:
        meter.start()
    watcher = threading.Thread(target=monitor, daemon=True)
    watcher.start()
    gpu_watcher = None
    if arm == "ollama_auto" or (not arm.startswith("ollama") and args.gpu_mib):
        gpu_watcher = threading.Thread(target=monitor_gpu, args=(stopped, data), daemon=True)
        gpu_watcher.start()
    start = time.monotonic()
    try:
        if arm.startswith("ollama"):
            options = {
                "temperature": 0,
                "repeat_penalty": 1.0,
                "seed": 1,
                "num_ctx": 2048,
                "num_predict": 64,
            }
            if arm == "ollama_cpu":
                options["num_gpu"] = 0
            reply = ollama(
                "generate",
                {
                    "model": args.tag,
                    "prompt": text,
                    "raw": True,
                    "stream": False,
                    "keep_alive": "0s",
                    "options": options,
                },
            )
            data.pop("rss_mib")
            data.update(
                prompt_tokens=reply["prompt_eval_count"],
                tokens=reply["eval_count"],
                steps=reply["eval_count"] - 1,
                decode=reply["eval_duration"] / 1e9,
                prompt=reply["prompt_eval_duration"] / 1e9,
                text=reply["response"],
            )
        else:
            cmd = [
                args.engine,
                "predict",
                args.model,
                "--tokens=" + ",".join(map(str, ids)),
                "--count=64",
            ]
            if arm != "default":
                cmd.append("--memory-mib=" + str(int(arm)))
            cmd.append(f"--prefetch={args.prefetch}")
            if args.threads is not None:
                cmd.append(f"--threads={args.threads}")
            if args.gpu_mib:
                cmd.append(f"--gpu-mib={args.gpu_mib}")
                if args.gpu_placement != "first":
                    cmd.append(f"--gpu-placement={args.gpu_placement}")
                if args.gpu_shared:
                    cmd.append("--gpu-shared=on")
            process = psutil.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            stdout, stderr = process.communicate(timeout=420)
            if process.returncode:
                raise RuntimeError(stderr.strip() or "engine stopped")
            r = json.loads(stdout)
            data.update(
                prompt_tokens=len(ids),
                tokens=len(r["generated"]),
                steps=r["decode_steps"],
                decode=r["decode_seconds"],
                prompt=r["prompt_seconds"],
                ids=r["generated"],
                device=r.get("device"),
                device_memory=r.get("device_memory"),
                phases=r.get("phases"),
                gpu_mib=args.gpu_mib,
                memory=r["memory"],
                experts=r["experts"],
            )
        if (data.get("device_memory") or {}).get("bank_releases"):
            data["error"] = "GPU bank released during inference"
        elif data["prompt_tokens"] != len(ids) or data["tokens"] != 64:
            data["error"] = "Token counts differ from the requested workload"
        elif data["decode"] > 0:
            data["rate"] = data["steps"] / data["decode"]
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        data["error"] = str(error)
    finally:
        stopped.set()
        elapsed = time.monotonic() - start
        watcher.join()
        if gpu_watcher is not None:
            gpu_watcher.join(timeout=2)
        if process and process.poll() is None:
            process.kill()
            process.wait()
        if meter:
            data.update(meter.finish())
    if "cpu_seconds" in data and elapsed > 0:
        data["mean_busy_threads"] = data["cpu_seconds"] / elapsed
        data["cpu_percent"] = 100 * data["mean_busy_threads"] / (psutil.cpu_count() or 1)
    return dict(arm=arm, total=elapsed, **data)


def tune(args, out, text, ids):
    variants = {"default": None}
    if args.tune == "prefetch":
        variants.update({"off": "off", "2": "2", "3": "3", "4": "4"})
    else:
        for n in args.worker_counts:
            variants[str(n)] = n
    rows = []
    for i in range(args.rounds):
        keys = list(variants)
        for label in keys[::-1] if i % 2 else keys:
            trial = copy(args)
            if args.tune == "prefetch":
                trial.prefetch = variants[label] or "on"
            else:
                trial.threads = variants[label]
            row = benchmark(trial, args.arms[0], text, ids)
            row.update(setting=label, round=i + 1, threads=trial.threads, prefetch=trial.prefetch)
            rows.append(row)
            with (out / "trials.jsonl").open("a", encoding="utf-8") as log:
                print(json.dumps(row), file=log)
            print(label, row.get("error") or row.get("skipped") or row.get("rate"), flush=True)
            time.sleep(3)
    selected = choose(rows, args.rounds)
    if selected:
        selected["configuration"] = configuration(args, args.arms[0])
        selected["parameter"] = args.tune
        choice = selected["setting"]
        selected["option"] = None if choice == "default" else f"--{args.tune}={choice}"
    (out / "selection.json").write_text(json.dumps(selected, indent=2))
    print(selected or "No comparable energy measurements. Keep current settings.")


def main():
    p = argparse.ArgumentParser()
    for field in ["server", "model", "engine", "prompt", "tag", "out"]:
        p.add_argument("--" + field, required=True)
    p.add_argument("--arms", nargs="+", default=["ollama_auto", "ollama_cpu", "3000", "1000"])
    p.add_argument("--rounds", type=int, default=1)
    p.add_argument(
        "--gpu-sweep", action="store_true", help="Compare CPU and 1, 2, 4, 6 GiB placement"
    )
    p.add_argument("--threads", type=int, help="CPU compute workers for engine arms only")
    p.add_argument("--prefetch", choices=["on", "off", "1", "2", "3", "4"], default="on")
    p.add_argument(
        "--gpu-placement", choices=["first", "prompt", "prompt-cpu", "adaptive"], default="first"
    )
    p.add_argument("--gpu-shared", action="store_true")
    p.add_argument("--gpu-mib", type=int, default=0, help="Expert weight cap for engine arms")
    p.add_argument("--tune", choices=["threads", "prefetch"])
    p.add_argument("--worker-counts", type=int, nargs="+", default=[4, 6, 10])
    args = p.parse_args()
    if args.tune:
        if len(args.arms) != 1 or args.arms[0].startswith("ollama") or args.gpu_sweep:
            p.error("--tune requires one engine arm and a fixed GPU budget")
        if args.tune == "threads" and (args.threads is not None or min(args.worker_counts) < 1):
            p.error("Use positive --worker-counts without --threads during worker tuning")
        if args.tune == "prefetch" and args.prefetch != "on":
            p.error("Read-ahead tuning uses the default reader as its reference")
    if args.threads is not None and args.threads < 1:
        p.error("--threads must be positive")
    args.engine = str(Path(args.engine).resolve(strict=True))
    args.server = str(Path(args.server).resolve(strict=True))
    if args.gpu_sweep and args.gpu_mib:
        p.error("Choose --gpu-sweep or --gpu-mib")
    if not 0 <= args.gpu_mib < 2**32:
        p.error("GPU budget must be a nonnegative 32-bit integer")
    if (args.gpu_placement != "first" or args.gpu_shared) and not (args.gpu_sweep or args.gpu_mib):
        p.error("GPU placement and shared weights require --gpu-mib or --gpu-sweep")
    if args.rounds < 1:
        p.error("Choose a positive round count")
    for arm in args.arms:
        if arm not in {"ollama_auto", "ollama_cpu", "default"} and not (
            arm.isdecimal() and 0 < int(arm) < 2**32
        ):
            p.error("Choose ollama_auto, ollama_cpu, default or a positive MiB budget")
    if ollama("ps")["models"]:
        p.error("Another Ollama session is active")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "trials.jsonl").exists():
        p.error("Choose a fresh output directory to avoid mixing benchmark runs")
    text = Path(args.prompt).read_text(encoding="utf-8")
    args.server_log = out / "tokenizer.log"
    args.gpu_layers = 0
    args.server_option = ["--no-repack"]
    if args.tag not in {m["name"] for m in ollama("tags")["models"]}:
        raise RuntimeError("The specified tag is not locally installed")
    # Keep the local tokenizer connection independent of system proxies.
    urllib.request.install_opener(HTTP)
    with running_server(args) as port:
        ids = call(
            port, "/tokenize", {"content": text, "add_special": True, "parse_special": True}
        )["tokens"]
    (out / "tokens.json").write_text(json.dumps(ids))
    metadata = {
        "prompt_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "prefetch": args.prefetch,
        "threads": args.threads,
        "tune": args.tune,
        "worker_counts": args.worker_counts,
        "gpu_mib": args.gpu_mib,
        "arms": args.arms,
        "gpu_shared": args.gpu_shared,
        "gpu_placement": args.gpu_placement,
        "model_bytes": Path(args.model).stat().st_size,
        "engine_sha256": hashlib.sha256(Path(args.engine).read_bytes()).hexdigest(),
        "ollama": ollama("version")["version"],
    }
    (out / "run.json").write_text(json.dumps(metadata, indent=2))
    print(len(ids), "prompt tokens", flush=True)
    if args.tune:
        return tune(args, out, text, ids)
    budgets = [0, 1024, 2048, 4096, 6144] if args.gpu_sweep else [args.gpu_mib]
    for i in range(args.rounds):
        for arm in args.arms:
            reference = None
            for budget in [0] if arm.startswith("ollama") else budgets:
                args.gpu_mib = budget
                row = benchmark(args, arm, text, ids)
                if "ids" in row and "error" not in row:
                    if not budget:
                        reference = row["ids"]
                    elif args.gpu_sweep:
                        row["matches_cpu"] = None if reference is None else reference == row["ids"]
                        if row["matches_cpu"] is False:
                            row["error"] = "Output differs from CPU reference"
                row.update(round=i + 1, tag=args.tag, gpu_mib=budget)
                with (out / "trials.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
                print(
                    {k: v for k, v in row.items() if k not in ("text", "ids", "experts", "memory")},
                    flush=True,
                )
                time.sleep(3)


if __name__ == "__main__":
    main()
