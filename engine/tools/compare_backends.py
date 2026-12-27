"""Compare the decode speed of this engine with llama-server on the same graphics card.

    python tools/compare_backends.py <model file> --tokens <tokens.json> --engine <velune-engine>
        --server <llama-server> --backend cuda_v13=CUDA0 --backend vulkan=Vulkan1 --out <directory>

The programs take turns and never share the card. Every round starts each of them again. The first
request to a new server is slow, because it still builds its kernels, so it is reported as "cold".
A round's warm result is the median of its warm requests, so that one interruption by another
program does not decide it. The slowest and fastest single requests are reported as well.
Speeds count from one token to the next as the client sees them, choice of the token included.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from statistics import median

import psutil
from compare_with_llama import ask_engine, running_server


def stream(port, tokens, count):
    """The tokens of one answer and the time at which each of them arrived."""
    body = {
        "prompt": tokens,
        "n_predict": count,
        "repeat_penalty": 1.0,  # Otherwise the server uses the one written in the model file.
        "temperature": 0,
        "cache_prompt": False,
        "return_tokens": True,
        "ignore_eos": True,
        "stream": True,
    }
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/completion",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    start = time.perf_counter()
    generated, times = [], []
    with urllib.request.urlopen(request, timeout=300) as response:
        for line in response:
            if line.startswith(b"data: {"):
                new = json.loads(line[6:]).get("tokens") or []
                generated += new
                times += [time.perf_counter() - start] * len(new)
    return generated, times


def rate(times):
    """Tokens per second after the first one, whose time belongs to the prompt."""
    return (len(times) - 1) / (times[-1] - times[0])


def summarize(rows):
    """For each engine and state, the median round and how far rounds and requests spread."""
    groups = {}
    for row in rows:
        rounds = groups.setdefault((row["engine"], row["state"]), {})
        rounds.setdefault(row["round"], []).append(row)
    lines = []
    for (engine, state), rounds in groups.items():
        results = [median(row["rate"] for row in group) for group in rounds.values()]
        requests = [row for group in rounds.values() for row in group]
        middle = median(results)
        lines.append(
            {
                "engine": engine,
                "state": state,
                "rounds": len(results),
                "rate": middle,
                "round_spread_percent": 100 * max(abs(r - middle) for r in results) / middle,
                "requests": len(requests),
                "slowest_request": min(row["rate"] for row in requests),
                "fastest_request": max(row["rate"] for row in requests),
                "first_token_seconds": median(row["first_token_seconds"] for row in requests),
            }
        )
    return lines


class Card:
    """Clock speeds, power and memory of the only NVIDIA card while an engine runs."""

    def __enter__(self):
        import pynvml as nv

        nv.nvmlInit()
        self.nv, self.device = nv, nv.nvmlDeviceGetHandleByIndex(0)
        self.samples, self.stopped = [], threading.Event()
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()
        return self

    def _watch(self):
        nv, device = self.nv, self.device
        while not self.stopped.wait(0.05):
            try:
                sample = {
                    "busy": nv.nvmlDeviceGetUtilizationRates(device).gpu,
                    "core_mhz": nv.nvmlDeviceGetClockInfo(device, nv.NVML_CLOCK_GRAPHICS),
                    "memory_mhz": nv.nvmlDeviceGetClockInfo(device, nv.NVML_CLOCK_MEM),
                    "watts": nv.nvmlDeviceGetPowerUsage(device) / 1000,
                    "memory_mib": nv.nvmlDeviceGetMemoryInfo(device).used >> 20,
                }
            except nv.NVMLError:
                continue  # The driver sometimes misses a reading.
            self.samples.append(sample)

    def __exit__(self, *_):
        self.stopped.set()
        self.thread.join()
        self.nv.nvmlShutdown()

    def summary(self):
        busy = [sample for sample in self.samples if sample["busy"] >= 20]
        result = {"peak_memory_mib": max((s["memory_mib"] for s in self.samples), default=None)}
        for name in ("core_mhz", "memory_mhz", "watts"):
            result[name] = median(sample[name] for sample in busy) if busy else None
        return result


def power_state():
    battery = psutil.sensors_battery()
    plan = None
    if os.name == "nt":
        found = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True)
        name = re.search(r"\((.+)\)", found.stdout)
        plan = name and name[1]
    return {"plan": plan, "plugged_in": battery.power_plugged if battery else True}


def server_rows(args, name, device, tokens):
    folder = Path(args.server).parent
    library = next((folder / name).glob("ggml-*.dll"))
    args.server_environment = {
        **os.environ,
        "GGML_BACKEND_PATH": str(library),
        "PATH": os.pathsep.join([str(library.parent), str(folder), os.environ["PATH"]]),
    }
    args.server_option = ["--no-repack", "--device", device]
    args.server_log = Path(args.out) / f"{name}.log"
    with running_server(args) as port:
        for state in ["cold"] + ["warm"] * args.warm:
            with Card() as card:
                generated, times = stream(port, tokens, args.count)
            yield {
                "engine": name,
                "state": state,
                "rate": rate(times),
                "first_token_seconds": times[0],
                "generated": generated,
                **card.summary(),
            }


def engine_rows(args, tokens):
    with Card() as card:
        answer = ask_engine(args, tokens)
    yield {
        "engine": "velune",
        "state": "one process",
        "rate": answer["decode_steps"] / answer["token_seconds"],
        "first_token_seconds": answer["prompt_seconds"],
        "generated": answer["generated"],
        "device": answer["device"],
        **card.summary(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("--tokens", required=True, help="JSON list of prompt tokens")
    parser.add_argument("--engine", required=True)
    parser.add_argument("--engine-option", action="append", default=[])
    parser.add_argument("--server", required=True)
    parser.add_argument("--backend", action="append", default=[], help="folder=device")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--warm", type=int, default=5, help="warm requests per server start")
    parser.add_argument("--count", type=int, default=64)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    if min(args.rounds, args.warm) < 1 or args.count < 2:
        parser.error("Use at least one round, one warm request and two tokens")
    args.gpu_layers = 99
    args.engine = str(Path(args.engine).resolve(strict=True))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "trials.jsonl").exists():
        parser.error("Choose a fresh output directory to avoid mixing benchmark runs")
    tokens = json.loads(Path(args.tokens).read_text())

    arms = [lambda: engine_rows(args, tokens)]
    for backend in args.backend:
        name, device = backend.split("=")
        arms.append(lambda name=name, device=device: server_rows(args, name, device, tokens))
    power = power_state()
    print(power, flush=True)
    rows = []
    for index in range(args.rounds):
        for arm in arms[::-1] if index % 2 else arms:
            for row in arm():
                row["round"] = index + 1
                rows.append(row)
                with (out / "trials.jsonl").open("a") as log:
                    print(json.dumps(row), file=log)
                shown = {key: value for key, value in row.items() if key != "generated"}
                print(shown, flush=True)
    same = all(row["generated"] == rows[0]["generated"] for row in rows)
    result = {"power": power, "same_tokens": same, "engines": summarize(rows)}
    (out / "summary.json").write_text(json.dumps(result, indent=2))
    for line in result["engines"]:
        print(
            f"{line['engine']:10} {line['state']:12} {line['rate']:7.2f} t/s,"
            f" rounds within {line['round_spread_percent']:.1f}%,"
            f" single requests {line['slowest_request']:.2f} to {line['fastest_request']:.2f},"
            f" first token {line['first_token_seconds']:.3f} s"
        )
    if not same:
        sys.exit("The engines generated different tokens.")


if __name__ == "__main__":
    main()
