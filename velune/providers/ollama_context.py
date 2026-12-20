"""How large a context window to run an Ollama model with.

Ollama does not use the window a model was trained for. Unless each request
says otherwise it picks a default from the GPU size (4,096 tokens on 8 GB),
and silently drops the start of anything longer. Velune's tool definitions
alone take about 2,700 tokens, so that default left almost nothing.

Asking for the full trained window is no better: the memory for it grows with
its size, and once the model no longer fits on the GPU part of it runs on the
CPU (measured on 8 GB: mistral:7b drops from 50 to 21 tokens/s at 32k, while
qwen2.5-coder:7b is as fast at 16k as at 4k). So the window is the largest step
that fits, worked out from the model's own layer sizes.

Order: ``num_ctx`` set on the model itself (Modelfile) → the
``OLLAMA_CONTEXT_LENGTH`` environment variable → the largest step that fits.

Discovery (what Velune shows and budgets for) and the chat adapter (what is
sent as ``num_ctx``) both use :func:`context_window`, so they cannot disagree.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger("velune.providers.ollama_context")

_GIB = 1024**3
_STEPS = (
    131_072, 98_304, 65_536, 49_152, 32_768, 24_576, 16_384, 12_288, 8_192,
)  # fmt: skip
# Below this the tool definitions leave too little room, so it is used even if
# part of the model then runs on the CPU. It is also the choice without a GPU,
# where reading a longer prompt would take minutes.
_FLOOR = 8_192
_LAST_RESORT = 4_096
# Sliding-window layers also hold the batch being read.
_SLIDING_MARGIN = 512

# (base URL, model) → window. Refreshed by every discovery scan.
_windows: dict[tuple[str, str], int] = {}


def context_bytes(model_info: dict[str, Any], tokens: int) -> int | None:
    """Memory a window of *tokens* takes (16-bit keys and values), or None if unknown.

    Sliding-window layers only keep their last few tokens, however large the window is.
    """
    arch = model_info.get("general.architecture")

    def field(name: str) -> Any:
        return model_info.get(f"{arch}.{name}")

    layers, heads = field("block_count"), field("attention.head_count")
    kv_heads = field("attention.head_count_kv") or heads
    if isinstance(heads, list):  # some architectures list a count per layer
        heads = max(heads, default=0)
    width = field("attention.key_length")
    if not width and field("embedding_length") and heads:
        width = field("embedding_length") // heads
    if not (layers and kv_heads and width):
        return None
    per_layer = kv_heads if isinstance(kv_heads, list) else [kv_heads] * layers
    sliding, pattern = field("attention.sliding_window"), field("attention.sliding_window_pattern")
    if not (sliding and isinstance(pattern, list) and len(pattern) == len(per_layer)):
        pattern = [False] * len(per_layer)
    # Looped layers run several times per token and keep a cache for each pass.
    loop = range(field("loop.start") or 0, field("loop.end") or 0)
    passes = field("loop.count") or 1
    cells = 0
    for index, (heads_here, slides) in enumerate(zip(per_layer, pattern, strict=True)):
        kept = min(tokens, sliding + _SLIDING_MARGIN) if slides else tokens
        cells += heads_here * kept * (passes if index in loop else 1)
    return int(cells * width * 4) or None


def _trained_window(model_info: dict[str, Any]) -> int | None:
    value = model_info.get(f"{model_info.get('general.architecture')}.context_length")
    return value if isinstance(value, int) and value > 0 else None


def _configured_window(parameters: Any) -> int | None:
    """``num_ctx`` from the model's own parameters, as ``/api/show`` prints them."""
    for line in str(parameters or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].lower() == "num_ctx" and parts[1].isdigit():
            return int(parts[1]) or None
    return None


def _gpu_budget(gpu: dict[str, Any]) -> float | None:
    """Bytes of GPU memory a model may use, or None without a known GPU.

    Ollama also needs working memory and the desktop uses some: on an 8 GB card
    it starts moving layers to the CPU at about 6 GB.
    """
    total = gpu.get("vram_total_gb")
    if not gpu.get("has_gpu") or not total:
        return None
    if gpu.get("gpu_type") == "apple_silicon":  # memory shared with the system
        return total * 0.66 * _GIB
    return (total - min(2.0, max(1.0, total * 0.25))) * _GIB


def choose_window(
    show: dict[str, Any],
    size_bytes: int,
    gpu: dict[str, Any] | None,
    ram_bytes: int | None = None,
) -> int:
    """The window for a model from its ``/api/show`` reply, file size and the hardware.

    *gpu* is None when the hardware is unknown (Ollama on another machine).
    """
    info = show.get("model_info") or {}
    trained = _trained_window(info)

    def within(tokens: int) -> int:
        return min(tokens, trained) if trained else tokens

    configured = _configured_window(show.get("parameters"))
    if configured:
        return configured
    from_env = os.environ.get("OLLAMA_CONTEXT_LENGTH", "").strip()
    if from_env.isdigit() and int(from_env):
        return within(int(from_env))
    if show.get("remote_model"):  # runs in Ollama's cloud, not on this machine
        return trained or _FLOOR

    floor_bytes = context_bytes(info, within(_FLOOR))
    budget = _gpu_budget(gpu) if gpu else None
    if floor_bytes and size_bytes and budget:
        for step in _STEPS:
            if size_bytes + (context_bytes(info, within(step)) or 0) <= budget:
                return within(step)
    if floor_bytes and size_bytes and gpu is not None and ram_bytes:
        # Larger than the GPU (or there is none): it must at least fit in memory.
        if size_bytes + floor_bytes > (budget or 0) + ram_bytes * 0.7:
            return within(_LAST_RESORT)
    return within(_FLOOR)


def _hardware(base_url: str) -> tuple[dict[str, Any] | None, int | None]:
    """(GPU info, RAM in bytes); (None, None) if Ollama runs on another machine."""
    if urlsplit(base_url).hostname not in ("localhost", "127.0.0.1", "::1"):
        return None, None
    from velune.providers.discovery.gpu import GPUDetector

    try:
        import psutil

        ram = int(psutil.virtual_memory().total)
    except Exception:
        ram = None
    return GPUDetector().detect(), ram


async def context_window(
    client: httpx.AsyncClient,
    base_url: str,
    model: str,
    size_bytes: int | None = None,
    *,
    refresh: bool = False,
) -> int | None:
    """The window to run *model* with, or None if Ollama could not describe it."""
    key = (base_url.rstrip("/"), model)
    if not refresh and key in _windows:
        return _windows[key]
    try:
        if size_bytes is None:
            tags = (await client.get(f"{key[0]}/api/tags")).json()
            sizes = {m.get("name"): m.get("size") for m in tags.get("models") or []}
            size_bytes = sizes.get(model) or sizes.get(f"{model}:latest") or 0
        response = await client.post(f"{key[0]}/api/show", json={"model": model})
        response.raise_for_status()
        # The first GPU probe starts a subprocess.
        gpu, ram = await asyncio.to_thread(_hardware, key[0])
        window = choose_window(response.json(), int(size_bytes or 0), gpu, ram)
    except Exception as exc:  # a missing window must never stop a chat turn
        logger.debug("Could not work out the context window of %s: %s", model, exc)
        return None
    _windows[key] = window
    return window
