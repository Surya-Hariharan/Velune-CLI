"""Make a tiny LFM2 mixture-of-experts model and the results it must give.

    python tools/tiny_model.py        (needs numpy)

It writes two files to crates/fixtures/data:

- tiny.gguf           a complete model with random weights, about 40 KB
- tiny.expected.json  the result of every stage for one prompt

This is a second, separate implementation of the forward pass. It uses 64-bit numbers and the
plainest possible loops, and it shares no code with the engine. When a test fails, the first stage
that differs shows where to look.
"""

import json
import struct
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent.parent / "crates/fixtures/data"
PROMPT = [1, 7, 9, 7, 30, 2]

WIDTH, VOCABULARY, HEADS, HEAD_WIDTH = 16, 32, 4, 4
KEY_VALUE_HEADS = [0, 2, 2, 0]  # for each layer; 0 is a short convolution
DENSE_LAYERS, DENSE_WIDTH = 2, 20
EXPERTS, EXPERTS_USED, EXPERT_WIDTH, EXPERT_SCALE = 5, 2, 12, 1.5
CONV_LENGTH, EPSILON, ROTATION_BASE = 3, 1e-5, 10000.0


def make_tensors() -> dict[str, np.ndarray]:
    """Weights by name. An array of shape (rows, columns) has GGUF dimensions [columns, rows]."""
    rng = np.random.default_rng(1)

    def weights(*shape: int) -> np.ndarray:
        return (rng.normal(size=shape) * 0.4).astype(np.float32)

    def norm(size: int) -> np.ndarray:
        return rng.uniform(0.5, 1.5, size).astype(np.float32)

    tensors = {
        "token_embd.weight": weights(VOCABULARY, WIDTH),
        "token_embd_norm.weight": norm(WIDTH),
    }
    for layer, kv_heads in enumerate(KEY_VALUE_HEADS):
        parts = {"attn_norm.weight": norm(WIDTH), "ffn_norm.weight": norm(WIDTH)}
        if kv_heads == 0:
            parts["shortconv.in_proj.weight"] = weights(3 * WIDTH, WIDTH)
            parts["shortconv.conv.weight"] = weights(WIDTH, CONV_LENGTH)
            parts["shortconv.out_proj.weight"] = weights(WIDTH, WIDTH)
        else:
            parts["attn_q.weight"] = weights(HEADS * HEAD_WIDTH, WIDTH)
            parts["attn_k.weight"] = weights(kv_heads * HEAD_WIDTH, WIDTH)
            parts["attn_v.weight"] = weights(kv_heads * HEAD_WIDTH, WIDTH)
            parts["attn_output.weight"] = weights(WIDTH, HEADS * HEAD_WIDTH)
            parts["attn_q_norm.weight"] = norm(HEAD_WIDTH)
            parts["attn_k_norm.weight"] = norm(HEAD_WIDTH)
        if layer < DENSE_LAYERS:
            parts["ffn_gate.weight"] = weights(DENSE_WIDTH, WIDTH)
            parts["ffn_up.weight"] = weights(DENSE_WIDTH, WIDTH)
            parts["ffn_down.weight"] = weights(WIDTH, DENSE_WIDTH)
        else:
            parts["ffn_gate_inp.weight"] = weights(EXPERTS, WIDTH)
            # Large enough to change which experts are chosen.
            parts["exp_probs_b.bias"] = weights(EXPERTS)
            parts["ffn_gate_exps.weight"] = weights(EXPERTS, EXPERT_WIDTH, WIDTH)
            parts["ffn_up_exps.weight"] = weights(EXPERTS, EXPERT_WIDTH, WIDTH)
            parts["ffn_down_exps.weight"] = weights(EXPERTS, WIDTH, EXPERT_WIDTH)
        tensors.update({f"blk.{layer}.{name}": value for name, value in parts.items()})
    return tensors


# --- the forward pass ---------------------------------------------------------------------------


def rms_norm(x, weight):
    return x / np.sqrt(np.mean(x * x) + EPSILON) * weight


def silu(x):
    return x / (1 + np.exp(-x))


def rotate(x, position):
    out, half = x.copy(), HEAD_WIDTH // 2
    for j in range(half):
        angle = position / ROTATION_BASE ** (2 * j / HEAD_WIDTH)
        a, b = x[j], x[j + half]
        out[j] = a * np.cos(angle) - b * np.sin(angle)
        out[j + half] = a * np.sin(angle) + b * np.cos(angle)
    return out


def attention(x, w, kv_heads):
    heads = []
    for position, row in enumerate(x):
        q = (w["attn_q.weight"] @ row).reshape(HEADS, HEAD_WIDTH)
        k = (w["attn_k.weight"] @ row).reshape(kv_heads, HEAD_WIDTH)
        v = (w["attn_v.weight"] @ row).reshape(kv_heads, HEAD_WIDTH)
        q = [rotate(rms_norm(head, w["attn_q_norm.weight"]), position) for head in q]
        k = [rotate(rms_norm(head, w["attn_k_norm.weight"]), position) for head in k]
        heads.append((q, k, v))
    out = []
    for position in range(len(x)):
        joined = []
        for head in range(HEADS):
            shared = head // (HEADS // kv_heads)
            q = heads[position][0][head]
            scores = np.array([q @ heads[p][1][shared] for p in range(position + 1)])
            scores = np.exp(scores / np.sqrt(HEAD_WIDTH))
            scores /= scores.sum()
            joined.append(sum(s * heads[p][2][shared] for p, s in enumerate(scores)))
        out.append(w["attn_output.weight"] @ np.concatenate(joined))
    return np.array(out)


def short_conv(x, w):
    values, out = [], []
    for position, row in enumerate(x):
        gate, scale, value = np.split(w["shortconv.in_proj.weight"] @ row, 3)
        values.append(gate * value)
        total = np.zeros(WIDTH)
        for back in range(CONV_LENGTH):  # 0 is the current token
            if position - back >= 0:
                kernel = w["shortconv.conv.weight"][:, CONV_LENGTH - 1 - back]
                total += kernel * values[position - back]
        out.append(w["shortconv.out_proj.weight"] @ (scale * total))
    return np.array(out)


def feed_forward(row, gate, up, down):
    return down @ (silu(gate @ row) * (up @ row))


def routed(x, w):
    out, chosen, shares = [], [], []
    for row in x:
        scores = 1 / (1 + np.exp(-(w["ffn_gate_inp.weight"] @ row)))
        ranked = scores + w["exp_probs_b.bias"]
        best = sorted(range(EXPERTS), key=lambda e: (-ranked[e], e))[:EXPERTS_USED]
        weights = scores[best] / scores[best].sum() * EXPERT_SCALE
        parts = [w[f"ffn_{part}_exps.weight"] for part in ("gate", "up", "down")]
        out.append(
            sum(
                s * feed_forward(row, *(p[e] for p in parts))
                for e, s in zip(best, weights, strict=True)
            )
        )
        chosen.append(best)
        shares.append(weights)
    return np.array(out), chosen, shares


def run(tensors: dict[str, np.ndarray]) -> dict:
    tensors = {name: value.astype(np.float64) for name, value in tensors.items()}
    x = tensors["token_embd.weight"][PROMPT]
    stages = {}

    def record(layer, stage, values):
        stages[f"{layer}.{stage}"] = np.asarray(values, dtype=float).ravel().tolist()

    for layer, kv_heads in enumerate(KEY_VALUE_HEADS):
        prefix = f"blk.{layer}."
        w = {n[len(prefix) :]: v for n, v in tensors.items() if n.startswith(prefix)}
        normed = np.array([rms_norm(row, w["attn_norm.weight"]) for row in x])
        mixed = attention(normed, w, kv_heads) if kv_heads else short_conv(normed, w)
        record(layer, "mixer", mixed)
        x = x + mixed
        normed = np.array([rms_norm(row, w["ffn_norm.weight"]) for row in x])
        if layer < DENSE_LAYERS:
            parts = (w["ffn_gate.weight"], w["ffn_up.weight"], w["ffn_down.weight"])
            out = np.array([feed_forward(row, *parts) for row in normed])
        else:
            out, chosen, shares = routed(normed, w)
            record(layer, "chosen_experts", chosen)
            record(layer, "expert_weights", shares)
        record(layer, "feed_forward", out)
        x = x + out
    logits = [
        (tensors["token_embd.weight"] @ rms_norm(row, tensors["token_embd_norm.weight"])).tolist()
        for row in x
    ]
    return {"prompt": PROMPT, "stages": stages, "logits": logits}


# --- the file -----------------------------------------------------------------------------------


def text(value: str) -> bytes:
    data = value.encode()
    return struct.pack("<Q", len(data)) + data


def setting(value) -> bytes:
    if isinstance(value, str):
        return struct.pack("<I", 8) + text(value)
    if isinstance(value, float):
        return struct.pack("<If", 6, value)
    if isinstance(value, list) and value and isinstance(value[0], str):
        return struct.pack("<IIQ", 9, 8, len(value)) + b"".join(map(text, value))
    if isinstance(value, list):
        return struct.pack(f"<IIQ{len(value)}I", 9, 4, len(value), *value)
    return struct.pack("<II", 4, value)


def pad(data: bytes) -> bytes:
    return data + bytes(-len(data) % 32)


def make_file(
    tensors: dict[str, np.ndarray],
    more_settings: dict | None = None,
    packed: dict[str, tuple[int, bytes]] | None = None,
) -> bytes:
    """`packed` replaces the values of a tensor with GGUF's encoding number and packed bytes."""
    settings = {
        "attention.head_count": HEADS,
        "attention.head_count_kv": KEY_VALUE_HEADS,
        "attention.layer_norm_rms_epsilon": EPSILON,
        "block_count": len(KEY_VALUE_HEADS),
        "context_length": 64,
        "embedding_length": WIDTH,
        "expert_count": EXPERTS,
        "expert_feed_forward_length": EXPERT_WIDTH,
        "expert_gating_func": 2,
        "expert_used_count": EXPERTS_USED,
        "expert_weights_scale": EXPERT_SCALE,
        "feed_forward_length": DENSE_WIDTH,
        "leading_dense_block_count": DENSE_LAYERS,
        "rope.freq_base": ROTATION_BASE,
        "shortconv.l_cache": CONV_LENGTH,
        "vocab_size": VOCABULARY,
    }
    settings = {f"lfm2moe.{name}": value for name, value in settings.items()}
    settings["general.architecture"] = "lfm2moe"
    settings.update(more_settings or {})

    return encode_file(tensors, settings, packed)


def encode_file(tensors, settings, packed=None) -> bytes:
    """Serialize a small in-memory tensor set with explicit GGUF metadata."""
    header = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(settings))
    for name, value in settings.items():
        header += text(name) + setting(value)
    data = b""
    for name, value in tensors.items():
        encoding, content = (packed or {}).get(name, (0, value.tobytes()))
        dims = value.shape[::-1]
        header += text(name) + struct.pack(f"<I{len(dims)}Q", len(dims), *dims)
        header += struct.pack("<IQ", encoding, len(data))
        data = pad(data + content)
    return pad(header) + data


def main() -> None:
    tensors = make_tensors()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "tiny.gguf").write_bytes(make_file(tensors))
    expected = json.dumps(run(tensors), indent=1)
    (OUT / "tiny.expected.json").write_text(expected + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
