"""Local models are identified from what they say about themselves, and never
offered as usable when nothing can run them.

Users reported two things: a model downloaded to disk could not be used, and a
model that *was* found was described wrongly. Behind them:

* Every ``.gguf`` found on disk was listed under the ``gguf`` provider, which
  has no adapter, so choosing one could never work — and a later recheck called
  it available because the file existed.
* Metadata came from the optional ``gguf`` package through an attribute it does
  not have (``GGUFReader.metadata``), so the error was swallowed and every file
  was described from its name: a 4096 context window, "phi" for "dolphin",
  "Q4" for IQ4_XS, and vision projectors and split parts listed as models.
* LM Studio's configured ``base_url`` reached chat but not discovery,
  ``/connect`` validation or the doctor, and a LAN address was rejected.

The GGUF files here are tiny but valid: a real header with no tensors.
"""

from __future__ import annotations

import asyncio
import struct
from pathlib import Path

import httpx
import pytest

from tests.http_fakes import install_mock_transport
from velune.kernel.config import ProviderEntry, ProvidersConfig
from velune.models import local_models
from velune.models.family import ModelFamily, detect_family
from velune.models.local_models import (
    FailureKind,
    LocalModelRecord,
    check_registration,
)
from velune.models.registry import is_available, unavailable_reason
from velune.providers import endpoints
from velune.providers.adapters.llamacpp import LlamaCppProvider
from velune.providers.discovery.gguf import GGUFDiscovery
from velune.providers.discovery.lmstudio import LMStudioDiscovery
from velune.providers.discovery.ollama import OllamaDiscovery, _parse_parameter_size
from velune.providers.local_import import PathKind, inspect_path, read_gguf_metadata
from velune.providers.local_resolver import LocalModelResolver
from velune.providers.registry import ProviderRegistry
from velune.providers.validation import validate_provider


def write_gguf(path: Path, kv: dict[str, str | int]) -> Path:
    """A valid GGUF v3 header holding *kv* (strings and uint32 values), no tensors."""

    def string(s: str) -> bytes:
        raw = s.encode()
        return struct.pack("<Q", len(raw)) + raw

    body = b""
    for key, value in kv.items():
        body += string(key)
        if isinstance(value, str):
            body += struct.pack("<I", 8) + string(value)
        else:
            body += struct.pack("<I", 4) + struct.pack("<I", value)
    header = b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", 0) + struct.pack("<Q", len(kv))
    path.write_bytes(header + body)
    return path


QWEN = {
    "general.architecture": "qwen2",
    "general.name": "Qwen2.5 Coder 7B Instruct",
    "qwen2.context_length": 32768,
    "general.file_type": 15,
}
DOLPHIN = {
    "general.architecture": "llama",
    "general.name": "dolphin mixtral",
    "llama.context_length": 32768,
    "general.file_type": 15,
}
LLAMA_SPLIT = {
    "general.architecture": "llama",
    "llama.context_length": 131072,
    "general.file_type": 30,
}
PROJECTOR = {"general.architecture": "clip", "general.file_type": 1}

SPLIT_1 = "Meta-Llama-3.1-70B-Instruct-IQ4_XS-00001-of-00002.gguf"
SPLIT_2 = "Meta-Llama-3.1-70B-Instruct-IQ4_XS-00002-of-00002.gguf"


@pytest.fixture
def model_dir(tmp_path):
    root = tmp_path / "models"
    root.mkdir()
    write_gguf(root / "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf", QWEN)
    write_gguf(root / "dolphin-2.7-mixtral-8x7b.Q4_K_M.gguf", DOLPHIN)
    write_gguf(root / SPLIT_1, LLAMA_SPLIT)
    write_gguf(root / SPLIT_2, {"general.architecture": "llama"})
    write_gguf(root / "mmproj-model-f16.gguf", PROJECTOR)
    return root


@pytest.fixture
def no_llama_cpp(monkeypatch):
    monkeypatch.setattr(local_models, "llama_cpp_installed", lambda: False)


def discover(monkeypatch, root: Path) -> dict[str, object]:
    monkeypatch.setattr(LocalModelResolver, "_scan_paths", staticmethod(lambda: [root]))
    return {m.display_name: m for m in asyncio.run(GGUFDiscovery().discover())}


# ── Identification from the header ──────────────────────────────────────────


def test_discovery_reads_context_window_family_and_quantization_from_the_header(
    monkeypatch, model_dir, no_llama_cpp
):
    found = discover(monkeypatch, model_dir)

    qwen = found["Qwen2.5-Coder-7B-Instruct-Q4_K_M"]
    assert qwen.context_length == 32768  # was always 4096
    assert qwen.metadata["family"] == "qwen"
    assert qwen.metadata["architecture"] == "qwen2"
    assert qwen.quantization == "Q4_K_M"

    dolphin = found["dolphin-2.7-mixtral-8x7b.Q4_K_M"]
    assert dolphin.metadata["family"] == "mixtral"  # was "phi", from "dol-phi-n"

    llama = found[Path(SPLIT_1).stem]
    assert llama.context_length == 131072
    assert llama.quantization == "IQ4_XS"  # was "Q4"


def test_projectors_and_later_split_parts_are_not_listed_as_models(
    monkeypatch, model_dir, no_llama_cpp
):
    names = set(discover(monkeypatch, model_dir))
    assert "mmproj-model-f16" not in names
    assert Path(SPLIT_2).stem not in names
    assert Path(SPLIT_1).stem in names


def test_file_name_is_only_the_fallback_when_the_header_is_unreadable(tmp_path):
    bad = tmp_path / "dolphin-2.9-llama3-8b-IQ4_XS.gguf"
    bad.write_bytes(b"not gguf")
    meta = LocalModelResolver().get_model_metadata(bad)
    assert meta["family"] == "llama"
    assert meta["quantization"] == "IQ4_XS"
    assert meta["param_count_b"] == 8.0
    assert meta["context_length"] is None


@pytest.mark.parametrize(
    ("stem", "family", "quant"),
    [
        ("dolphin-2.7-mixtral-8x7b.Q4_K_M", "mixtral", "Q4_K_M"),
        ("codellama-13b-instruct.Q5_K_S", "codellama", "Q5_K_S"),
        ("DeepSeek-R1-Distill-Qwen-7B-BF16", "deepseek", "BF16"),
        ("Phi-3.5-mini-instruct-IQ3_M", "phi", "IQ3_M"),
        ("sophia-7b-f16", None, "FP16"),
    ],
)
def test_file_name_fallback_matches_whole_words_and_specific_patterns_first(stem, family, quant):
    resolver = LocalModelResolver()
    assert resolver._extract_family(stem) == family
    assert resolver._extract_quantization(stem) == quant


def test_split_parts_and_iq_quantization_are_read_from_the_header(tmp_path):
    path = write_gguf(tmp_path / "m.gguf", {**LLAMA_SPLIT, "split.count": 3, "split.no": 1})
    meta = read_gguf_metadata(path)
    assert meta["quantization"] == "IQ4_XS"  # was "type 30"
    assert (meta["split_index"], meta["split_count"]) == (2, 3)


# ── Nothing unusable is offered as usable ───────────────────────────────────


def test_a_gguf_file_nothing_serves_is_listed_as_needing_import(
    monkeypatch, model_dir, no_llama_cpp
):
    qwen = discover(monkeypatch, model_dir)["Qwen2.5-Coder-7B-Instruct-Q4_K_M"]
    assert qwen.is_local
    assert qwen.provider_id == "gguf"
    assert not is_available(qwen)
    assert qwen.metadata["unavailable_kind"] == FailureKind.NEEDS_IMPORT
    assert "no running server" in unavailable_reason(qwen)
    assert "/connect ollama" in local_models.NEXT_ACTIONS[FailureKind.NEEDS_IMPORT]


def test_a_split_model_explains_how_to_merge_it(monkeypatch, model_dir, no_llama_cpp):
    first = discover(monkeypatch, model_dir)[Path(SPLIT_1).stem]
    reason = unavailable_reason(first)
    assert "part 1 of 2" in reason
    assert "llama-gguf-split --merge" in reason


def test_with_llama_cpp_installed_files_are_served_in_process(monkeypatch, model_dir):
    monkeypatch.setattr(local_models, "llama_cpp_installed", lambda: True)
    qwen = discover(monkeypatch, model_dir)["Qwen2.5-Coder-7B-Instruct-Q4_K_M"]
    assert qwen.provider_id == "llamacpp"
    assert is_available(qwen)


async def test_recheck_no_longer_calls_an_unserved_gguf_available(model_dir, no_llama_cpp):
    path = str(model_dir / "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf")
    for provider_id in ("gguf", "llamacpp"):
        result = await check_registration(
            LocalModelRecord(provider_id=provider_id, model_id="q", source_path=path)
        )
        assert not result.available
        assert result.kind is FailureKind.NEEDS_IMPORT


async def test_recheck_still_reports_a_missing_drive_first(tmp_path, no_llama_cpp):
    gone = str(tmp_path / "unplugged" / "m.gguf")
    result = await check_registration(
        LocalModelRecord(provider_id="gguf", model_id="m", source_path=gone)
    )
    assert result.kind is FailureKind.STORAGE_UNAVAILABLE


# ── /model register <path> ──────────────────────────────────────────────────


def test_registering_a_folder_offers_only_real_models(model_dir):
    inspection = inspect_path(model_dir)
    assert inspection.kind is PathKind.GGUF_DIR
    names = {p.name for p in inspection.candidates}
    assert "mmproj-model-f16.gguf" not in names
    assert SPLIT_2 not in names
    assert SPLIT_1 in names


def test_registering_one_part_of_a_split_model_refuses_with_merge_steps(model_dir):
    inspection = inspect_path(model_dir / SPLIT_1)
    assert inspection.kind is PathKind.UNSUPPORTED
    assert not inspection.importable  # previously uploaded part 1 alone
    assert "llama-gguf-split --merge" in inspection.summary


def test_registering_a_projector_says_it_is_not_a_model(model_dir):
    inspection = inspect_path(model_dir / "mmproj-model-f16.gguf")
    assert inspection.kind is PathKind.UNSUPPORTED
    assert "projector" in inspection.summary


def test_registering_a_single_file_model_still_works(model_dir):
    inspection = inspect_path(model_dir / "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf")
    assert inspection.kind is PathKind.GGUF_FILE
    assert inspection.importable


# ── Model family (edit format, token counting) ─────────────────────────────


@pytest.mark.parametrize(
    ("model_id", "family"),
    [
        ("dolphin-mixtral:8x7b", ModelFamily.MISTRAL),  # was PHI
        ("sophia-7b", ModelFamily.UNKNOWN),  # was PHI
        ("graphite-llm", ModelFamily.UNKNOWN),  # was PHI
        ("mixtral:8x7b", ModelFamily.MISTRAL),  # was UNKNOWN
        ("devstral:24b", ModelFamily.MISTRAL),
        ("DeepSeek-R1-Distill-Qwen-7B", ModelFamily.DEEPSEEK),  # was QWEN
        ("deepseek-r1:8b", ModelFamily.DEEPSEEK),
        ("phi3:mini", ModelFamily.PHI),
        ("phi-4", ModelFamily.PHI),
        ("qwen2.5-coder:7b", ModelFamily.QWEN),
        ("llama3.1:8b", ModelFamily.LLAMA3),
        ("gemma2:9b", ModelFamily.GEMMA),
        ("gpt-4o", ModelFamily.GPT),
        ("chatgpt-4o-latest", ModelFamily.GPT),
        ("claude-sonnet-4-5", ModelFamily.CLAUDE),
        ("gemini-2.5-pro", ModelFamily.GEMINI),
        ("", ModelFamily.UNKNOWN),
    ],
)
def test_detect_family(model_id, family):
    assert detect_family(model_id) is family


# ── llama.cpp (llama-cpp-python installed by the user) ──────────────────────


def test_llamacpp_loads_the_models_window_not_the_reply_length(tmp_path):
    big = write_gguf(tmp_path / "big.gguf", LLAMA_SPLIT)  # trained on 131072
    small = write_gguf(tmp_path / "small.gguf", {"llama.context_length": 2048})
    junk = tmp_path / "junk.gguf"
    junk.write_bytes(b"junk")
    assert LlamaCppProvider._context_window(big) == 8192  # capped, not 131072
    assert LlamaCppProvider._context_window(small) == 4096  # no architecture key
    assert LlamaCppProvider._context_window(junk) == 4096


def test_llamacpp_never_prompts_on_stdin_for_a_missing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(LocalModelResolver, "_scan_paths", staticmethod(lambda: [tmp_path]))
    monkeypatch.setattr("velune.providers.local_paths.get_model_path", lambda _m: None)
    monkeypatch.setattr(
        "builtins.input", lambda *_a: pytest.fail("input() would hang the fullscreen REPL")
    )
    with pytest.raises(FileNotFoundError, match="/connect ollama"):
        LlamaCppProvider()._resolve_model_path("missing-model")


# ── Ollama: use what /api/tags reports ──────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "billions"),
    [("8.0B", 8.0), ("70.6B", 70.6), ("567.6M", 0.5676), ("1T", 1000.0), ("", None), (None, None)],
)
def test_parse_parameter_size(raw, billions):
    assert _parse_parameter_size(raw) == (pytest.approx(billions) if billions else None)


def test_ollama_models_use_the_reported_quantization_size_and_family():
    model = OllamaDiscovery()._parse_model(
        {
            "name": "llama3.1:8b",
            "details": {
                "family": "llama",
                "parameter_size": "8.0B",
                "quantization_level": "Q4_K_M",
            },
        },
        {},
    )
    assert model.quantization == "Q4_K_M"  # was None: not in the name
    assert model.parameter_count_b == 8.0  # was None: wrong key
    assert model.vram_required_gb == 4.0  # was None
    assert model.metadata["family"] == "llama"


# ── LM Studio on a non-default port or another machine ─────────────────────


@pytest.fixture
def lmstudio_reset():
    endpoints.configure_base_url("lmstudio", None)
    yield
    endpoints.configure_base_url("lmstudio", None)


def test_default_lmstudio_url_is_unchanged(lmstudio_reset):
    assert LMStudioDiscovery().base_url == "http://localhost:1234/v1"


async def test_configured_lmstudio_url_is_used_by_discovery_and_validation(
    monkeypatch, lmstudio_reset
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "qwen2.5-7b-instruct"}]})

    seen = install_mock_transport(monkeypatch, handler)
    # LM Studio on another machine on the LAN: plain http, no key ever sent.
    ProviderRegistry(
        ProvidersConfig(lmstudio=ProviderEntry(base_url="http://192.168.1.50:5555/v1"))
    )

    models = await LMStudioDiscovery().discover()
    result = await validate_provider("lmstudio", "")

    assert [m.model_id for m in models] == ["qwen2.5-7b-instruct"]
    assert result.models == ["qwen2.5-7b-instruct"]
    urls = {str(r.url) for r in seen}
    assert urls == {"http://192.168.1.50:5555/v1/models"}


# ── Pointing at the folder chosen for Ollama, not its store ────────────────


@pytest.mark.parametrize("chosen", ["parent", "manifests", "blobs"])
def test_the_store_is_found_one_level_from_the_folder_the_user_picks(tmp_path, chosen):
    from tests.test_local_model_recovery import make_store

    # A user who set OLLAMA_MODELS to D:\Ollama\models picks "D:\Ollama".
    store = make_store(tmp_path / "Ollama" / "models", ["qwen2.5-coder:7b", "phi3:mini"])
    picked = {
        "parent": store.parent,
        "manifests": store / "manifests",
        "blobs": store / "blobs",
    }[chosen]

    inspection = inspect_path(picked)

    assert inspection.kind is PathKind.OLLAMA_STORE  # was "No supported model found"
    assert inspection.path == store  # registration uses the real store root
    assert set(inspection.store_models) == {"qwen2.5-coder:7b", "phi3:mini"}
    assert str(store) in inspection.summary


def test_a_folder_without_a_store_nearby_is_still_unsupported(tmp_path):
    (tmp_path / "models").mkdir()
    assert inspect_path(tmp_path).kind is PathKind.UNSUPPORTED
