"""LocalModelResolver — filesystem discovery and path resolution for local GGUF models."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterator
from pathlib import Path

logger = logging.getLogger("velune.providers.local_resolver")

_MAX_DEPTH = 5
_MAX_FILES_PER_ROOT = 100_000

_PARAM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*b\b", re.IGNORECASE)

# Most specific first: "iq4_xs" must not be read as "q4", nor "bf16" as "f16".
_QUANT_PATTERNS: list[tuple[str, str]] = [
    *(
        (q.lower(), q)
        for q in (
            "IQ1_S",
            "IQ1_M",
            "IQ2_XXS",
            "IQ2_XS",
            "IQ2_S",
            "IQ2_M",
            "IQ3_XXS",
            "IQ3_XS",
            "IQ3_S",
            "IQ3_M",
            "IQ4_NL",
            "IQ4_XS",
            "Q2_K_S",
            "Q2_K",
            "Q3_K_S",
            "Q3_K_M",
            "Q3_K_L",
            "Q4_K_M",
            "Q4_K_S",
            "Q4_0",
            "Q4_1",
            "Q5_K_M",
            "Q5_K_S",
            "Q5_0",
            "Q5_1",
            "Q6_K",
            "Q8_0",
            "MXFP4",
        )
    ),
    ("bf16", "BF16"),
    ("fp16", "FP16"),
    ("f16", "FP16"),
    ("f32", "FP32"),
    ("q4", "Q4"),
    ("q5", "Q5"),
    ("q8", "Q8"),
]

# Matched at the start of a word ("dolphin" is not "phi"), most specific first
# ("codellama" before "llama", "mixtral" before "mistral").
_FAMILIES = [
    "codellama",
    "deepseek",
    "mixtral",
    "mistral",
    "codegemma",
    "gemma",
    "qwen",
    "llama",
    "phi",
    "falcon",
    "mpt",
    "bloom",
    "gpt",
    "starcoder",
    "yi",
    "baichuan",
    "internlm",
    "vicuna",
    "alpaca",
    "wizard",
    "orca",
    "hermes",
    "solar",
    "openchat",
    "nous",
    "neural",
]


class LocalModelResolver:
    """Discovers and resolves local GGUF model files across well-known directories."""

    @staticmethod
    def _scan_paths() -> list[Path]:
        """Well-known GGUF locations, resolved fresh from the current environment.

        Every user's machine lays these out differently — a different username,
        a Windows profile that lives on D:\\ instead of C:\\, a home directory on
        a second drive — so nothing here is hardcoded. Each path is derived from
        an environment variable or ``Path.home()`` at call time, which resolves
        correctly regardless of which drive/mount the profile actually lives on.
        """
        home = Path.home()
        paths: list[Path] = [
            home / "models",
            home / "Downloads",
            home / ".cache" / "huggingface" / "hub",
            home / ".ollama" / "models",
            home / "LM Studio" / "models",
            home / ".lmstudio" / "models",
        ]
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            paths.append(Path(local_appdata) / "LM Studio" / "models")
        else:
            paths.append(Path("/usr/share/ollama/models"))
            paths.append(home / "Library" / "Application Support" / "LM Studio" / "models")
        return paths

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    def scan_gguf_files(self) -> list[Path]:
        """Recursively scan well-known GGUF locations for *.gguf files.

        Skips non-existent directories, caps per-root traversal at
        _MAX_FILES_PER_ROOT items, and limits descent to _MAX_DEPTH levels.
        Returns a deduplicated, sorted list.
        """
        seen: set[Path] = set()
        for root in self._scan_paths():
            if not root.exists() or not root.is_dir():
                continue
            counter = [0]
            for path in self._walk_gguf(root, 0, counter):
                resolved = path.resolve()
                if resolved not in seen:
                    seen.add(resolved)
        return sorted(seen)

    def resolve_model_path(self, model_id: str) -> Path | None:
        """Resolve *model_id* to an existing *.gguf Path, or return None.

        Resolution order:
        1. Treat as absolute path — check existence.
        2. Treat as relative path against each SCAN_PATH.
        3. Filename-stem fuzzy match across all GGUF files found.
        """
        p = Path(model_id)

        # 1. Absolute path
        if p.is_absolute():
            return p if (p.exists() and p.suffix.lower() == ".gguf") else None

        # 2. Relative to scan paths
        for root in self._scan_paths():
            if not root.exists():
                continue
            candidate = root / model_id
            if candidate.exists() and candidate.suffix.lower() == ".gguf":
                return candidate

        # 3. Stem / filename scan
        target_stem = p.stem.lower()
        target_name = p.name.lower()
        for found in self.scan_gguf_files():
            if found.name.lower() == target_name or found.stem.lower() == target_stem:
                return found

        return None

    def get_model_metadata(self, gguf_path: Path) -> dict:
        """Identify a GGUF file from its header, falling back to its file name.

        Returns a dict with keys: param_count_b, quantization, family,
        context_length (None when neither source records it), architecture,
        name, split (``(part, total)`` or None) and projector.
        """
        from velune.providers.local_import import (
            gguf_split_part,
            is_gguf_projector,
            read_gguf_metadata,
        )

        try:
            header = read_gguf_metadata(gguf_path)
        except Exception as exc:  # unreadable or not GGUF: use the name alone
            logger.debug("No GGUF header for %s: %s", gguf_path, exc)
            header = {}
        stem = gguf_path.stem
        named = header.get("name") or ""
        raw_params = header.get("parameter_count")
        return {
            "param_count_b": (
                raw_params / 1e9
                if isinstance(raw_params, int) and raw_params > 0
                else self._extract_param_count(str(header.get("size_label") or ""))
                or self._extract_param_count(stem)
            ),
            "quantization": header.get("quantization") or self._extract_quantization(stem),
            "family": self._extract_family(named) or self._extract_family(stem),
            "context_length": header.get("context_length"),
            "architecture": header.get("architecture"),
            "name": named or None,
            "split": gguf_split_part(gguf_path, header),
            "projector": is_gguf_projector(gguf_path, header),
        }

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _walk_gguf(self, directory: Path, depth: int, counter: list[int]) -> Iterator[Path]:
        if depth > _MAX_DEPTH or counter[0] >= _MAX_FILES_PER_ROOT:
            return
        try:
            for item in directory.iterdir():
                counter[0] += 1
                if counter[0] >= _MAX_FILES_PER_ROOT:
                    return
                if item.is_file() and item.suffix.lower() == ".gguf":
                    yield item
                elif item.is_dir():
                    yield from self._walk_gguf(item, depth + 1, counter)
        except PermissionError:
            pass

    def _extract_param_count(self, name: str) -> float | None:
        m = _PARAM_RE.search(name)
        if m:
            return float(m.group(1))
        return None

    def _extract_quantization(self, name: str) -> str | None:
        lower = name.lower()
        for pattern, label in _QUANT_PATTERNS:
            if pattern in lower:
                return label
        return None

    def _extract_family(self, name: str) -> str | None:
        lower = name.lower()
        for family in _FAMILIES:
            if re.search(rf"(?<![a-z]){family}", lower):
                return family
        return None
