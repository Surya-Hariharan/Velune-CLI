"""Check the formulas of tiny_model.py against llama-server, on a tiny model with 32-bit weights.

    python tools/check_formulas_with_llama.py --server <llama-server>        (needs numpy)

The engine's tests compare it with tiny_model.py. This compares tiny_model.py with a program
somebody else wrote, so a misunderstanding of the model cannot hide in both. Nothing is packed and
the server is told to keep its history in 32 bits, so all probabilities must agree almost exactly.
"""

import argparse
import sys
import tempfile
from pathlib import Path

import compare_with_llama as llama
import numpy as np
import tiny_model

PROMPT_LENGTHS = [1, 2, 3, 9, 20, 40]
ALLOWED_DIFFERENCE = 1e-5

# The server refuses a model without a vocabulary.
VOCABULARY = {
    "tokenizer.ggml.model": "gpt2",
    "tokenizer.ggml.pre": "lfm2",
    "tokenizer.ggml.tokens": [chr(ord("A") + i) for i in range(tiny_model.VOCABULARY)],
    "tokenizer.ggml.merges": ["A B"],
    "tokenizer.ggml.bos_token_id": 1,
    "tokenizer.ggml.eos_token_id": 2,
}


def reference(tensors: dict, prompt: list[int]) -> np.ndarray:
    tiny_model.PROMPT = prompt
    scores = np.array(tiny_model.run(tensors)["logits"][-1])
    likely = np.exp(scores - scores.max())
    return likely / likely.sum()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", required=True)
    args = parser.parse_args()

    # llama.cpp does not read this setting for LFM2. The published models use 1.
    tiny_model.EXPERT_SCALE = 1.0
    tensors = tiny_model.make_tensors()
    rng = np.random.default_rng(5)
    prompts = [rng.integers(0, tiny_model.VOCABULARY, n).tolist() for n in PROMPT_LENGTHS]

    with tempfile.TemporaryDirectory() as folder:
        model = Path(folder) / "tiny.gguf"
        model.write_bytes(tiny_model.make_file(tensors, VOCABULARY))
        args.model, args.server_log = str(model), str(Path(folder) / "server.log")
        args.gpu_layers = 0
        args.server_option = ["-ctk", "f32", "-ctv", "f32", "-fa", "off"]
        with llama.running_server(args) as port:
            answers = [llama.complete(port, p, 1, tiny_model.VOCABULARY) for p in prompts]

    worst = 0.0
    for prompt, answer in zip(prompts, answers, strict=True):
        expected = reference(tensors, prompt)
        found = answer["candidates"][0]
        difference = max(abs(found.get(t, 0.0) - p) for t, p in enumerate(expected))
        worst = max(worst, difference)
        print(f"{len(prompt):3} tokens: largest probability difference {difference:.1e}")
    if worst > ALLOWED_DIFFERENCE:
        sys.exit("The formulas differ.")
    print("The formulas agree.")


if __name__ == "__main__":
    main()
