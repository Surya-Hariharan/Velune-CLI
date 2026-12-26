"""Compare this engine with llama-server, the program Ollama uses, on one model file.

    python tools/compare_with_llama.py <model file> --engine <velune-engine> --server <llama-server>

For a model larger than memory, add --server-option=--no-repack, so that the server does not copy
the weights out of the file.

Both get the same token numbers and always take the best next token. The programs run one after the
other, so they never share memory. The server listens on this computer only and is stopped at the
end.

This finds large mistakes only. llama-server rounds the inputs of packed weights to 8 bits and this
engine does not, so where several tokens are likely the probabilities can differ a lot. Its
processor and graphics card versions differ from each other in the same way. To check the formulas
exactly, use check_tiny_with_llama.py.
"""

import argparse
import json
import math
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager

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
    with urllib.request.urlopen(request, timeout=900) as response:
        return json.load(response)


@contextmanager
def running_server(args):
    """Start the server, give its port, and stop it at the end."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    command = [args.server, "-m", args.model, "--host", "127.0.0.1", "--port", str(port)]
    command += ["-c", "2048", "--offline", "-ngl", str(args.gpu_layers), "-np", "1"]
    command += ["--no-warmup", *args.server_option]
    with open(args.server_log, "w", encoding="utf-8") as log:
        environment = getattr(args, "server_environment", None)
        server = subprocess.Popen(command, stdout=log, stderr=log, env=environment)
    try:
        for _ in range(240):
            if server.poll() is not None:
                sys.exit(f"The server stopped. See {args.server_log}")
            try:
                call(port, "/health")
                break
            except OSError:
                time.sleep(0.5)
        yield port
    finally:
        server.kill()
        server.wait()


def complete(port: int, tokens: list[int], count: int, shown: int = 10) -> dict:
    """The server's next tokens, and the probabilities of the best candidates for each of them."""
    reply = call(
        port,
        "/completion",
        {
            "prompt": tokens,
            "n_predict": count,
            "repeat_penalty": 1.0,  # Otherwise the server uses the one written in the model file.
            "temperature": 0,
            "n_probs": shown,
            "cache_prompt": False,
            "return_tokens": True,
            "ignore_eos": True,
        },
    )
    return {
        "tokens": tokens,
        "generated": reply["tokens"],
        "candidates": [
            {item["id"]: math.exp(item["logprob"]) for item in step["top_logprobs"]}
            for step in reply["completion_probabilities"]
        ],
        "text": reply["content"],
    }


def ask_server(args) -> dict[str, dict]:
    with running_server(args) as port:
        answers = {}
        for name in args.prompt or PROMPTS:
            text = {"content": PROMPTS[name], "add_special": True}
            tokens = call(port, "/tokenize", text)["tokens"]
            answers[name] = complete(port, tokens, args.count)
        return answers


def ask_engine(args, tokens: list[int]) -> dict:
    command = [args.engine, "predict", args.model, "--gpu-graph=off", *args.engine_option]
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
    parser.add_argument(
        "--max-difference",
        type=float,
        help="Fail on a token or candidate-set mismatch, or a larger probability error.",
    )
    parser.add_argument("--prompt", action="append", choices=PROMPTS, help="default: all")
    parser.add_argument("--engine-option", action="append", default=[])
    parser.add_argument("--server-option", action="append", default=[])
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")
    if args.max_difference is not None and not 0 <= args.max_difference <= 1:
        parser.error("--max-difference must be in [0, 1]")

    worst = 0.0
    mismatch = False
    for name, expected in ask_server(args).items():
        actual = ask_engine(args, expected["tokens"])
        print(f"{name}: {len(expected['tokens'])} tokens, server continues {expected['text']!r}")
        for step, (ours, theirs) in enumerate(
            zip(actual["generated"], expected["generated"], strict=True)
        ):
            found = {
                item["token"]: math.exp(item["log_probability"])
                for item in actual["candidates"][step]
            }
            wanted = expected["candidates"][step]
            shared = found.keys() & wanted.keys()
            missing = sum(wanted[t] for t in wanted.keys() - shared)
            extra = sum(found[t] for t in found.keys() - shared)
            mismatch |= not shared or found.keys() != wanted.keys() or ours != theirs
            difference = max((abs(found[t] - wanted[t]) for t in shared), default=1.0)
            worst = max(worst, difference)
            print(
                f"  token {step + 1}: {len(shared)} of 10 candidates shared,"
                f" shared probability difference {difference:.4f},"
                f" unmatched mass server {missing:.4f}, engine {extra:.4f}"
            )
            if ours != theirs:
                # From here on the two texts differ, so later steps cannot be compared.
                for token in (ours, theirs):
                    print(
                        f"    token {token}: engine {found.get(token, 0):.4f},"
                        f" server {wanted.get(token, 0):.4f}"
                    )
                break
        seconds = actual["decode_seconds"]
        steps = actual["decode_steps"]
        speed = f"{steps / seconds:.2f} decode steps/s" if seconds and steps else "no decode steps"
        print(
            f"  engine: load {actual['load_seconds']:.1f} s, prompt {actual['prompt_seconds']:.1f} s,"
            f" {speed}"
        )
    print(f"largest shared probability difference: {worst:.4f}")
    if args.max_difference is not None and (mismatch or worst > args.max_difference):
        sys.exit("Comparison failed the requested tolerance or candidate agreement.")


if __name__ == "__main__":
    main()
