"""Make the expected values for crates/kernels/tests/decode_vectors.rs.

The values come from ggml, the library Ollama ships, so they do not depend on this engine's code.
Run it only to add an encoding:

    python tools/decoder_vectors.py "<Ollama folder>/lib/ollama/ggml-base.dll"

Each file holds the packed bytes, followed by the values ggml decodes from them as f32.
"""

import ctypes
import os
import random
import struct
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "crates/kernels/tests/data"
VALUES = 512  # two blocks of 256


def half(value: float) -> bytes:
    return struct.pack("<e", value)


def q4_k_block(rng: random.Random, scale: float) -> bytes:
    return half(scale) + half(scale / 3) + rng.randbytes(12) + rng.randbytes(128)


def q6_k_block(rng: random.Random, scale: float) -> bytes:
    return rng.randbytes(128) + rng.randbytes(64) + rng.randbytes(16) + half(scale)


def f16_values() -> bytes:
    """Both signs, every exponent (zero, subnormal and infinity too) and four mantissas."""
    patterns = [
        sign << 15 | exponent << 10 | mantissa
        for sign in (0, 1)
        for exponent in range(32)
        for mantissa in (0, 1, 512, 1023)
        if exponent < 31 or mantissa == 0  # leave out "not a number": it has many bit patterns
    ]
    return struct.pack(f"<{len(patterns)}H", *patterns)


def main() -> None:
    library = Path(sys.argv[1])
    os.add_dll_directory(str(library.parent))
    ggml = ctypes.CDLL(str(library))
    rng = random.Random(1)
    cases = {
        "f16": (ggml.ggml_fp16_to_fp32_row, f16_values(), None),
        "q4_k": (ggml.dequantize_row_q4_K, q4_k_block(rng, 0.013) + q4_k_block(rng, -2.5), VALUES),
        "q6_k": (ggml.dequantize_row_q6_K, q6_k_block(rng, 0.0007) + q6_k_block(rng, -1.5), VALUES),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (decode, packed, count) in cases.items():
        count = count or len(packed) // 2
        values = (ctypes.c_float * count)()
        decode(packed, values, ctypes.c_int64(count))
        (OUT / f"{name}.bin").write_bytes(packed + bytes(values))
        print(f"{name}: {len(packed)} packed bytes, {count} values")


if __name__ == "__main__":
    main()
