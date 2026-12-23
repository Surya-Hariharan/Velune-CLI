"""Compare this engine with llama-server, the program Ollama uses, on one model file.

    python tools/compare_with_llama.py <model file> --engine <velune-engine> --server <llama-server>

Both get the same token numbers and always take the best next token. The programs run one after the
other, so they never share memory. The server listens on this computer only and is stopped at the
end. Rounding differs between them, so compare the probabilities, not the last digits.
"""

import argparse
import json
import math
import socket
import subprocess
import sys
import time
import urllib.request

PROMPTS = {
    "text": "The capital of France is Paris. The capital of Japan is",
    "code": "def add(a, b):\n    return a + b\n\ndef multiply(a, b):\n    return",
    "facts": "Water boils at 100 degrees Celsius at sea level. At the top of a high mountain, the "
    "air pressure is lower, so water boils at a",
}


def call(port: int, path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data, {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.load(response)


def ask_server(args) -> dict[str, dict]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    command = [args.server, "-m", args.model, "--host", "127.0.0.1", "--port", str(port)]
    command += ["-c", "2048", "--offline", "-ngl", str(args.gpu_layers), "-np", "1"]
    command += ["--no-warmup"]
    with open(args.server_log, "w", encoding="utf-8") as log:
        server = subprocess.Popen(command, stdout=log, stderr=log)
    try:
        for _ in range(240):
            if server.poll() is not None:
                sys.exit(f"The server stopped. See {args.server_log}")
            try:
                call(port, "/health")
                break
            except OSError:
                time.sleep(0.5)
        answers = {}
        for name, prompt in PROMPTS.items():
            tokens = call(port, "/tokenize", {"content": prompt, "add_special": True})["tokens"]
            started = time.monotonic()
            reply = call(
                port,
                "/completion",
                {"prompt": tokens, "n_predict": args.count, "temperature": 0, "n_probs": 10,
                 "cache_prompt": False, "return_tokens": True, "ignore_eos": True},
            )
            first = reply["completion_probabilities"][0]["top_logprobs"]
            answers[name] = {
                "tokens": tokens,
                "generated": reply["tokens"],
                "candidates": {item["id"]: item["logprob"] for item in first},
                "text": reply["content"],
                "seconds": time.monotonic() - started,
            }
        return answers
    finally:
        server.kill()
        server.wait()


def ask_engine(args, tokens: list[int]) -> dict:
    command = [args.engine, "predict", args.model, *args.engine_option]
    command += ["--tokens=" + ",".join(map(str, tokens)), f"--count={args.count}"]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        sys.exit(result.stderr)
    return json.loads(result.stdout)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("--engine", required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--server-log", default="llama-server.log")
    parser.add_argument("--gpu-layers", type=int, default=99)
    parser.add_argument("--count", type=int, default=16)
    parser.add_argument("--engine-option", action="append", default=[])
    args = parser.parse_args()

    worst = 0.0
    for name, expected in ask_server(args).items():
        actual = ask_engine(args, expected["tokens"])
        found = {item["token"]: item["log_probability"] for item in actual["candidates"]}
        shared = found.keys() & expected["candidates"].keys()
        # The largest difference in probability. Unlikely tokens differ more in their logarithm.
        difference = max(
            abs(math.exp(found[t]) - math.exp(expected["candidates"][t])) for t in shared
        )
        worst = max(worst, difference)
        pairs = zip(actual["generated"], expected["generated"])
        same = next((i for i, (a, b) in enumerate(pairs) if a != b), args.count)
        print(f"{name}: {len(expected['tokens'])} tokens, server continues {expected['text']!r}")
        print(f"  best 10 candidates: {len(shared)} shared, probability differs by {difference:.4f}")
        print(f"  first {same} of {args.count} generated tokens are the same")
        print(
            f"  engine: load {actual['load_seconds']:.1f} s, prompt {actual['prompt_seconds']:.1f} s,"
            f" {args.count / actual['generate_seconds']:.2f} tokens/s"
        )
    print(f"largest probability difference: {worst:.4f}")


if __name__ == "__main__":
    main()
