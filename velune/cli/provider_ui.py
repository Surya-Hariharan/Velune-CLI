"""The Velune REPL's provider connection flow — the ``/connect`` command.

This module used to back ``/providers`` as well, hosting a management menu
(manage / test / discover / remove / status) on top of the same connect flow.
``/providers`` was removed as a REPL command because it duplicated
``/connect``'s purpose, and those management screens went with it. The
capabilities themselves were *not* dropped: ``velune provider list|test|
remove|models|status`` in ``cli/commands/providers.py`` drives the identical
subsystem calls (``verifier.reverify``, ``keystore.delete_key``,
``ModelDiscoveryScanner``) from the non-REPL CLI.

What remains here is exactly one path: pick a provider, enter a key, verify it,
persist it, and discover its models.

Every screen here is built from the shared widget kit in
``velune.cli.interactive`` (``single_select`` / ``text_input`` / ``confirm`` /
``run_with_status``), so provider setup looks and behaves exactly like the
onboarding wizard. It previously hand-rolled its own ``prompt_toolkit``
``Application`` menu and a bare ``PromptSession(is_password=True)``, which is
why key entry had no chrome, no spinner, and no verified state.

Provider metadata comes from ``velune.providers.catalog`` — the single source of
truth — not from a private table.

Credential state comes from ``keystore.verification_state()``, so a rejected or
never-checked key is shown as such. The old ``has_key()`` check reported a
revoked key as "configured".
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from velune.cli import design
from velune.cli.interactive import (
    BACK,
    CANCEL,
    Option,
    host,
    run_with_status,
    single_select,
    text_input,
)
from velune.providers import catalog
from velune.providers.credential_manager import (
    CredentialAddResult,
    add_credential,
    persist_credential,
)
from velune.providers.discovery.scanner import ModelDiscoveryScanner, ScanReport
from velune.providers.keystore import (
    CredentialStoreError,
    KeyState,
    is_ollama_live,
    override_note,
    verification_state,
)
from velune.providers.validation import ValidationStatus

if TYPE_CHECKING:
    from rich.console import Console

_log = logging.getLogger("velune.cli.provider_ui")

# How a credential state is shown on a provider row: (badge text, color token).
# MISSING has no badge — an empty row reads as "nothing here yet", which is
# exactly right, and a "not configured" badge on two-thirds of the list is noise.
_STATE_BADGE: dict[KeyState, tuple[str, str]] = {
    KeyState.VERIFIED: (f"{design.ICON_SUCCESS} verified", design.OK),
    KeyState.UNVERIFIED: ("unverified", design.WARN),
    KeyState.STALE: ("stale", design.MUTED),
    KeyState.INVALID: (f"{design.ICON_ERROR} invalid", design.DANGER),
    KeyState.ENV: ("env", design.INFO),
    KeyState.MISSING: ("", design.MUTED),
}

_FAILURE_HINTS: dict[ValidationStatus, str] = {
    ValidationStatus.INVALID_KEY: (
        "The provider rejected this key. Check it was copied in full, with no trailing spaces."
    ),
    ValidationStatus.EXPIRED_KEY: "This key has expired. Generate a new one in the console.",
    ValidationStatus.REVOKED_KEY: "This key was revoked. You need to create a replacement.",
    ValidationStatus.RATE_LIMITED: "Rate limit reached. The key was kept and is re-checked later.",
    ValidationStatus.PERMISSION_DENIED: (
        "Access denied or insufficient permissions: the key authenticated but may not list "
        "models (a restricted or project key). It was kept; models you can use still work."
    ),
    ValidationStatus.NETWORK_ERROR: (
        "Could not reach the provider. The key was kept and will be verified when you're online."
    ),
    ValidationStatus.TIMEOUT: (
        "The connection timed out. The key was kept and will be verified later."
    ),
    ValidationStatus.PROVIDER_UNAVAILABLE: (
        "The provider is temporarily unavailable. The key was kept and will be verified later."
    ),
    ValidationStatus.UNCONFIRMED: (
        "The provider is reachable but the key could not be confirmed yet. It was kept."
    ),
    ValidationStatus.UNKNOWN_ERROR: (
        "Unexpected response from the provider — if you use a gateway, check its base URL."
    ),
    ValidationStatus.MALFORMED_KEY: (
        "The key format looks wrong — check you copied all of it. (Gateway/proxy keys can "
        "differ; choose Save anyway if that's what this is.)"
    ),
}


#: A local provider's badge until it answers: that takes up to half a second when it is not
#: running, so the picker opens without waiting for it.
_CHECKING = "checking…"


def _is_local(pid: str) -> bool:
    meta = catalog.get(pid)
    return meta is not None and not meta.requires_key


def _local_status(pid: str) -> str:
    """Liveness of a local, keyless provider: 'running' or 'offline'."""
    if pid == "ollama":
        return "running" if is_ollama_live(timeout=0.5) else "offline"
    if pid == "lmstudio":
        try:
            import httpx

            from velune.core.tls import ssl_context
            from velune.providers.endpoints import provider_base_url

            resp = httpx.get(
                f"{provider_base_url('lmstudio')}/models", timeout=0.5, verify=ssl_context()
            )
            return "running" if resp.status_code == 200 else "offline"
        except Exception:
            return "offline"
    return "unknown"


async def _fill_status(row: Option) -> None:
    """Ask a local provider whether it is running and show the answer on its open row."""
    status = await asyncio.to_thread(_local_status, row.id)
    row.badge = status
    row.badge_style = design.OK if status == "running" else design.MUTED
    if (panel := host.active()) is not None:
        panel.refresh()


def _row(pid: str) -> Option:
    """One provider row, badged with its credential state (cloud) or ``_CHECKING`` (local)."""
    from velune.providers.connections import disconnected

    meta = catalog.get(pid)
    label = meta.display_name if meta else pid
    desc = meta.description if meta else ""

    if disconnected(pid):
        return Option(
            id=pid,
            label=label,
            meta=desc,
            group="Local" if _is_local(pid) else "Cloud",
            badge="disconnected",
            badge_style=design.MUTED,
        )

    if _is_local(pid):
        return Option(
            id=pid,
            label=label,
            meta=desc,
            group="Local",
            badge=_CHECKING,
            badge_style=design.MUTED,
        )

    badge, style = _STATE_BADGE[verification_state(pid)]
    return Option(
        id=pid,
        label=label,
        meta=desc,
        group="Cloud",
        badge=badge or None,
        badge_style=style,
    )


def _validate_key_shape(raw: str) -> str | None:
    """Cheap client-side check, run as the user types.

    Deliberately catches only what a *paste* gets wrong — an empty field, or
    embedded whitespace/newlines from selecting too much. Whether the key is
    actually valid is never decided here; only the provider can answer that.
    """
    key = raw.strip()
    if not key:
        return "Enter a key, or press Esc to go back."
    if any(ch.isspace() for ch in key):
        return "That key contains spaces or line breaks — check what you pasted."
    return None


class ProviderPalette:
    """The ``/connect`` provider connection flow, hosted inside the running REPL."""

    def __init__(self, console: Console, container, repl=None) -> None:
        self.console = console
        self.container = container
        # The running REPL, needed only by the local-model flow (it registers
        # models and switches the active one). Cloud key entry works without it.
        self.repl = repl

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    async def run(self, provider_id: str = "", arg: str = "") -> None:
        """Connect a provider.

        With *provider_id* the picker is skipped: a cloud provider starts key
        entry, a local one (Ollama, LM Studio…) starts finding its models, and
        *arg* is an optional path for Ollama. Without an id the user picks from
        the catalog first. There are no other modes — this is the whole surface.
        """
        pid = provider_id.strip().lower()
        await (self._connect(pid, arg) if pid else self._flow_add())

    # ------------------------------------------------------------------
    # Add / connect
    # ------------------------------------------------------------------

    async def _flow_add(self) -> None:
        rows = [_row(p.id) for p in catalog.list_local_providers_alphabetical()]
        rows += [_row(p.id) for p in catalog.list_cloud_providers_alphabetical()]
        checks = [asyncio.create_task(_fill_status(r)) for r in rows if r.badge == _CHECKING]
        try:
            pid = await single_select(
                "Add Provider",
                rows,
                subtitle="Local models need no key — pick one to find its models",
                filterable=True,
                palette=True,
                frame_title="Connect provider",
            )
        finally:
            for check in checks:
                check.cancel()
        if pid in (BACK, CANCEL):
            return
        await self._connect(str(pid))

    async def _connect_local(self, pid: str, arg: str = "") -> None:
        """Keyless providers: find their models (and, for Ollama, a drive's store)."""
        if self.repl is None:
            self.console.print(
                f"[{design.WARN}]Connecting local models works inside the Velune REPL — "
                f"start velune and run /connect {pid}.[/{design.WARN}]"
            )
            return
        from velune.cli.handlers.local_connect import connect_local

        await connect_local(self.repl, pid, arg)

    async def _connect(self, pid: str, arg: str = "") -> None:
        """Key entry → live verification → persist. The core flow."""
        from velune.providers.connections import disconnected, set_connected
        from velune.providers.keystore import has_key

        meta = catalog.get(pid)
        if meta and meta.requires_key and disconnected(pid) and has_key(meta.id):
            set_connected(meta.id, True)
            await self._discover_one(meta.id)
            self.console.print(f"Reconnected {meta.display_name}.", markup=False)
            return
        if meta is not None and not meta.requires_key:
            await self._connect_local(meta.id, arg)
            return
        if meta is None:
            self.console.print(f"[{design.WARN}]Unknown provider: {pid}[/{design.WARN}]")
            return

        while True:
            entered = await text_input(
                f"{meta.key_label or meta.display_name + ' API key'}",
                hint=f"Get one at {meta.get_key_url}  ·  input is hidden",
                password=True,
                validate=_validate_key_shape,
                palette=True,
                frame_title=f"{meta.display_name} key",
            )
            if entered in (BACK, CANCEL):
                return

            key = str(entered).strip()

            # set_as_first_default=False: the REPL's /providers add has never
            # auto-adopted the first-connected provider as the workspace
            # default — only `velune provider add` (commands/providers.py)
            # does that. Routing both through add_credential must not
            # silently change either one's existing behavior.
            result: CredentialAddResult = await run_with_status(
                add_credential(pid, key, set_as_first_default=False),
                pending=f"Verifying with {meta.display_name}…",
                ok=lambda r: (
                    f"Verified — {len(r.validation.models)} "
                    f"model{'s' if len(r.validation.models) != 1 else ''} available"
                    if r.validation and r.validation.models
                    else "Verified — key accepted"
                ),
                fail=lambda r: r.summary(),
                is_ok=lambda r: r.ok,
            )

            if result.store_error:
                self.console.print(f"[{design.DANGER}]{result.summary()}[/{design.DANGER}]")
                return

            if result.saved and disconnected(pid):
                set_connected(pid, True)
            note = override_note(pid)
            if note and result.saved:
                self.console.print(f"[{design.MUTED}]{note}[/{design.MUTED}]")

            if result.ok:
                self._report_saved(meta.display_name)
                await self._discover_one(pid)
                return

            if result.saved:
                # The status frame above is transient; keep the outcome on screen.
                self.console.print(f"[{design.WARN}]{result.summary()}[/{design.WARN}]")

            hint = _FAILURE_HINTS.get(result.validation.status) if result.validation else None
            if hint:
                self.console.print(f"[{design.MUTED}]{hint}[/{design.MUTED}]")

            if result.saved:
                # Inconclusive: the key is stored (unverified) and the
                # background verifier will re-check it. It may well work, so
                # list its models now rather than leaving the provider empty.
                await self._discover_one(pid)
                return

            action = await single_select(
                f"{meta.display_name} — not connected",
                [
                    Option("retry", "Try another key", "Enter a different API key"),
                    Option(
                        "anyway",
                        "Save anyway",
                        "Store it unverified — for when you're offline",
                    ),
                    Option("cancel", "Cancel", "Return without saving"),
                ],
                palette=True,
                frame_title=f"{meta.display_name} — not connected",
            )
            if action == "retry":
                continue
            if action == "anyway":
                # Explicitly NOT verified: the provider never accepted this key,
                # and recording it as verified is exactly the lie this rework
                # exists to remove. It will be re-checked in the background.
                # Persist directly (no re-validation) — the verdict above
                # already told us it failed.
                try:
                    persist_credential(pid, key, verified=False)
                except CredentialStoreError as exc:
                    self.console.print(
                        f"[{design.DANGER}]Could not save the credential: {exc}[/{design.DANGER}]"
                    )
                    return
                self.console.print(
                    f"[{design.WARN}]Saved unverified — Velune will re-check it "
                    f"automatically.[/{design.WARN}]"
                )
                await self._discover_one(pid)
            return

    def _report_saved(self, label: str) -> None:
        """Say where the key actually went.

        The old copy claimed "saved securely to OS keychain", which was not true:
        the key is AES-GCM-encrypted into credentials.json, and only the *master*
        key lives in the OS keyring — falling back to a machine-derived key when
        no keyring is available.
        """
        self.console.print(f"[bold {design.OK}]{label} connected.[/bold {design.OK}]")

    # ------------------------------------------------------------------
    # Model discovery
    # ------------------------------------------------------------------

    async def _discover_one(self, pid: str) -> None:
        label = catalog.display_name(pid)

        async def _scan():
            try:
                return await ModelDiscoveryScanner().scan_provider_detailed(pid)
            except Exception as exc:
                _log.debug("Discovery error for %s: %s", pid, exc)
                report = ScanReport()
                report.failed[pid] = f"{type(exc).__name__}: {exc}"[:200]
                return report

        def _ok(report) -> str:
            return f"{len(report.models)} {label} model(s) available"

        def _fail(report) -> str:
            reason = report.failed.get(pid)
            if reason and report.models:
                return (
                    f"Could not list {label} models: {reason}. Showing "
                    f"{len(report.models)} known model(s) instead."
                )
            if reason:
                return f"Could not list {label} models: {reason}"
            if pid in report.skipped:
                return f"No model discovery for {label} — use /model use <model-id>"
            return f"{label} returned no chat models for this key"

        report = await run_with_status(
            _scan(),
            pending=f"Discovering {label} models…",
            ok=_ok,
            fail=_fail,
            is_ok=lambda r: bool(r.models) and pid not in r.failed,
        )
        if not report.models or pid in report.failed:
            # Keep the reason visible; the status frame is transient.
            self.console.print(f"[{design.MUTED}]{_fail(report)}[/{design.MUTED}]")
        self._register(report.models)
        if report.models and pid not in report.failed:
            self.console.print(
                f"[{design.MUTED}]Use /model to select a model from {label}. "
                f"For file edits and commands, pick one with tool calling.[/{design.MUTED}]"
            )

    def _register(self, models) -> None:
        """Register discovered models *and* persist the catalog to disk.

        The persist step is what makes a freshly connected provider survive a
        restart. Without it the models existed only in this process: the key
        was saved correctly, but the next launch loaded a cache with no models
        for the provider and reported it as unconnected — the bug this
        reads as "my API key was lost".
        """
        if not models:
            return
        try:
            mr = self.container.get("runtime.model_registry")
            for m in models:
                mr.register(m)
            if not mr.persist():
                _log.debug("Model registry has no disk cache; discovery is session-only.")
        except Exception as exc:
            _log.debug("Could not register discovered models: %s", exc)
