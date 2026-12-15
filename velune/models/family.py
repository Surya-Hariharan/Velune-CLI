"""Model family detection and classification.

Identifies model families by ID pattern to enable prompt format adaptation.
Different families respond better to different prompt structures:
- Qwen: ChatML format with <|im_start|>/<|im_end|>
- DeepSeek: Specialized thinking prompt structure
- Llama3: [INST] and <<SYS>> markers
- Phi: Shorter, more direct prompts
- Mistral: [INST] markers with different system placement
- Gemma: Direct format similar to Llama
- Cloud APIs: Standard message list format
"""

from __future__ import annotations

import logging
import re

from velune._compat import StrEnum

logger = logging.getLogger("velune.models.family")


class ModelFamily(StrEnum):
    """Enumeration of model families with distinct prompt formats."""

    QWEN = "qwen"
    DEEPSEEK = "deepseek"
    LLAMA3 = "llama3"
    PHI = "phi"
    MISTRAL = "mistral"
    GEMMA = "gemma"
    CLAUDE = "claude"
    GPT = "gpt"
    GEMINI = "gemini"
    UNKNOWN = "unknown"


# Short or common fragments must start a word: "phi" is not in "dolphin",
# "sophia" or "graphite". Distinctive names may appear anywhere ("chatgpt",
# "codegemma", "tinyllama").
_FAMILY_PATTERNS: tuple[tuple[ModelFamily, re.Pattern[str]], ...] = (
    (ModelFamily.DEEPSEEK, re.compile(r"deepseek")),
    (ModelFamily.QWEN, re.compile(r"qwen|qwq")),
    (
        ModelFamily.MISTRAL,
        re.compile(r"mistral|mixtral|(?<![a-z])(?:codestral|devstral|magistral|pixtral)"),
    ),
    (ModelFamily.LLAMA3, re.compile(r"llama")),
    (ModelFamily.PHI, re.compile(r"(?<![a-z])phi")),
    (ModelFamily.GEMMA, re.compile(r"gemma")),
    (ModelFamily.CLAUDE, re.compile(r"claude")),
    (ModelFamily.GPT, re.compile(r"gpt")),
    (ModelFamily.GEMINI, re.compile(r"gemini")),
)


def detect_family(model_id: str) -> ModelFamily:
    """Detect model family from model ID string (case-insensitive).

    Parameters
    ----------
    model_id:
        The model identifier, e.g., "qwen:7b", "Claude-3", "deepseek-r1"

    Returns
    -------
    ModelFamily:
        The detected family, or UNKNOWN if no match.
    """
    if not model_id:
        return ModelFamily.UNKNOWN

    model_id_lower = model_id.lower()

    # Most specific first. DeepSeek's distills ("DeepSeek-R1-Distill-Qwen-7B",
    # "deepseek-r1:8b") are DeepSeek models whatever base they were distilled
    # into, so they are checked before Qwen and Llama.
    for family, pattern in _FAMILY_PATTERNS:
        if pattern.search(model_id_lower):
            return family

    logger.debug("Unknown model family for model_id: %s", model_id)
    return ModelFamily.UNKNOWN
