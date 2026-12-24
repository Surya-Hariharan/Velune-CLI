"""Compare whole answers of this engine and Ollama: time, speed, memory, drive and energy.

    python tools/compare_total.py <gguf> <ollama model> <prompts.json> --state cold --rounds 5 \
        --evict <other gguf> --engine "--gpu-mib=5120 --gpu-graph=on" --out <file.jsonl>

States:
  cold    Each request starts its engine. Another large file is read first, to push the model out of the
          file cache. `drive_gib` shows whether that worked.
  cached  The same without that step, so the file cache keeps what it can.
  loaded  One start for all requests. The first request is marked "first" and is not part of the results.

`--requests` lists <prompt>:<tokens> pairs. Prompts come from a JSON file made by `make_prompts.py`, which
holds the text for Ollama and the token numbers for this engine. Both arms get the same context size.
In the loaded state every request starts with other words, so that no engine can reuse the last prompt.

Arms: `velune`, `ollama`, and `server`, which starts Ollama's own llama-server with `--server-options`.
The arms alternate. Ollama's service must be running with no model loaded.
"""

import argparse
import json
import math
import re
import shlex
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median

import psutil

URL = "http://127.0.0.1:11434"
MIB = 1 << 20
ENGINE = Path(__file__).parents[1] / "target/release/velune-engine.exe"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Failed(Exception):
    """An engine refused, stopped or answered with an error."""


def evict(path, gib):
    """Fills the file cache with another file."""
    step = 32 * MIB
    size = min(path.stat().st_size, int(gib * 1024) * MIB)

    def read(offset):
        with path.open("rb", buffering=0) as file:
            file.seek(offset)
            file.read(step)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(read, range(0, size, step)))


def post(url, body, timeout):
    request = urllib.request.Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    return HTTP.open(request, timeout=timeout)


def loaded():
    with HTTP.open(URL + "/api/ps", timeout=30) as reply:
        return json.load(reply)["models"]


def is_runner(process):
    """Ollama's service starts one of these for each model."""
    name = (process.info["name"] or "").lower()
    if "llama-server" in name:
        return True
    return name == "ollama.exe" and "runner" in " ".join(process.info["cmdline"] or [])


class Watch(threading.Thread):
    """Memory, processor and graphics card use while one request runs.

    `rss` counts mapped file pages, `private` does not. `ram_taken` is how far the free memory of the
    whole computer fell. It leaves the file cache out for every engine alike, so it is the fairest of the three.
    """

    def __init__(self, pid=None):
        super().__init__(daemon=True)
        self.pid = pid
        self.process = None
        self.start_free = self.free = psutil.virtual_memory().available
        self.rss = self.private = 0
        self.cpu = [None, None]
        self.card = []
        self.done = threading.Event()
        try:
            import pynvml as nv

            nv.nvmlInit()
            self.nv, self.device = nv, nv.nvmlDeviceGetHandleByIndex(0)
            self.start_card = nv.nvmlDeviceGetMemoryInfo(self.device).used
        except Exception:  # No NVIDIA card or driver: the fields stay empty.
            self.nv = None

    def find(self):
        if self.pid is not None:
            self.process = psutil.Process(self.pid)
            return
        for process in psutil.process_iter(["name"]):
            process.info["cmdline"] = None
            if is_runner(process):
                self.process = process

    def sample(self):
        self.free = min(self.free, psutil.virtual_memory().available)
        try:
            if self.process is None:
                self.find()
            if self.process is not None:
                memory = self.process.memory_info()
                self.rss = max(self.rss, memory.rss)
                self.private = max(self.private, getattr(memory, "private", 0))
                times = self.process.cpu_times()
                self.cpu[1] = times.user + times.system
                if self.cpu[0] is None:
                    self.cpu[0] = self.cpu[1]
        except psutil.Error:
            # Ollama first starts a short helper with the same name. Look again for the one that stays.
            if self.pid is None:
                self.process, self.cpu = None, [None, None]
        if self.nv:
            try:
                used = self.nv.nvmlDeviceGetMemoryInfo(self.device).used
                busy = self.nv.nvmlDeviceGetUtilizationRates(self.device).gpu
                self.card.append((used, busy))
            except self.nv.NVMLError:
                pass

    def run(self):
        while not self.done.wait(0.1):
            self.sample()

    def finish(self):
        self.done.set()
        self.join()
        card = {}
        if self.card:
            card = {
                "card_mib": max(used for used, _ in self.card) // MIB,
                "card_added_mib": (max(used for used, _ in self.card) - self.start_card) // MIB,
                "card_busy_percent": sum(busy for _, busy in self.card) / len(self.card),
            }
        return {
            "start_free_mib": self.start_free // MIB,
            "lowest_free_mib": self.free // MIB,
            "ram_taken_mib": (self.start_free - self.free) // MIB,
            "rss_mib": self.rss // MIB,
            "private_mib": self.private // MIB,
            "process_cpu_seconds": None if self.cpu[0] is None else self.cpu[1] - self.cpu[0],
            **card,
        }


class Velune:
    """One `serve-tokens` worker."""

    def __init__(self, options):
        self.command = [str(ENGINE), "serve-tokens", options.model, f"--context={options.context}"]
        self.command += shlex.split(options.engine)
        self.limit = options.timeout
        self.child = None

    def start(self):
        pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
        self.child = subprocess.Popen(self.command, text=True, **pipes)
        self.pid = self.child.pid
        # A worker that hangs is stopped, which ends the read below.
        self.timer = threading.Timer(self.limit, self.child.kill)
        self.timer.start()

    def read(self):
        line = self.child.stdout.readline()
        if not line:
            self.child.wait()
            raise Failed(self.child.stderr.read().strip()[:500] or "the engine stopped")
        reply = json.loads(line)
        if "error" in reply:
            raise Failed(json.dumps(reply["error"]))
        return reply

    def ready(self):
        reply = self.read()
        return {"load": reply["load_seconds"], "device": reply["device"]}

    def ask(self, prompt, count):
        begin = time.perf_counter()
        self.child.stdin.write(json.dumps({"tokens": prompt["tokens"], "count": count}) + "\n")
        self.child.stdin.flush()
        reply = self.read()
        # The worker answers once, at the end. The first token exists when the generation begins.
        first = time.perf_counter() - begin - reply["generate_seconds"]
        experts = reply["experts"]
        return {
            "first": first,
            "prompt": reply["prompt_seconds"],
            "speed": reply["decode_steps"] / reply["token_seconds"] if count > 1 else None,
            "tokens": len(reply["generated"]),
            "answer": reply["generated"],
            "expert_hits": experts["device_hits"] + experts["hits"],
            "expert_misses": experts["misses"],
            "expert_gib_read": experts["bytes_read"] / 2**30,
        }

    def stop(self):
        self.timer.cancel()
        self.child.stdin.close()
        try:
            self.child.wait(20)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()


class Stream:
    """What the two HTTP arms share: the arrival times of the pieces of an answer."""

    def pieces(self, url, body, limit):
        begin = time.perf_counter()
        self.arrivals = []
        try:
            with post(url, body, limit) as reply:
                for line in reply:
                    line = line.strip().removeprefix(b"data: ")
                    if not line.startswith(b"{"):
                        continue
                    piece = json.loads(line)
                    if "error" in piece:
                        raise Failed(json.dumps(piece["error"]))
                    if piece.get("response") or piece.get("thinking") or piece.get("tokens"):
                        self.arrivals.append(time.perf_counter() - begin)
                    yield piece
        except urllib.error.HTTPError as error:
            raise Failed(error.read().decode(errors="replace")[:500]) from error
        except OSError as error:
            raise Failed(f"no answer: {error}") from error


class Ollama(Stream):
    """The installed service, as a user has it. A request loads the model if needed."""

    pid = None

    def __init__(self, options):
        self.model = options.ollama
        self.limit = options.timeout
        self.own_template = options.own_template
        self.keep = "10m" if options.state == "loaded" else 0
        self.options = {
            "temperature": 0,
            "repeat_penalty": 1.0,
            "seed": 1,
            "num_ctx": options.context,
            **json.loads(options.ollama_options),
        }

    def start(self):
        pass

    def ready(self):
        return {}

    def ask(self, prompt, count):
        text = prompt["text"]
        if self.own_template:
            text = re.search(r"user\n(.*)<\|im_end\|>", text, re.DOTALL)[1]
        body = {"model": self.model, "prompt": text, "raw": not self.own_template, "stream": True}
        body |= {"keep_alive": self.keep, "options": {**self.options, "num_predict": count}}
        answer = ""
        for piece in self.pieces(URL + "/api/generate", body, self.limit):
            answer += (piece.get("thinking") or "") + (piece.get("response") or "")
            last = piece
        if not self.own_template and last["prompt_eval_count"] != len(prompt["tokens"]):
            raise Failed(f"read {last['prompt_eval_count']} of {len(prompt['tokens'])} tokens")
        steps = last["eval_count"] - 1
        return {
            "load": last["load_duration"] / 1e9,
            "first": self.arrivals[0],
            "prompt": last["prompt_eval_duration"] / 1e9,
            "speed": steps / (last["eval_duration"] / 1e9) if steps else None,
            "tokens": last["eval_count"],
            "prompt_tokens": last["prompt_eval_count"],
            "stopped_by": last.get("done_reason"),
            "answer": answer,
        }

    def stop(self):
        with post(URL + "/api/generate", {"model": self.model, "keep_alive": 0}, 60) as reply:
            reply.read()
        while loaded():
            time.sleep(0.2)


class Server(Stream):
    """Ollama's llama-server with other options, to see what its defaults cost or save."""

    def __init__(self, options):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.command = [options.server, "--model", options.model, "--host", "127.0.0.1"]
        self.command += ["--port", str(self.port), "--offline", "--no-webui", "-np", "1"]
        self.command += ["-c", str(options.context), "-b", "512", "-ub", "512"]
        self.command += shlex.split(options.server_options)
        self.limit = options.timeout
        folder = Path(options.server).parent
        library = folder / "cuda_v13"
        self.environment = {
            **psutil.Process().environ(),
            "GGML_BACKEND_PATH": str(library / "ggml-cuda.dll"),
        }
        self.environment["PATH"] = f"{library};{folder};{self.environment['PATH']}"
        self.log = options.out.with_suffix(".server.log")

    def start(self):
        with self.log.open("w") as log:
            self.child = subprocess.Popen(
                self.command, stdout=log, stderr=log, env=self.environment
            )
        self.pid = self.child.pid
        self.begin = time.perf_counter()

    def ready(self):
        while time.perf_counter() - self.begin < self.limit:
            if self.child.poll() is not None:
                raise Failed("the server stopped: " + self.log.read_text(errors="replace")[-400:])
            try:
                with HTTP.open(f"http://127.0.0.1:{self.port}/health", timeout=5) as reply:
                    reply.read()
                return {"load": time.perf_counter() - self.begin}
            except OSError:
                time.sleep(0.05)
        raise Failed("the server did not start in time")

    def ask(self, prompt, count):
        body = {"prompt": prompt["tokens"], "n_predict": count, "temperature": 0, "stream": True}
        # Without this the server applies the repetition penalty written in the model file, even at temperature 0.
        body |= {
            "repeat_penalty": 1.0,
            "cache_prompt": False,
            "return_tokens": True,
            "ignore_eos": True,
        }
        answer = []
        for piece in self.pieces(f"http://127.0.0.1:{self.port}/completion", body, self.limit):
            answer += piece.get("tokens") or []
            last = piece
        times = last["timings"]
        steps = times["predicted_n"] - 1
        return {
            "first": self.arrivals[0],
            "prompt": times["prompt_ms"] / 1e3,
            "speed": steps / (times["predicted_ms"] / 1e3) if steps else None,
            "tokens": times["predicted_n"],
            "answer": answer,
        }

    def stop(self):
        self.child.kill()
        self.child.wait()


ARMS = {"velune": Velune, "ollama": Ollama, "server": Server}


def variant(prompt, number):
    """The same prompt with another beginning, so that no engine can reuse the last one."""
    heads = prompt.get("variants")
    return heads[number % len(heads)] if heads else prompt


def temperature():
    try:
        import pynvml as nv

        nv.nvmlInit()
        return nv.nvmlDeviceGetTemperature(nv.nvmlDeviceGetHandleByIndex(0), 0)
    except Exception:  # Only a note for the reader of the results.
        return None


def session(options, arm, prompts, requests, number, save):
    """Starts one engine, sends the requests and stops it. Gives one row for each request."""
    from energy import Meter

    engine = ARMS[arm](options)
    running = False
    for index, (name, count) in enumerate(requests):
        row = {"arm": arm, "label": options.label, "state": options.state, "round": number}
        row |= {"prompt_name": name, "count": count, "temperature": temperature()}
        if options.state == "loaded" and index == 0:
            row["state"] = "first"
        meter = Meter() if options.state != "loaded" or count >= 512 else None
        if meter:
            meter.start()
        watch = Watch(engine.pid if running else None)
        drive = psutil.disk_io_counters().read_bytes
        psutil.cpu_percent()
        begin = time.perf_counter()
        try:
            if not running:
                engine.start()
                running = True
                watch.pid = engine.pid
                watch.start()
                row |= engine.ready()
            else:
                watch.start()
            started = time.perf_counter() - begin
            prompt = variant(prompts[name], number * len(requests) + index)
            row["prompt_tokens"] = len(prompt["tokens"])
            row |= engine.ask(prompt, count)
            row["first"] += started
        except Failed as error:
            row["error"] = str(error)
        row["total"] = time.perf_counter() - begin
        row["cpu_percent"] = psutil.cpu_percent()
        row["drive_gib"] = (psutil.disk_io_counters().read_bytes - drive) / 2**30
        row |= watch.finish()
        if meter:
            row |= meter.finish()
        save(row)
        if "error" in row:
            break
    if running:
        engine.stop()


def summary(rows):
    """Median, lowest and highest value of every number, for each arm and kind of request."""
    groups = {}
    for row in rows:
        if "error" not in row and row.get("state") != "first":
            key = tuple(row.get(k) for k in ("label", "arm", "state", "prompt_name", "count"))
            groups.setdefault(key, []).append(row)
    out = {}
    for key, mine in groups.items():
        values = {"runs": len(mine), "same_answer": len({str(r.get("answer")) for r in mine}) == 1}
        for name in mine[0]:
            numbers = [row.get(name) for row in mine]
            if name not in ("round", "count") and all(
                isinstance(n, (int, float)) and math.isfinite(n) for n in numbers
            ):
                values[name] = [round(f(numbers), 3) for f in (median, min, max)]
        out[" ".join(str(part) for part in key if part)] = values
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model")
    parser.add_argument("ollama")
    parser.add_argument("prompts", type=Path)
    parser.add_argument("--state", choices=["cold", "cached", "loaded"], default="cold")
    parser.add_argument("--requests", default="bakery:64,code:64,history:64")
    parser.add_argument("--arms", default="velune,ollama")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--evict", type=Path, help="another large file, for the cold state")
    parser.add_argument("--evict-gib", type=float, default=8)
    parser.add_argument("--engine", default="", help="options of this engine")
    parser.add_argument("--ollama-options", default="{}", help="JSON, added to the request")
    parser.add_argument(
        "--own-template",
        action="store_true",
        help="let Ollama format the prompt. For models that only Ollama runs, so nothing is compared",
    )
    parser.add_argument("--server", help="Ollama's llama-server, for the server arm")
    parser.add_argument("--server-options", default="")
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--label", default="", help="a name for this set of options")
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    arms = options.arms.split(",")
    if options.state == "cold" and options.evict is None:
        parser.error("--state cold needs --evict")
    if "server" in arms and not options.server:
        parser.error("the server arm needs --server")
    if "ollama" in arms and loaded():
        parser.error("Ollama already has a model loaded, it is left alone")
    prompts = json.loads(options.prompts.read_text(encoding="utf8"))
    requests = []
    for item in options.requests.split(","):
        name, count = re.fullmatch(r"(\w+):(\d+)", item).groups()
        requests.append((name, int(count)))
    rows = []

    def save(row):
        rows.append(row)
        with options.out.open("a", encoding="utf8") as out:
            out.write(json.dumps(row) + "\n")
        shown = "error total first load prompt speed tokens drive_gib ram_taken_mib lowest_free_mib"
        shown = {k: row[k] for k in (shown + " rss_mib card_added_mib").split() if k in row}
        shown = {k: round(v, 2) if isinstance(v, float) else v for k, v in shown.items()}
        print(row["arm"], row["state"], f"{row['prompt_name']}:{row['count']}", shown, flush=True)

    for number in range(options.rounds):
        for arm in arms if number % 2 == 0 else arms[::-1]:
            if options.state == "loaded":
                session(options, arm, prompts, requests, number, save)
                continue
            if options.state == "cold":
                evict(options.evict, options.evict_gib)
            session(options, arm, prompts, [requests[number % len(requests)]], number, save)
    for name, values in summary(rows).items():
        print(name, json.dumps(values))


if __name__ == "__main__":
    main()
