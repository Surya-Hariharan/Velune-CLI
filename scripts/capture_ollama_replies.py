"""Record how real Ollama models answer Velune, as offline test data.

    python scripts/capture_ollama_replies.py qwen2.5-coder:7b mistral:7b

Sends a few fixed prompts with Velune's real tool definitions and local-model
instructions, and writes the raw replies (before any cleaning) to
``tests/fixtures/ollama_replies/<model>.json``. ``tests/test_ollama_replies.py``
replays them. No tool is ever run. ``--no-guidance`` leaves the local-model
instructions out and only prints, to compare behaviour with and without them.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import httpx

from velune.cli.handlers.prompt_context import (
    _LOCAL_MODEL_INSTRUCTIONS,
    _execution_mode_instructions,
)
from velune.cli.handlers.tool_chat import is_small_talk
from velune.orchestration.tool_loop import ToolLoopRunner
from velune.permissions import ExecutionMode
from velune.providers.adapters._local_output import ReplyCleaner
from velune.providers.endpoints import ollama_base_url
from velune.tools.subsystems import _create_tool_registry

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "ollama_replies"
PROMPTS = {
    "greeting": "Hello",
    "name": "My name is Ada, what is your name?",
    "general": "What is the capital of France?",
    "read": "Read pyproject.toml and tell me the project name",
    "code": "Show me a Python function that reverses a string. Do not create a file.",
    "json": "Give me a JSON object with the name and age of a made-up person.",
}


def tool_definitions() -> list[dict]:
    services = {"runtime.execution_executor": SimpleNamespace(sandbox=None)}
    container = SimpleNamespace(get=services.get, has=services.__contains__)
    env = SimpleNamespace(container=container, workspace=Path.cwd(), config=None)
    return ToolLoopRunner(None, _create_tool_registry(env)).build_tool_definitions()


def ask(client: httpx.Client, model: str, system: str, prompt: str, tools: list[dict]) -> dict:
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "stream": False,
        "options": {"temperature": 0.3, "seed": 7, "num_predict": 1024},
    }
    if tools:
        payload["tools"] = tools
    response = client.post("/api/chat", json=payload)
    if response.status_code == 400 and tools and "does not support tools" in response.text:
        return ask(client, model, system, prompt, [])
    data = response.json()
    if response.is_error:
        return {"tools": bool(tools), "error": data.get("error", response.text)}
    message = data["message"]
    return {
        "tools": bool(tools),
        "content": message.get("content", ""),
        "thinking": bool(message.get("thinking")),
        "tool_calls": [c["function"] for c in message.get("tool_calls") or []],
        "done_reason": data.get("done_reason"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("models", nargs="+")
    parser.add_argument("--no-guidance", action="store_true")
    args = parser.parse_args()

    tools = tool_definitions()
    repl = SimpleNamespace(_execution_mode=ExecutionMode.MANUAL)
    with httpx.Client(base_url=ollama_base_url(), timeout=300) as client:
        for model in args.models:
            # A neutral workspace path: replies may repeat it.
            system = f"Velune session — mode: normal, model: {model}."
            modes = _execution_mode_instructions(repl, PurePosixPath("/workspace"))
            replies = {}
            for key, prompt in PROMPTS.items():
                # The same choices as build_turn_context and run_tool_chat.
                if args.no_guidance:
                    offered, text = tools, system + modes
                elif is_small_talk(prompt):
                    offered, text = [], system + _LOCAL_MODEL_INSTRUCTIONS
                else:
                    offered, text = tools, system + modes + _LOCAL_MODEL_INSTRUCTIONS
                reply = {"prompt": prompt, **ask(client, model, text, prompt, offered)}
                replies[key] = reply
                cleaner = ReplyCleaner(offered if reply["tools"] else None)
                shown = cleaner.feed(reply.get("content", ""))
                shown += cleaner.finish(parse_calls=not reply.get("tool_calls"))
                calls = [c["name"] for c in reply.get("tool_calls", [])]
                calls += [f"{c.name} (from text)" for c in cleaner.calls]
                detail = reply.get("error") or shown
                print(f"{model:18} {key:9} calls={calls} shown={detail[:150]!r}", flush=True)
            # Free the GPU before the next model.
            client.post("/api/generate", json={"model": model, "keep_alive": 0})
            if not args.no_guidance:
                OUT.mkdir(parents=True, exist_ok=True)
                name = model.replace(":", "_").replace("/", "_")
                text = json.dumps(
                    {"model": model, "replies": replies}, indent=2, ensure_ascii=False
                )
                (OUT / f"{name}.json").write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
