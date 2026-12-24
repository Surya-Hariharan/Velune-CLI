"""Check this engine against llama-server on small models, where the exact answer is known.

    python tools/check_tiny_with_llama.py --engine <velune-engine> --server <llama-server>

It needs numpy, and ggml-base.dll next to llama-server. The exact answer comes from tiny_model.py.

1. Formulas. llama-server runs a model with 32-bit weights and must give the exact answer. So a
   misunderstanding of the model cannot hide in both tiny_model.py and the engine.
2. Packed weights. ggml packs a wider model. The engine must give the exact answer for the unpacked
   weights. The difference of llama-server is shown too, but not judged: it rounds the inputs of
   packed weights to 8 bits.
"""

import argparse
import ctypes
import os
import sys
import tempfile
from pathlib import Path

import compare_with_llama as llama
import numpy as np
import tiny_model

PROMPT_LENGTHS = [1, 2, 3, 9, 20, 40]
ALLOWED_DIFFERENCE = 1e-5
Q4_K, Q6_K = 12, 14  # GGUF's numbers for these encodings

# The server refuses a model without a vocabulary.
VOCABULARY = {
    "tokenizer.ggml.model": "gpt2",
    "tokenizer.ggml.pre": "lfm2",
    "tokenizer.ggml.tokens": [chr(ord("A") + i) for i in range(tiny_model.VOCABULARY)],
    "tokenizer.ggml.merges": ["A B"],
    "tokenizer.ggml.bos_token_id": 1,
    "tokenizer.ggml.eos_token_id": 2,
}


def exact_answer(tensors: dict, prompt: list[int]) -> np.ndarray:
    tiny_model.PROMPT = prompt
    scores = np.array(tiny_model.run(tensors)["logits"][-1])
    likely = np.exp(scores - scores.max())
    return likely / likely.sum()


def largest_difference(found: dict[int, float], exact: np.ndarray) -> float:
    return max(abs(probability - exact[token]) for token, probability in found.items())


def ask_server(args, model: Path, prompts: list[list[int]]) -> list[dict[int, float]]:
    args.model, args.server_log, args.gpu_layers = str(model), str(model) + ".log", 0
    # History in 32 bits, as in the engine.
    args.server_option = ["-ctk", "f32", "-ctv", "f32", "-fa", "off"]
    with llama.running_server(args) as port:
        answers = [llama.complete(port, p, 1, tiny_model.VOCABULARY) for p in prompts]
    return [answer["candidates"][0] for answer in answers]


def ask_engine(args, model: Path, prompt: list[int]) -> dict[int, float]:
    args.model, args.engine_option, args.count = str(model), [], 1
    candidates = llama.ask_engine(args, prompt)["candidates"][0]
    return {item["token"]: float(np.exp(item["log_probability"])) for item in candidates}


def pack(ggml, tensors: dict) -> tuple[dict, dict]:
    """Packs the large matrices, as in the published files. Returns them packed and unpacked."""
    packed, unpacked = {}, dict(tensors)
    ggml.ggml_quantize_chunk.restype = ctypes.c_size_t
    for name, values in tensors.items():
        if values.ndim < 2 or "shortconv.conv" in name or "ffn_gate_inp" in name:
            continue
        precise = "ffn_down" in name or "token_embd" in name
        encoding = Q6_K if precise else Q4_K
        unpack = ggml.dequantize_row_q6_K if precise else ggml.dequantize_row_q4_K
        values = np.ascontiguousarray(values, dtype=np.float32)
        rows, columns = values.size // values.shape[-1], values.shape[-1]
        data = ctypes.create_string_buffer(values.nbytes)
        size = ggml.ggml_quantize_chunk(
            encoding,
            values.ctypes.data_as(ctypes.c_void_p),
            data,
            ctypes.c_int64(0),
            ctypes.c_int64(rows),
            ctypes.c_int64(columns),
            None,
        )
        result = np.empty_like(values)
        unpack(data, result.ctypes.data_as(ctypes.c_void_p), ctypes.c_int64(values.size))
        packed[name], unpacked[name] = (encoding, data.raw[:size]), result
    return packed, unpacked


def check_formulas(args, folder: Path, prompts: list[list[int]]) -> bool:
    tensors = tiny_model.make_tensors()
    model = folder / "formulas.gguf"
    model.write_bytes(tiny_model.make_file(tensors, VOCABULARY))
    print("1. formulas, 32-bit weights")
    worst = 0.0
    for prompt, found in zip(prompts, ask_server(args, model, prompts), strict=True):
        difference = largest_difference(found, exact_answer(tensors, prompt))
        worst = max(worst, difference)
        print(f"  {len(prompt):3} tokens: llama-server differs by {difference:.1e}")
    return worst <= ALLOWED_DIFFERENCE


def check_packed(args, folder: Path, prompts: list[list[int]]) -> bool:
    # A packed row holds a multiple of 256 values.
    tiny_model.WIDTH = tiny_model.DENSE_WIDTH = tiny_model.EXPERT_WIDTH = 256
    tiny_model.HEAD_WIDTH = tiny_model.WIDTH // tiny_model.HEADS
    tensors = tiny_model.make_tensors()
    for name, values in tensors.items():
        if values.ndim >= 2 and "shortconv.conv" not in name:
            values *= 0.25  # Sums are 16 times longer than in the tiny model.

    library = Path(args.server).parent / "ggml-base.dll"
    os.add_dll_directory(str(library.parent))
    packed, unpacked = pack(ctypes.CDLL(str(library)), tensors)
    model = folder / "packed.gguf"
    model.write_bytes(tiny_model.make_file(tensors, VOCABULARY, packed))
    print("2. packed weights")
    worst = 0.0
    for prompt, server in zip(prompts, ask_server(args, model, prompts), strict=True):
        exact = exact_answer(unpacked, prompt)
        engine = largest_difference(ask_engine(args, model, prompt), exact)
        worst = max(worst, engine)
        print(
            f"  {len(prompt):3} tokens: engine differs by {engine:.1e},"
            f" llama-server by {largest_difference(server, exact):.1e}"
        )
    return worst <= ALLOWED_DIFFERENCE


def check_qwen(args, folder: Path, prompts: list[list[int]]) -> bool:
    """Exercise nonzero Q/K norms, unequal query/model widths, GQA and routed FFN."""
    rng = np.random.default_rng(317)

    def weight(*shape):
        return (rng.normal(size=shape) * 0.14).astype(np.float32)

    def norm(n):
        return rng.uniform(0.5, 1.5, n).astype(np.float32)

    model = folder / "qwen3moe.gguf"
    tensors = {
        "token_embd.weight": weight(32, 16),
        "output_norm.weight": norm(16),
        "output.weight": weight(32, 16),
    }
    for index in range(2):
        layer = {
            "attn_norm": norm(16),
            "attn_q": weight(32, 16),
            "attn_k": weight(16, 16),
            "attn_v": weight(16, 16),
            "attn_q_norm": norm(8),
            "attn_k_norm": norm(8),
            "attn_output": weight(16, 32),
            "ffn_norm": norm(16),
            "ffn_gate_inp": weight(4, 16),
            "ffn_gate_exps": weight(4, 12, 16),
            "ffn_up_exps": weight(4, 12, 16),
            "ffn_down_exps": weight(4, 16, 12),
        }
        tensors.update({f"blk.{index}.{key}.weight": v for key, v in layer.items()})
    settings = {
        "block_count": 2,
        "embedding_length": 16,
        "context_length": 64,
        "attention.head_count": 4,
        "attention.head_count_kv": 2,
        "attention.key_length": 8,
        "attention.value_length": 8,
        "attention.layer_norm_rms_epsilon": 1e-5,
        "rope.freq_base": 1000000.0,
        "feed_forward_length": 12,
        "expert_feed_forward_length": 12,
        "expert_count": 4,
        "expert_used_count": 2,
    }
    metadata = {
        **VOCABULARY,
        "general.architecture": "qwen3moe",
        **{f"qwen3moe.{k}": v for k, v in settings.items()},
    }
    model.write_bytes(tiny_model.encode_file(tensors, metadata))
    worst = 0.0
    for prompt, found in zip(prompts, ask_server(args, model, prompts), strict=True):
        engine = ask_engine(args, model, prompt)
        if len(found) != 32 or len(engine) != 10:
            raise ValueError("Missing candidate probabilities")
        worst = max(worst, max(abs(found[k] - v) for k, v in engine.items()))
    print(f"Qwen3 MoE maximum top-ten probability difference {worst:.2e}")
    return worst <= ALLOWED_DIFFERENCE


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument(
        "--qwen3-moe", action="store_true", help="Check the routed Qwen3 profile only"
    )
    args = parser.parse_args()

    # llama.cpp does not read this setting for LFM2. The published models use 1.
    tiny_model.EXPERT_SCALE = 1.0
    rng = np.random.default_rng(5)
    prompts = [rng.integers(0, tiny_model.VOCABULARY, n).tolist() for n in PROMPT_LENGTHS]
    with tempfile.TemporaryDirectory() as folder:
        if args.qwen3_moe:
            if not check_qwen(args, Path(folder), prompts):
                sys.exit("Qwen3 MoE probabilities differ")
            return
        formulas = check_formulas(args, Path(folder), prompts)
        packed = check_packed(args, Path(folder), prompts)
    if not (formulas and packed):
        sys.exit("The results differ.")
    print("Everything agrees.")


if __name__ == "__main__":
    main()
