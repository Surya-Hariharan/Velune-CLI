"""Models for the Velune engine: which fit this computer, and downloading one."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from velune.core.errors.provider import InferenceError, ProviderConnectionError
from velune.core.tls import ssl_context
from velune.providers import engine_manager

if TYPE_CHECKING:
    from velune.core.types.model import ModelDescriptor

#: Sizing up the catalog runs short GPU tests the first time.
_ASSESS_TIMEOUT_S = 180.0
_POLL_S = 1.0
_FAILURES = {
    "InsufficientDiskSpace": "there is not enough disk space",
    "NetworkUnavailable": "the network is not available",
    "ProxyAuthenticationRequired": "the proxy asks for a sign-in",
    "SourceUnavailable": "Hugging Face is not responding",
    "LocalStorageFailure": "the files could not be saved",
    "CorruptDownload": "the files arrived damaged",
}


@dataclass(frozen=True, slots=True)
class EngineModel:
    """One version of a model, judged against this computer."""

    model_id: str
    name: str
    download_bytes: int
    context_length: int
    tokens_per_second: float | None
    #: Larger than GPU memory: parts of it stay in RAM and on disk.
    streamed: bool
    installed: bool
    source: dict[str, str] = field(repr=False)


class EngineModels:
    """Client for the engine's model catalog and downloads."""

    def __init__(self, connection: engine_manager.EngineConnection) -> None:
        self._client = httpx.AsyncClient(
            verify=ssl_context(),
            base_url=f"{connection.origin}/api/v1",
            headers=connection.headers,
            timeout=60.0,
            trust_env=False,
        )

    async def __aenter__(self) -> EngineModels:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, body: Any = None) -> Any:
        try:
            response = await self._client.request(method, path, json=body)
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderConnectionError(f"Velune engine connection error: {exc}") from exc
        if response.is_error:
            error = data.get("error") if isinstance(data, dict) else None
            message = error.get("message") if isinstance(error, dict) else None
            raise InferenceError(message or f"The Velune engine returned {response.status_code}.")
        return data

    async def fitting(self) -> list[EngineModel]:
        """The catalog's mixture-of-experts models this computer can run, in the engine's order.

        Ordinary models run in Ollama.
        """
        verdicts = await self._verdicts()
        installed = {
            model["modelId"]
            for model in (await self._call("GET", "/local-models"))["models"]
            if model["state"]["_tag"] == "Ready"
        }
        found = []
        for item in (await self._call("GET", "/explore"))["models"]:
            fit = verdicts.get(item["id"])
            if fit is None or not _is_moe(item):
                continue
            residency = fit["residency"]
            samples = residency["performance"].get("samples") or [{}]
            quant = item["quant"]
            found.append(
                EngineModel(
                    model_id=item["id"],
                    name=f"{item['displayName']} {item['variantLabel']}",
                    download_bytes=quant["downloadBytes"],
                    context_length=fit["served"]["contextLength"],
                    tokens_per_second=samples[0].get("estimatedTokensPerSecond"),
                    streamed=residency["_tag"] == "Streamed",
                    installed=item["id"] in installed,
                    source={key: quant[key] for key in ("repository", "path", "revision")},
                )
            )
        return found

    async def moe_ids(self) -> set[str]:
        """IDs of every mixture-of-experts model the engine knows: its catalog and local files."""
        from velune.providers.engine_select import is_moe_file

        found = {m["id"] for m in (await self._call("GET", "/explore"))["models"] if _is_moe(m)}
        for model in (await self._call("GET", "/local-models"))["models"]:
            files = [file["path"] for file in model.get("files", [])]
            if files and await asyncio.to_thread(is_moe_file, files[0]):
                found.add(model["modelId"])
        return found

    async def model_for_file(self, path: Path) -> tuple[ModelDescriptor | None, str]:
        """The engine's model for a file on this computer, or None and the reason."""
        from velune.providers.adapters.velune_engine import descriptor

        config = await self._call("GET", "/local-models/configuration")
        wanted = engine_manager.with_ollama_roots(config)
        if wanted["roots"] != config["roots"]:  # a folder was added since the engine started
            await self._call("PUT", "/local-models/configuration", wanted)
        listed = await self._call("POST", "/local-models/refresh")
        model = next(
            (m for m in listed["models"] if any(_same(f["path"], path) for f in m["files"])), None
        )
        if model is None:
            for item in listed.get("unsupported", []):
                if _same(item["path"], path):
                    return None, f"the engine cannot read this model: {item['detail']}"
            if any(_same(f["path"], path) for m in listed.get("hidden", []) for f in m["files"]):
                return None, "this model is hidden in the engine configuration"
            return None, "the engine cannot read this model's file"
        entries = await self._assessments(model["modelId"])
        profiles = [p for e in entries for p in e["state"].get("profiles", [])]
        fit = next((p for p in reversed(profiles) if p["_tag"] == "Fits"), None)
        if fit is None:
            if not entries or any(e["state"]["_tag"] == "Assessing" for e in entries):
                return None, f"engine assessment timed out after {_ASSESS_TIMEOUT_S:g} seconds"
            for profile in profiles:
                if profile["_tag"] == "DoesNotFit":
                    resource = profile.get("limitingResource", "memory")
                    deficit = profile.get("deficitBytes")
                    short = f" (short by {deficit:,} bytes)" if deficit else ""
                    return None, f"the model does not fit the available {resource}{short}"
                if profile["_tag"] == "Unsupported":
                    detail = profile.get("detail")
                    reason = "the engine does not support this model"
                    return None, f"{reason}: {detail}" if detail else reason
            return None, "the engine returned no serving profile for this model"
        return descriptor(
            {
                "id": model["modelId"],
                "name": model["displayName"],
                "context_length": fit["served"]["contextLength"],
            }
        ), ""

    async def _assessments(self, only: str | None = None) -> list[dict[str, Any]]:
        """Preserve native rejection details and pending states at the deadline."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _ASSESS_TIMEOUT_S
        while True:
            models = (await self._call("GET", "/model-assessments"))["models"]
            entries = [
                entry
                for entry in models.get("entries", [])
                if only is None or entry["subject"]["modelId"] == only
            ]
            waiting = not entries or any(e["state"]["_tag"] == "Assessing" for e in entries)
            if not waiting or loop.time() >= deadline:
                return entries
            await asyncio.sleep(_POLL_S)

    async def _verdicts(self) -> dict[str, dict[str, Any]]:
        fits = {}
        for entry in await self._assessments():
            for profile in entry["state"].get("profiles", []):
                if profile["_tag"] == "Fits":
                    fits[entry["subject"]["modelId"]] = profile
        return fits

    async def download(
        self, model: EngineModel, progress: Callable[[int, int], None] | None = None
    ) -> None:
        """Download *model*. If this is cancelled, so is the download; a later one resumes it."""
        await self._add(model)
        started = (await self._call("POST", "/downloads", {"modelId": model.model_id})).get(
            "download"
        )
        if started is None:
            return  # already here
        try:
            while True:
                downloads = (await self._call("GET", "/downloads"))["downloads"]
                state = next((d["state"] for d in downloads if d["id"] == started["id"]), None)
                if state is None or state["_tag"] == "Completed":
                    return
                if state["_tag"] == "Failed":
                    reason = _FAILURES.get(state["failure"]["_tag"], "try again")
                    raise InferenceError(f"The download did not finish: {reason}.")
                if state["_tag"] == "Cancelled":
                    raise InferenceError("The download was cancelled.")
                if progress and state.get("totalBytes"):
                    progress(state["completedBytes"], state["totalBytes"])
                await asyncio.sleep(_POLL_S)
        except asyncio.CancelledError:
            await asyncio.shield(self._call("POST", f"/downloads/{started['id']}/cancel"))
            raise

    async def _add(self, model: EngineModel) -> None:
        """Tell the engine about *model*, and remember it for the next start."""
        config = await self._call("GET", "/local-models/configuration")
        if model.source in config["added"]:
            return
        config["added"].append(model.source)
        await self._call("PUT", "/local-models/configuration", config)
        engine_manager.write_json(engine_manager.models_config_path(), config)


def _is_moe(item: dict[str, Any]) -> bool:
    return item["parameterization"]["architecture"] == "mixtureOfExperts"


def _same(left: str, right: Path) -> bool:
    try:
        return Path(left).samefile(right)
    except OSError:
        return False
