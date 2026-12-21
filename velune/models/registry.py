"""Model capability registry with empirical probe evaluation."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from velune.core.types.model import CapabilityLevel, ModelCapabilityProfile, ModelDescriptor
from velune.models.identity import (
    ModelKey,
    Selection,
    identity_endpoint,
    matching,
    model_endpoint,
    model_key,
    model_ref,
)
from velune.models.local_models import (
    Availability,
    FailureKind,
    LocalModelRegistry,
    LocalModelStoreError,
    RecheckThrottle,
    check_registration,
    descriptor_from_record,
    path_accessible,
    record_from_descriptor,
)
from velune.models.profile_cache import ModelProfileCache
from velune.providers.discovery.scanner import ModelDiscoveryScanner, ScanReport

logger = logging.getLogger("velune.models.registry")

# A previous model is dropped by a refresh, kept unchanged, or kept but marked
# unavailable with a (kind, reason).
_DROP = None
_KEEP = ("keep", None)


def _coerce_capabilities(model: ModelDescriptor) -> None:
    """Some curated catalogs build ``capabilities`` as a plain dict.

    ``_apply_probe_results`` assigns attributes on it, which raised
    AttributeError mid-refresh — after the old code had already cleared the
    catalog, leaving the user with no models at all.
    """
    caps = model.capabilities
    if isinstance(caps, ModelCapabilityProfile):
        return
    if isinstance(caps, dict):
        known = {
            k: CapabilityLevel(int(v))
            for k, v in caps.items()
            if k in ModelCapabilityProfile.model_fields and isinstance(v, int | float)
        }
        model.capabilities = ModelCapabilityProfile(**known)
    else:
        model.capabilities = ModelCapabilityProfile()


def is_available(model: ModelDescriptor) -> bool:
    """False only for a model known to be unusable right now (see refresh)."""
    return (model.metadata or {}).get("availability") != Availability.UNAVAILABLE


def model_usable(model: ModelDescriptor, provider_registry: Any) -> bool:
    """Cheap, offline check: not known-unavailable, and a cloud key exists."""
    from velune.providers.connections import disconnected

    if disconnected(model.provider_id) or not is_available(model):
        return False
    if model.is_local:
        return True
    checker = getattr(provider_registry, "check_provider_available", None)
    return True if checker is None else bool(checker(model.provider_id))


def no_adapter_reason(model: ModelDescriptor) -> str | None:
    """Why nothing can run *model* at all, or None when its provider is one Velune can use."""
    from velune.providers import catalog

    if catalog.get(model.provider_id) is not None:
        return None
    return unavailable_reason(model) or (
        f"{model.model_id} cannot be used: Velune has no provider '{model.provider_id}'."
    )


def select_model(registry: Any, name: str) -> Selection:
    """Look *name* up without guessing: one model, or the several it could mean.

    When only one of several is usable right now, that one is meant.
    """
    found = matching(registry.list_all(), name)
    if len(found) > 1:
        usable = [m for m in found if is_available(m)]
        if len(usable) == 1:
            found = usable
    return Selection(found[0] if len(found) == 1 else None, found)


def unavailable_reason(model: ModelDescriptor) -> str | None:
    meta = model.metadata or {}
    if meta.get("availability") != Availability.UNAVAILABLE:
        return None
    return meta.get("unavailable_reason") or meta.get("servable_reason") or "Model is unavailable."


def _mark_unavailable(model: ModelDescriptor, kind: str, reason: str) -> ModelDescriptor:
    stale = model.model_copy(deep=True)
    stale.health = "offline"
    stale.metadata["availability"] = Availability.UNAVAILABLE
    stale.metadata["unavailable_reason"] = reason
    stale.metadata["unavailable_kind"] = kind
    stale.metadata["stale"] = True
    return stale


class ModelCapabilityRegistry:
    """Unified database cataloging discovered models and capabilities with empirical routing.

    Refreshes are non-destructive: the catalog is replaced only after a scan
    finishes, and a provider whose listing failed (offline, timeout, daemon
    stopped, drive unplugged) keeps its last known models instead of losing
    them. Registered local models (:mod:`velune.models.local_models`) are
    always listed, marked unavailable with a reason when they cannot be used.
    """

    def __init__(
        self,
        scanner: ModelDiscoveryScanner | None = None,
        *,
        local_models: LocalModelRegistry | None = None,
    ) -> None:
        self.scanner = scanner or ModelDiscoveryScanner()
        self._models: dict[str, ModelDescriptor] = {}
        self._local = local_models or LocalModelRegistry()
        self._throttle = RecheckThrottle()
        #: provider id -> why its last listing failed (for /model and diagnostics)
        self.last_scan_failures: dict[str, str] = {}
        # Pre-populate from disk cache so `models list` works without a scan
        try:
            from velune.models.registry_cache import ModelRegistryCache

            self._registry_cache = ModelRegistryCache()
            for model in self._registry_cache.load():
                self._index(self._models, model)
        except Exception:
            self._registry_cache = None
        try:
            models = {model_key(m): m for m in self.list_all()}
            self._overlay_registrations(models, ScanReport(), write=False)
            self._replace(models.values())
        except Exception as exc:
            logger.debug("Could not overlay local model registrations: %s", exc)

    # ------------------------------------------------------------------
    # Indexing
    # ------------------------------------------------------------------

    @staticmethod
    def _index(table: dict[str, ModelDescriptor], model: ModelDescriptor) -> None:
        key = model_key(model)
        table[model_ref(model)] = model
        # Shorter names point at the first model that has them, and follow it when it is replaced.
        for alias in (f"{model.provider_id}/{model.model_id}", model.model_id):
            current = table.get(alias)
            if current is None or model_key(current) == key:
                table[alias] = model

    def _replace(self, models) -> None:
        """Swap the whole catalog in one assignment (never leaves it half-built)."""
        table: dict[str, ModelDescriptor] = {}
        for model in models:
            self._index(table, model)
        self._models = table

    # ------------------------------------------------------------------
    # Refresh
    # ------------------------------------------------------------------

    async def _scan(self) -> ScanReport:
        detailed = getattr(self.scanner, "scan_all_detailed", None)
        if detailed is not None:
            return await detailed()
        # A scanner without per-provider status (test doubles, plugins): every
        # provider it returned is taken as refreshed.
        models = await self.scanner.scan_all()
        return ScanReport(models=list(models), refreshed={m.provider_id for m in models})

    async def refresh(self) -> None:
        """Scan all providers and refresh the local catalog cache with empirical profiles."""
        try:
            report = await self._scan()
        except Exception as e:
            # Keep the catalog exactly as it was: a failed scan is not an empty one.
            logger.error("Failed to discover models during catalog refresh: %s", e)
            return
        await self._apply_scan(report, probe=True)

    async def sync_ollama_store(self) -> bool:
        """Reconcile reachable local manifests without probing the GPU or loading weights."""
        import asyncio

        from velune.providers.connections import disconnected
        from velune.providers.discovery.ollama import OllamaDiscovery
        from velune.providers.ollama_locations import OllamaLocationRegistry

        if disconnected("ollama"):
            return False

        def read():
            roots = set()
            files = {}
            for store in OllamaLocationRegistry().active_stores():
                try:
                    rows = store.list_models()
                    valid = [m for m in rows if m.model_path and m.model_path.is_file()]
                except OSError:
                    continue
                roots.add(str(store.root))
                for row in valid:
                    files.setdefault(row.name, row)
            return roots, files

        roots, files = await asyncio.to_thread(read)
        previous = self.list_all()
        kept = []
        changed = False
        for model in previous:
            if model.provider_id == "ollama":
                stored = files.get(model.model_id)
                root = model.metadata.get("root")
                if stored and (not root or str(stored.root) == root):
                    files.pop(model.model_id)
                    if not root:
                        model.metadata["root"] = str(stored.root)
                        changed = True
                elif root in roots:
                    changed = True
                    continue
            kept.append(model)
        if files:
            discovery = OllamaDiscovery()
            for stored in files.values():
                fresh = discovery._descriptor_from_store(stored, False, {})
                fresh.metadata["availability"] = Availability.UNAVAILABLE
                fresh.metadata["unavailable_kind"] = FailureKind.NOT_SERVED
                fresh.metadata["unavailable_reason"] = (
                    "Found on disk. Select to check the Ollama server."
                )
                kept.append(fresh)
            changed = True
        if changed:
            self._replace(kept)
            if self._registry_cache is not None:
                try:
                    self._registry_cache.save(kept)
                except OSError as exc:
                    logger.debug("Could not persist local model changes: %s", exc)
        return changed

    async def refresh_provider(self, provider_id: str) -> None:
        """Re-list one provider's models; every other provider's entries are kept.

        Seconds instead of a full scan (16 discoverers, port probes, a GGUF
        walk), and no probe prompts: used when a local server is found running
        or a model store is registered, where the user is waiting to pick a model.
        """
        scan_one = getattr(self.scanner, "scan_provider_detailed", None)
        if scan_one is None:
            await self.refresh()
            return
        try:
            report = await scan_one(provider_id)
        except Exception as e:
            logger.error("Failed to discover %s models: %s", provider_id, e)
            return
        await self._apply_scan(report, probe=False)

    async def _apply_scan(self, report: ScanReport, *, probe: bool) -> None:
        self.last_scan_failures = dict(report.failed)
        merged = self._merge(self.list_all(), report)
        try:
            self._overlay_registrations(merged, report, write=True)
        except Exception as exc:
            logger.debug("Could not reconcile local model registrations: %s", exc)

        fresh = [m for m in report.models if model_key(m) in merged]
        for model in merged.values():
            _coerce_capabilities(model)
        if probe:
            try:
                await self._probe(fresh)
            except Exception as exc:  # probing is best-effort; never lose the catalog over it
                logger.debug("Model probing failed: %s", exc)

        self._replace(merged.values())
        logger.info("Indexed %d models", len(merged))
        # Persist to disk cache for next session
        try:
            if self._registry_cache is not None:
                self._registry_cache.save(self.list_all())
        except Exception as cache_exc:
            logger.debug("Registry cache save failed: %s", cache_exc)

    def _merge(
        self, previous: list[ModelDescriptor], report: ScanReport
    ) -> dict[ModelKey, ModelDescriptor]:
        """Combine a scan with the previous catalog without losing what we couldn't check."""
        prev_by_provider: dict[str, int] = {}
        for old in previous:
            prev_by_provider[old.provider_id] = prev_by_provider.get(old.provider_id, 0) + 1

        merged: dict[ModelKey, ModelDescriptor] = {}
        for model in report.models:
            meta = model.metadata
            if (
                meta.get("catalog_source") == "fallback"
                and model.provider_id in report.failed
                and prev_by_provider.get(model.provider_id)
            ):
                # The listing failed and we already know this provider's real
                # models: keep those (below) instead of the curated fallback.
                continue
            if meta.get("servable") is False:
                meta["availability"] = Availability.UNAVAILABLE
                meta.setdefault("unavailable_reason", meta.get("servable_reason"))
                meta.setdefault("unavailable_kind", FailureKind.NOT_SERVED)
            else:
                meta.setdefault("availability", Availability.AVAILABLE)
            merged[model_key(model)] = model

        for old in previous:
            key = model_key(old)
            if key in merged or old.metadata.get("registration_only"):
                continue
            verdict = self._keep_verdict(old, report)
            if verdict is _DROP:
                continue
            if verdict == _KEEP:
                merged[key] = old
                continue
            kind, reason = verdict
            if old.is_local:
                merged[key] = _mark_unavailable(old, kind, reason)
            else:
                # A failed cloud listing says nothing about whether the model
                # works — keep it usable, just note the list may be out of date.
                kept = old.model_copy(deep=True)
                kept.metadata["listing_stale"] = reason
                merged[key] = kept
        return merged

    @staticmethod
    def _keep_verdict(old: ModelDescriptor, report: ScanReport):
        pid = old.provider_id
        root = old.metadata.get("root")
        if old.is_local and root and not path_accessible(root):
            return (FailureKind.STORAGE_UNAVAILABLE, f"Model storage path is unavailable: {root}")
        if pid in report.failed:
            why = report.failed[pid]
            lowered = why.lower()
            if "timed out" in lowered:
                kind = FailureKind.TIMEOUT
            elif "not reachable" in lowered or "not running" in lowered or "responding" in lowered:
                kind = FailureKind.ENDPOINT_UNREACHABLE
            else:
                kind = FailureKind.UNKNOWN
            return (kind, why)
        endpoint = model_endpoint(old)
        if pid in report.refreshed and endpoint and endpoint not in report.endpoints:
            # Another server of the same kind answered; this one did not.
            return (FailureKind.ENDPOINT_UNREACHABLE, f"No server is responding at {endpoint}.")
        if pid in report.refreshed:
            return _DROP  # the provider listed its models and this one is gone
        if pid in report.skipped and not old.is_local:
            from velune.providers.keystore import KeyState, verification_state

            if verification_state(pid) is KeyState.INVALID:
                return (FailureKind.UNKNOWN, f"{pid} rejected its stored credential")
            return _DROP  # the key was removed
        return _KEEP  # not covered by this scan at all

    # ------------------------------------------------------------------
    # Local model registrations
    # ------------------------------------------------------------------

    def _overlay_registrations(
        self,
        models: dict[ModelKey, ModelDescriptor],
        report: ScanReport,
        *,
        write: bool,
    ) -> None:
        """Make every registered local model visible, with its current availability."""
        for record in self._local.load():
            key = record.key
            if key[0] == "openai-compat" and not key[2]:
                # Saved by a version that did not note the server: covered by any known one.
                key = next((k for k in models if k[:2] == key[:2]), key)
            model = models.get(key)
            if model is not None:
                model.metadata["registered"] = True
                if model.metadata.get("root") is None and record.source_path:
                    model.metadata["root"] = record.source_path
                if not write:
                    continue
                if is_available(model):
                    if record.status != Availability.AVAILABLE:
                        self._safe_update(record, available=True, model=model)
                else:
                    kind = model.metadata.get("unavailable_kind") or FailureKind.UNKNOWN
                    reason = unavailable_reason(model) or ""
                    if record.last_error != reason:
                        self._safe_update(record, available=False, kind=kind, reason=reason)
                continue

            if write:
                kind, reason = self._classify_missing(record, report)
                if kind is not None and record.last_error != reason:
                    self._safe_update(record, available=False, kind=kind, reason=reason)
                    record.status = Availability.UNAVAILABLE
                    record.last_error, record.last_error_kind = reason, str(kind)
            descriptor = descriptor_from_record(record)
            descriptor.metadata["registration_only"] = True
            models[key] = descriptor

    @staticmethod
    def _classify_missing(record, report: ScanReport):
        if record.source_path and not path_accessible(record.source_path):
            return FailureKind.STORAGE_UNAVAILABLE, (
                f"Model storage path is unavailable: {record.source_path}"
            )
        if record.provider_id in report.failed:
            why = report.failed[record.provider_id]
            kind = (
                FailureKind.TIMEOUT
                if "timed out" in why.lower()
                else FailureKind.ENDPOINT_UNREACHABLE
            )
            return kind, why
        endpoint = record.key[2]
        if endpoint and record.provider_id in report.refreshed and endpoint not in report.endpoints:
            return FailureKind.ENDPOINT_UNREACHABLE, f"No server is responding at {endpoint}."
        if record.provider_id in report.refreshed:
            return FailureKind.MODEL_MISSING, (
                f"{record.provider_id} is running but does not list {record.model_id}."
            )
        return None, None

    def _safe_update(self, record, *, available: bool, model=None, kind=None, reason=None) -> None:
        try:
            if available:
                fresh = record_from_descriptor(model, origin=record.origin)
                self._local.update_status(
                    *record.key,
                    available=True,
                    metadata=fresh.metadata,
                    new_endpoint=fresh.endpoint,
                    source_path=fresh.source_path,
                    source_kind=fresh.source_kind,
                )
            else:
                self._local.update_status(*record.key, available=False, kind=kind, reason=reason)
        except (LocalModelStoreError, OSError) as exc:
            logger.debug("Could not update local model registration: %s", exc)

    def remember_local(self, model: ModelDescriptor, *, origin: str = "active") -> bool:
        """Persist a registration for local *model* (e.g. when it is activated).

        Returns False if it could not be written; the model still works for
        this session.
        """
        if not model.is_local:
            return False
        try:
            existing = self._local.get(*model_key(model))
            record = record_from_descriptor(model, origin=origin)
            if existing is not None:
                # Keep the saved configuration (path, endpoint) when the current
                # descriptor is a stale or registration-only one lacking them.
                record.source_path = record.source_path or existing.source_path
                record.source_kind = record.source_kind or existing.source_kind
                record.endpoint = record.endpoint or existing.endpoint
                record.metadata = {**existing.metadata, **record.metadata}
            self._local.upsert(record)
            model.metadata["registered"] = True
            return True
        except (LocalModelStoreError, OSError) as exc:
            logger.warning("Could not save local model registration: %s", exc)
            return False

    def registration(self, provider_id: str, model_id: str, endpoint: str | None = None):
        return self._local.get(provider_id, model_id, endpoint)

    @property
    def local_models(self) -> LocalModelRegistry:
        return self._local

    async def recheck(self, model: ModelDescriptor, *, force: bool = False) -> ModelDescriptor:
        """Re-test a local model's availability now (bounded: see RecheckThrottle).

        Returns the descriptor now in the catalog. Restores a model to usable
        when its drive/server is back; never deletes anything.
        """
        if not model.is_local:
            return model
        key = model_key(model)
        if not self._throttle.allow(key, force=force):
            return self.get(model.model_id, model.provider_id, key[2]) or model

        record = self._local.get(*key) or record_from_descriptor(model)
        result = await check_registration(record)
        updated = model.model_copy(deep=True)
        if result.available:
            updated.health = "unknown"
            updated.metadata["availability"] = Availability.AVAILABLE
            for stale_key in (
                "unavailable_reason",
                "unavailable_kind",
                "stale",
                "registration_only",
            ):
                updated.metadata.pop(stale_key, None)
            if result.endpoint:
                updated.location = result.endpoint
        else:
            updated = _mark_unavailable(updated, str(result.kind), result.reason)

        if self._local.get(*key) is not None:
            try:
                self._local.update_status(
                    *key,
                    available=result.available,
                    kind=result.kind,
                    reason=result.reason,
                    new_endpoint=result.endpoint,
                )
            except (LocalModelStoreError, OSError) as exc:
                logger.debug("Could not record recheck result: %s", exc)

        models = {model_key(m): m for m in self.list_all()}
        models[key] = updated
        self._replace(models.values())
        return updated

    # ------------------------------------------------------------------
    # Probing (unchanged behavior, isolated per model)
    # ------------------------------------------------------------------

    async def _probe(self, discovered: list[ModelDescriptor]) -> None:
        """Apply cached capability scores from ``velune models benchmark``.

        No live probe runs here: benchmarking is explicit (it spends tokens).
        """
        profile_cache = ModelProfileCache(Path(".velune") / "model_profiles.json")
        for model in discovered:
            if not is_available(model):
                continue
            try:
                cached = profile_cache.get(model.model_id, model.provider_id)
                if cached:
                    self._apply_probe_results(model, cached["probes"])
            except Exception as exc:
                logger.debug("Cached probe results unusable for %s: %s", model.model_id, exc)

    # ------------------------------------------------------------------
    # Catalog API
    # ------------------------------------------------------------------

    def register(self, descriptor: ModelDescriptor) -> None:
        """Explicitly register a custom model descriptor.

        In-memory only. Callers registering a batch that should outlive the
        process (``/connect``'s post-verification discovery, for example) must
        follow up with :meth:`persist` — see the note there.
        """
        self._index(self._models, descriptor)

    def persist(self) -> bool:
        """Write the current catalog to the on-disk cache. True if it was saved.

        Previously only :meth:`refresh` ever saved, so models discovered
        through :meth:`register` — which is the path ``/connect`` takes right
        after verifying a new API key — lived in memory and died with the
        process. The next launch loaded a cache that had never heard of the
        provider, showed no models for it, and read to the user as the
        connection having been lost.
        """
        if self._registry_cache is None:
            return False
        try:
            self._registry_cache.save(self.list_all())
            return True
        except Exception as exc:
            logger.debug("Registry cache save failed: %s", exc)
            return False

    def remove(
        self, model_id: str, provider_id: str | None = None, endpoint: str | None = None
    ) -> bool:
        """Remove a model from the catalog and any local registration for it.

        Without *provider_id* or *endpoint*, every model with that id is removed.

        Returns True if anything was removed. This is the explicit,
        user-requested path; nothing else deletes a registration.
        """
        removed = False
        models = self.list_all()
        targets = [
            m
            for m in models
            if m.model_id == model_id
            and (provider_id is None or m.provider_id == provider_id)
            and (not endpoint or model_endpoint(m) == endpoint)
        ]
        for model in targets:
            try:
                removed |= self._local.remove(*model_key(model))
            except (LocalModelStoreError, OSError) as exc:
                logger.warning("Could not remove local model registration: %s", exc)
        if targets:
            gone = {model_key(m) for m in targets}
            # Rebuilt, so the short names move on to a remaining model of the same id.
            self._replace([m for m in models if model_key(m) not in gone])
            removed = True
        return removed

    def get(
        self, model_id: str, provider_id: str | None = None, endpoint: str | None = None
    ) -> ModelDescriptor | None:
        """Look up a model descriptor by ID and optional provider and server.

        Without a provider (or, for OpenAI-compatible servers, without *endpoint*) this is the
        first of possibly several models. For a name the user typed, use :func:`select_model`.
        """
        if provider_id:
            from velune.providers.catalog import canonical_provider_id

            provider_id = canonical_provider_id(provider_id)
            key = f"{provider_id}/{model_id}"
            if server := identity_endpoint(provider_id, endpoint):
                key = f"{key}@{server}"
            return self._models.get(key)

        # Try direct match
        if model_id in self._models:
            return self._models[model_id]

        # Try searching values
        for model in self._models.values():
            if model.model_id == model_id:
                return model
        return None

    def list_all(self) -> list[ModelDescriptor]:
        """List all currently indexed model descriptors."""
        # Return unique descriptors
        seen = set()
        unique = []
        for model in self._models.values():
            ref = model_key(model)
            if ref not in seen:
                seen.add(ref)
                unique.append(model)
        return unique

    def _apply_probe_results(self, model: ModelDescriptor, probes: dict) -> None:
        """Map float probe scores (0.0-1.0) to CapabilityLevel and update model descriptor.

        Score mapping (empirical calibration):
        - score > 0.85 → EXPERT (100)
        - score > 0.70 → ADVANCED (75)
        - score > 0.50 → INTERMEDIATE (50)
        - else → BASIC (25)
        """
        if not model.capabilities:
            model.capabilities = ModelCapabilityProfile()
        _coerce_capabilities(model)

        def score_to_level(score: float) -> CapabilityLevel:
            if score > 0.85:
                return CapabilityLevel.EXPERT
            elif score > 0.70:
                return CapabilityLevel.ADVANCED
            elif score > 0.50:
                return CapabilityLevel.INTERMEDIATE
            elif score > 0.0:
                return CapabilityLevel.BASIC
            return CapabilityLevel.NONE

        coding_data = probes.get("coding", {})
        coding_score = (
            coding_data.score if hasattr(coding_data, "score") else coding_data.get("score", 0.0)
        )

        reasoning_data = probes.get("reasoning", {})
        reasoning_score = (
            reasoning_data.score
            if hasattr(reasoning_data, "score")
            else reasoning_data.get("score", 0.0)
        )

        instruction_data = probes.get("instruction", {})
        instruction_score = (
            instruction_data.score
            if hasattr(instruction_data, "score")
            else instruction_data.get("score", 0.0)
        )

        model.capabilities.coding = score_to_level(coding_score)
        model.capabilities.reasoning = score_to_level(reasoning_score)
        model.capabilities.instruction_following = score_to_level(instruction_score)

        # Infer other capabilities from primary scores
        if model.capabilities.reasoning >= CapabilityLevel.INTERMEDIATE:
            model.capabilities.planning = CapabilityLevel.INTERMEDIATE
        if model.capabilities.instruction_following >= CapabilityLevel.INTERMEDIATE:
            model.capabilities.tool_use = CapabilityLevel.INTERMEDIATE

        logger.debug(
            "Applied probe results to %s: coding=%s (%.2f), reasoning=%s (%.2f), instruction=%s (%.2f)",
            model.model_id,
            model.capabilities.coding.name,
            coding_score,
            model.capabilities.reasoning.name,
            reasoning_score,
            model.capabilities.instruction_following.name,
            instruction_score,
        )
