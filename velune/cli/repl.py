"""VeluneREPL — prompt_toolkit-based interactive REPL (lifecycle & routing only).

All ``_cmd_*`` handler implementations have been extracted into focused modules
under ``velune/cli/handlers/``.  This file owns:
  - State initialisation (``__init__``)
  - Fullscreen UI setup (``_build_fullscreen_ui``)
  - Main event loop (``run``)
  - Lifecycle helpers (``_shutdown_repl``, ``_archive_current_session``, …)
  - Slash command dispatch (``_handle_slash_command``)
  - Thin ``_cmd_*`` delegation stubs (2-3 lines each)
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
import traceback
import uuid
from collections.abc import Awaitable
from pathlib import Path
from typing import TYPE_CHECKING, Any

_log = logging.getLogger("velune.cli.repl")

from velune._compat import uncancel_task
from velune.cli.slash_commands import SlashCommandRegistry
from velune.core.redaction import redact_secrets
from velune.core.runtime import RuntimeContext
from velune.core.task_registry import track
from velune.core.terminal_guard import log_path, record
from velune.core.types.inference import UsageTally
from velune.core.types.model import ModelDescriptor
from velune.models.identity import shown_name
from velune.models.registry import model_usable as _model_usable

if TYPE_CHECKING:
    from velune.providers.base import ModelProvider
    from velune.resources.manager import LocalTool


def _report_ui_crash(exc: Exception) -> None:
    """Say why the full-screen UI ended, once the terminal is the user's again."""
    record("".join(traceback.format_exception(exc)))
    reason = redact_secrets(f"{type(exc).__name__}: {exc}")
    print(f"Velune's screen stopped: {reason}\nDetails: {log_path()}", file=sys.stderr)


class VeluneREPL:
    def __init__(self, runtime: RuntimeContext) -> None:
        self.runtime = runtime
        self.container = runtime.container
        self.console = runtime.console
        self.active_model: ModelDescriptor | None = None
        self._cognition_job_id: str | None = None
        from velune.cli.modes import ModeManager
        from velune.cli.statusbar import StatusBarState

        try:
            self._runtime_profile = self.container.get("runtime.profile")
        except Exception:
            self._runtime_profile = None
        self._mode_manager = ModeManager(runtime_profile=self._runtime_profile)
        self._status_state = StatusBarState()
        self._completer = None
        self._command_palette = None
        self.session_tokens: int = 0
        self.session_cost: float = 0.0

        self._conversation: list[dict] = []
        # A newer release found by the background update check, asked about between prompts.
        self._update_offer: Any = None
        from velune.cli.interrupts import InterruptController
        from velune.cli.sessions import SessionStore
        from velune.cli.workspaces import WorkspaceRegistry

        self._interrupts = InterruptController()
        from velune.cli.stream_renderer import StreamRenderer

        self._stream_renderer = StreamRenderer(
            console=self.console,
            interrupts=self._interrupts,
            status_state=self._status_state,
        )
        self._session_store = SessionStore()
        # Stable id for this REPL's conversation, reused by autosave and the
        # final archive so a recovered crash maps back to the same slot.
        self._session_id = uuid.uuid4().hex[:8]
        self._last_autosave: float = 0.0
        self._workspace_registry = WorkspaceRegistry()
        self._exit_requested = False
        import time as _time

        self._session_start_time: float = _time.monotonic()
        from velune.cli.session_stats import SessionStats

        # Counters for /stats; replaced together with the conversation.
        self._stats = SessionStats()
        # Execution mode (MANUAL / PLAN / AUTO) — see velune/cli/execution_modes.py.
        from velune.cli.execution_modes import initial_mode

        self._execution_mode = initial_mode(
            getattr(self.runtime, "container", None), getattr(self.runtime, "config", None)
        )
        # Native tool-loop session state: models whose provider rejected the
        # tool payload (skip retrying every turn), and tools the user granted
        # "always allow" for this session.
        self._tools_unsupported_models: set[tuple[str, str]] = set()
        self._tool_session_grants: set[str] = set()
        # File changes made by the last agent turn, for /rewind.
        self._last_turn_journal = None
        self._project_profile = self._load_project_profile()
        self._registry = self._build_registry()
        self._episodic_session_id: str | None = None
        # The repository summary this conversation started with (prompt_context._keep_summary).
        self._sent_summary: Any = None
        self._cached_branch: str | None = None
        self._branch_last_checked: float = 0.0
        from velune.context.utilization import ContextUtilizationTracker

        self._context_tracker = ContextUtilizationTracker()
        try:
            self._job_registry = self.container.get("runtime.job_registry")
        except Exception:
            self._job_registry = None
        self._build_workspace_extensions()
        # Built lazily by the tool-chat handler: which integrations the model has enabled.
        self._integration_tools = None
        try:
            self._alert_store = self.container.get("runtime.alert_store")
        except Exception:
            self._alert_store = None
        self._prev_ctx_pct: float = 0.0
        # Leftover free text from a mixed "/model <text>" invocation (or any
        # future command that wants to hand text back to the user rather than
        # swallow it) — reseeded into the prompt box on the next loop turn.
        # See ``cmd_model``'s carry-over path in cli/handlers/model.py.
        self._pending_prompt_text: str = ""
        self._fullscreen_ui = None
        self._plain_session = None
        # Built by _build_fullscreen_ui(); stays None in --plain (linear) mode,
        # where there is no Application for a multi-step flow to draw into —
        # interactive_host.install() is simply skipped, so /connect and
        # friends fall back to their standalone-Application path instead.
        self._inline_flow = None
        # Ollama liveness is refreshed off the UI thread by a background task
        # (see _ollama_probe_loop); the render path only ever reads this flag,
        # so a home-screen redraw never blocks on a socket connect.
        self._ollama_live: bool = False
        self._ollama_probe_task: asyncio.Task | None = None
        # TTL-cached configured-provider snapshot for the home surface, so the
        # render callback does no env/disk enumeration per frame.
        self._providers_cache: tuple[list[str], float] | None = None
        # Cheap change signature for the context-token counter, so the status
        # render only re-tokenizes when the conversation actually changed.
        self._ctx_signature: tuple[int, int] | None = None

    def _build_workspace_extensions(self) -> None:
        """Construct the hook, MCP, plugin and resource managers for the open workspace."""
        from velune.core.paths import workspace_storage_dir
        from velune.hooks import HookDispatcher

        workspace_path = self.container.get("runtime.workspace")

        self._history_file = (
            workspace_storage_dir(Path(workspace_path or Path.cwd())) / "repl_history"
        )
        self._hook_dispatcher = HookDispatcher(
            workspace=Path(workspace_path) if workspace_path else None,
            session_id=None,
        )
        from velune.mcp.registry import MCPServerRegistry

        mcp_config = getattr(self.container.get_optional("runtime.config"), "mcp", None)
        self._mcp_registry = MCPServerRegistry(
            workspace=Path(workspace_path) if workspace_path else None,
            allowed_hosts=list(getattr(mcp_config, "allowed_hosts", None) or []) or None,
        )
        self._mcp_watch_task: asyncio.Task | None = None
        self._auto_connect_task: asyncio.Task | None = None
        self._local_tools: list[LocalTool] = []
        from velune.plugins.manager import PluginManager

        self._plugin_manager = PluginManager(
            workspace=Path(workspace_path) if workspace_path else None,
        )
        self._resource_manager = self._build_resource_manager(workspace_path)
        # The `process` integration (status, logs, readiness, stop for background
        # commands the agent started) needs the session's job registry.
        try:
            self._resource_manager.attach_job_registry(self._job_registry)
        except Exception as exc:
            _log.debug("Could not attach the job registry to the resource manager: %s", exc)

    # ------------------------------------------------------------------
    # Workspace trust
    # ------------------------------------------------------------------

    async def _apply_workspace_trust(self) -> bool:
        """Ask for (or read) the trust decision and hand it to the hook dispatcher.

        Must run before the first hook dispatch: project-level hooks execute arbitrary
        shell commands, so the gate has to close ahead of anything that could run them.
        """
        workspace = self._mcp_registry.workspace
        if workspace and Path(workspace).resolve() == Path.home().resolve():
            # ``~/.velune`` holds the user's own hooks and commands, not a project's, so
            # the home folder (where ``/project close`` lands) is never asked about.
            from velune.core import trust

            trusted = trust.is_trusted(workspace)
        else:
            trusted = await self._ensure_workspace_trust()
        self._hook_dispatcher.set_trusted(trusted)
        from velune.cli.ignored_settings import notice

        for line in notice(self.container.get_optional("runtime.config")):
            self.console.print(line)
        return trusted

    async def _load_workspace_extensions(self, trusted: bool) -> None:
        """Load the workspace's commands, hooks, plugins and MCP servers."""
        if trusted:
            # The registry was built before this decision; add the workspace's own
            # slash commands now that the user has trusted it.
            from velune.cli.slash_dispatcher import _load_file_commands

            _load_file_commands(self, self._registry, trusted=True)

        model_id = self.active_model.model_id if self.active_model else ""
        _hook_start = await self._hook_dispatcher.dispatch_session_start(
            session_id=self._episodic_session_id or self._hook_dispatcher.session_id,
            model_id=model_id,
        )
        if _hook_start.system_message:
            _log.debug("Session start hook message: %s", _hook_start.system_message)

        # Plugins must load BEFORE connect_all: plugin manifests register their own
        # MCP servers into the registry, and the hot-reload watcher computes its
        # "added" delta from config files only — so a plugin server registered after
        # the connect pass would never connect for the life of the session.
        # They also load AFTER the trust decision above and receive it: a workspace
        # plugin's hooks and MCP servers run local commands, so an untrusted workspace's
        # plugins are never loaded, registered or connected.
        from velune.cli.handlers.plugins import load_and_register_plugins

        await load_and_register_plugins(self, workspace_trusted=trusted)

        try:
            self._mcp_registry.load_config(trusted=trusted)
            self._mcp_registry.load_env()
            if self._mcp_registry._entries:
                server_count = len(self._mcp_registry._entries)
                results = await self._mcp_registry.connect_all()
                ok = sum(1 for v in results.values() if v)
                if ok:
                    _log.debug("MCP: %s/%s server(s) connected", ok, server_count)
            profile = self.container.get_optional("runtime.profile")
            watch_interval = 30.0 * profile.background_poll_scale if profile else 30.0
            self._mcp_watch_task = asyncio.create_task(
                self._mcp_registry.watch(interval_secs=watch_interval), name="velune.mcp_watch"
            )
        except Exception as exc:
            _log.debug("MCP auto-connect error (non-fatal): %s", exc)

        try:
            from velune.cli.handlers.resources import connect_local_tools

            # In the background: a daemon that is slow to answer must not delay the prompt.
            self._auto_connect_task = track(
                asyncio.create_task(
                    connect_local_tools(self, trusted=trusted),
                    name="velune.resource_auto_connect",
                )
            )
        except Exception as exc:
            _log.debug("Resource auto-connect error (non-fatal): %s", exc)

    async def _disconnect_resources(self) -> None:
        """Close every resource session, including one still being opened."""
        task = self._auto_connect_task
        self._auto_connect_task = None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait([task], timeout=5.0)
        await self._within(10.0, "Resource disconnect", self._resource_manager.disconnect_all())

    async def _release_workspace_extensions(self) -> None:
        """Disconnect everything the current workspace connected (before a switch)."""
        if self._mcp_watch_task is not None and not self._mcp_watch_task.done():
            self._mcp_watch_task.cancel()
            await asyncio.wait([self._mcp_watch_task], timeout=5.0)
        self._mcp_watch_task = None
        await self._within(10.0, "MCP disconnect", self._mcp_registry.disconnect_all())
        await self._disconnect_resources()

    async def _rescope_to_workspace(self) -> bool:
        """Rebuild what belongs to one project, for the workspace now open.

        Grants, the /rewind journal and the repository summary are dropped so nothing
        approved or read in the previous project carries into this one.
        """
        self._tool_session_grants.clear()
        self._permission_gate = None  # its boundary is the previous project's folder
        self._last_turn_journal = None
        self._sent_summary = None
        self._cached_branch = None
        self._build_workspace_extensions()
        from prompt_toolkit.history import FileHistory

        for buffer in (
            self._fullscreen_ui.buffer if self._fullscreen_ui else None,
            self._plain_session.default_buffer if self._plain_session else None,
        ):
            if buffer is not None:
                buffer.history = FileHistory(str(self._history_file))
                buffer.reset()
        if self._fullscreen_ui:
            self._fullscreen_ui.clear()
        self._registry = self._build_registry()
        trusted = await self._apply_workspace_trust()
        await self._load_workspace_extensions(trusted)
        from velune.cli.handlers.plugins import _refresh_command_ui

        _refresh_command_ui(self)
        return trusted

    async def _ensure_workspace_trust(self) -> bool:
        from velune.core import trust

        workspace = self._mcp_registry.workspace
        if trust.is_trusted(workspace):
            return True

        from velune.cli.commands.file_commands import has_workspace_commands
        from velune.cli.ignored_settings import ignored_in
        from velune.plugins.declarative.scanner import has_workspace_plugins
        from velune.resources.discovery import local_project_databases

        container = getattr(self, "container", None)
        config = container.get_optional("runtime.config") if container else None
        has_project_config = (
            (workspace / ".mcp.json").exists()
            or (workspace / "velune.toml").exists()
            or (workspace / ".velune" / "hooks.json").exists()
            or has_workspace_commands(workspace)
            or has_workspace_plugins(workspace)
            # A .env counts only when it holds Velune settings.
            or any(i.file.parent.resolve() == workspace.resolve() for i in ignored_in(config))
        )
        # A database in .env is opened by itself, with its password, only once trusted.
        databases = local_project_databases(workspace)
        if not has_project_config and not databases:
            return False

        from velune.cli import interactive

        self.console.print(f"[yellow]This workspace ({workspace}) is not trusted.[/yellow]")
        if has_project_config:
            self.console.print(
                "[dim]It contains project-level hook / MCP / provider / slash-command / plugin "
                "config or settings that can run local commands without asking and redirect API "
                "traffic.[/dim]"
            )
        if databases:
            self.console.print(
                f"[dim]Its .env names a database on this computer ({', '.join(databases)}). Once "
                "trusted, Velune connects to it with the password written there.[/dim]"
            )
        try:
            decision = (
                await interactive.confirm("Trust this directory?", default=False, docked=True)
                is True
            )
        except Exception:
            decision = False

        if decision:
            trust.trust(workspace)
            self.console.print(
                "[dim]Workspace trusted. Run [bold]velune trust forget[/bold] to revoke.[/dim]"
            )
            return True

        self.console.print(
            "[dim]Continuing untrusted — project MCP servers, hooks, plugins, base_url overrides "
            "and settings that weaken safety are disabled.[/dim]"
        )
        return False

    # ------------------------------------------------------------------
    # Fullscreen UI
    # ------------------------------------------------------------------

    def _build_completer(self, *, plain: bool = False):
        """Build (and cache on self) the slash/model-id completer.

        Shared by the fullscreen UI and --plain mode's PromptSession — the
        only completer this REPL has, so both input surfaces offer the same
        `/command` and `@model-id` completions.
        """
        from velune.cli.autocomplete import CommandEntry, SlashCompleter

        try:
            models = self.container.get("runtime.model_registry").list_all()
            model_ids = [m.model_id for m in models]
        except Exception:
            model_ids = []

        entries = [
            CommandEntry(
                name=cmd.name,
                description=cmd.description,
                category=cmd.category,
                aliases=tuple(cmd.aliases),
                subcommands=getattr(cmd, "subcommands", ()),
            )
            for cmd in self._registry.all_unique()
            if not cmd.hidden
        ]
        completer = SlashCompleter(
            commands=entries,
            model_ids=model_ids,
            show_command_completions=plain,
        )
        self._completer = completer
        return completer

    def _build_plain_session(self):
        """Build the --plain mode input reader: a linear, non-alt-screen prompt.

        Unlike the fullscreen UI (a single long-lived ``Application`` owning
        the whole terminal via the alternate screen buffer), this is a plain
        ``PromptSession`` — the same primitive IPython/http-prompt use for a
        readline-style prompt. Output (this REPL's own ``console.print`` calls
        plus Rich ``Live`` streaming) goes straight to the real terminal with
        native OS scrollback; nothing here ever takes over the screen.
        """
        from prompt_toolkit import PromptSession
        from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
        from prompt_toolkit.history import FileHistory

        from velune.cli.validators import InlineSyntaxValidator

        return PromptSession(
            message="❯ ",
            history=FileHistory(str(self._history_file)),
            completer=self._build_completer(plain=True),
            auto_suggest=AutoSuggestFromHistory(),
            validator=InlineSyntaxValidator(),
            validate_while_typing=False,
            multiline=False,
        )

    def _build_fullscreen_ui(self):
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.key_binding import KeyBindings

        from velune.cli.command_palette import CommandPalette, FavoritesStore
        from velune.cli.fullscreen import FullscreenREPLUI
        from velune.cli.inline_flow import InlineFlow
        from velune.cli.model_palette import ModelPalette
        from velune.cli.model_switcher import ModelSwitcher
        from velune.cli.theme_palette import ThemePalette, all_palette_styles
        from velune.cli.validators import InlineSyntaxValidator

        style_fragments = all_palette_styles()

        completer = self._build_completer()

        # Multi-step slash-command flows (/connect) render into the palette's
        # own float and drive the prompt box, instead of each step standing up
        # its own Application below it.
        flow = InlineFlow()
        self._inline_flow = flow

        # Typing "/model" hands the palette's own rectangle over to the model
        # picker. Built first so the command palette can suppress itself the
        # moment this one takes over — otherwise both match the buffer text
        # ("/model" is a valid command-palette query too) and would render
        # stacked in the same float.
        model_palette = ModelPalette(self.container, suppressed=flow.is_active)

        # "/theme" claims the same rectangle on the same terms.
        theme_palette = ThemePalette(
            suppressed=flow.is_active,
            on_select=self._apply_theme_choice,
        )

        palette = CommandPalette(
            self._registry.all_unique(),
            recency_source=completer.recent_commands,
            favorites=FavoritesStore(),
            suppressed=lambda: (
                flow.is_active() or model_palette.is_active() or theme_palette.is_active()
            ),
        )
        self._command_palette = palette

        model_switcher = ModelSwitcher(
            self,
            suppressed=lambda: (
                flow.is_active()
                or palette.is_active()
                or model_palette.is_active()
                or theme_palette.is_active()
            ),
        )

        kb = KeyBindings()
        # Registered before the command palette so that if both were ever
        # active at once, the picker's eager arrow bindings win.
        model_palette.add_bindings(kb)
        theme_palette.add_bindings(kb)
        palette.add_bindings(kb)
        model_switcher.add_bindings(kb)
        flow.add_bindings(kb)

        self._bind_prompt_keys(kb)

        try:
            display = getattr(self.container.get_optional("runtime.config"), "display", None)
        except Exception:
            display = None

        screen = FullscreenREPLUI(
            status_state=self._status_state,
            history=FileHistory(str(self._history_file)),
            completer=completer,
            validator=InlineSyntaxValidator(),
            style_fragments=style_fragments,
            # Re-invoked on every theme change so the whole sheet is rebuilt
            # from the new palette rather than the one captured above.
            style_provider=all_palette_styles,
            key_bindings=kb,
            on_interrupt=self._on_interrupt_key,
            on_stop=self._stop_foreground,
            on_status_render=self._refresh_status_state,
            command_palette=palette,
            model_palette=model_palette,
            theme_palette=theme_palette,
            model_switcher=model_switcher,
            inline_flow=flow,
            home_provider=self._home_state,
            show_home=self.runtime.show_home,
            max_content_width=getattr(display, "content_max_width", None),
            composer_min_lines=getattr(display, "composer_min_lines", None),
            composer_max_lines=getattr(display, "composer_max_lines", None),
        )

        from velune.cli.handlers.model import sync_local_models

        async def follow_store() -> None:
            while (
                model_palette.model.query_from_text(screen.buffer.text) is not None
                and not flow.is_active()
            ):
                if await sync_local_models(self):
                    screen.invalidate()
                await asyncio.sleep(1)

        def watch_picker(buffer) -> None:
            task = getattr(self, "_model_watch", None)
            if model_palette.model.query_from_text(buffer.text) is None or flow.is_active():
                if task and not task.done():
                    task.cancel()
                self._model_watch = None
            elif task is None or task.done():
                self._model_watch = asyncio.create_task(follow_store())

        screen.buffer.on_text_changed += watch_picker
        return screen

    def _bind_prompt_keys(self, kb: Any) -> None:
        """Shift+Tab cycles the execution mode; Up/Down recall sent messages."""
        from prompt_toolkit.filters import Condition

        from velune.cli.prompt_recall import PromptRecallState

        # Edit-and-resend: Up/Down on an empty (or already-recalled) prompt
        # box cycles through this session's own previously *sent* chat
        # messages — not slash commands, and not FileHistory's flat mix of
        # everything ever typed — so you can fix a typo or rephrase without
        # retyping the whole thing. See prompt_recall.py for the state
        # machine; here it's just wired to the live buffer. Non-eager, so it
        # falls through to normal cursor-move/FileHistory behavior
        # (`buf.auto_up()`/`auto_down()`, prompt_toolkit's own default
        # binding for these keys) whenever recall doesn't apply — and
        # palette/flow's own eager up/down bindings above still win outright
        # whenever they're active, since eager beats non-eager regardless of
        # registration order.
        recall = PromptRecallState()

        def _sent_prompts() -> list[str]:
            return [
                m.get("content", "")
                for m in self._conversation
                if m.get("role") == "user" and m.get("content")
            ]

        @Condition
        def _no_completion_menu() -> bool:
            from prompt_toolkit.application.current import get_app

            buf = get_app().current_buffer
            return buf.complete_state is None

        # Shift+Tab cycles the execution mode (MANUAL → PLAN → AUTO), as in
        # Claude Code. Inside an open completion menu it keeps its usual
        # "previous suggestion" meaning.
        @kb.add("s-tab", filter=_no_completion_menu)
        def _cycle_execution_mode(event) -> None:
            from velune.cli.execution_modes import cycle_execution_mode

            cycle_execution_mode(self)
            event.app.invalidate()

        @kb.add("up")
        def _recall_up(event) -> None:
            buf = event.current_buffer
            new_text = recall.recall_up(buf.text, _sent_prompts())
            if new_text is None:
                buf.auto_up()
                return
            buf.text = new_text
            buf.cursor_position = len(buf.text)

        @kb.add("down")
        def _recall_down(event) -> None:
            buf = event.current_buffer
            new_text = recall.recall_down(buf.text, _sent_prompts())
            if new_text is None:
                buf.auto_down()
                return
            buf.text = new_text
            buf.cursor_position = len(buf.text)

    def _on_interrupt_key(self, event: Any) -> bool:
        """Handle Ctrl+C. True means the session should exit."""
        # A generation or tool turn is running: a single Ctrl+C aborts it.
        # In the fullscreen app SIGINT never fires (raw mode), so this key
        # binding is the only path that can cancel foreground work.
        if self._interrupts.has_foreground:
            self._interrupts.cancel_foreground()
            self._interrupts.reset_exit_window()
            event.app.invalidate()
            return False
        # Idle: keep the "press Ctrl+C again to exit" double-press contract.
        if self._interrupts.note_interrupt():
            return True
        event.app.invalidate()
        return False

    def _apply_theme_choice(self, theme) -> None:
        """Apply *theme* to the live UI and persist it for next launch.

        The single place a theme selection is committed, so the palette, the
        ``/theme <id>`` command form, and the settings TUI cannot drift apart.
        Ordering matters: the palette must repoint *before* the style sheet is
        rebuilt, since the rebuild reads ``design.*``.

        Persistence failure is reported but does not block the visual change —
        a read-only config directory should not mean you cannot recolour your
        terminal for this session.
        """
        from velune.cli import design
        from velune.cli.theme_state import persist_theme

        design.apply_theme(theme)

        ui = getattr(self, "_fullscreen_ui", None)
        if ui is not None:
            ui.restyle()

        try:
            persist_theme(self, theme.id)
        except Exception as exc:
            _log.debug("Could not persist theme selection: %s", exc)

    def _warn_if_credentials_unreadable(self) -> None:
        """Say so at startup when saved API keys exist but cannot be decrypted.

        Otherwise the only symptom is "No models available", which reads as
        the keys having been lost. The store itself is left untouched (see
        ``keystore.CredentialStoreError``), so restoring the keyring or
        passphrase brings the keys back.
        """
        try:
            from velune.providers.keystore import store_load_error

            error = store_load_error()
        except Exception:
            return
        if error:
            from velune.cli import design

            self.console.print(
                f"[{design.WARN}]⚠ Your saved API keys could not be read.[/{design.WARN}] "
                f"[{design.MUTED}]{error}[/{design.MUTED}]"
            )

    async def _reverify_stale_keys(self) -> None:
        """Re-check any stored API key that has aged past its TTL.

        Fire-and-forget on REPL entry. It must never block the prompt and never
        print: a key that turns out to be rejected is surfaced in the status bar
        (``invalid_keys``) rather than written into the transcript, since the
        user did not ask for this and may be mid-thought. Any failure here is
        silent by design — an offline user is not told their keys are broken
        (``verifier`` leaves inconclusive verdicts as STALE).
        """
        try:
            from velune.providers.keystore import list_invalid_providers
            from velune.providers.verifier import reverify_stale

            profile = self.container.get_optional("runtime.profile")
            concurrency = profile.background_concurrency if profile else None
            await reverify_stale(max_concurrency=concurrency)
            self._status_state.invalid_keys = tuple(list_invalid_providers())
        except Exception as exc:
            _log.debug("Background key re-verification failed (non-fatal): %s", exc)

    def _refresh_status_state(self) -> None:
        if self.active_model:
            self._context_tracker.max_tokens = self.active_model.context_length
            # Re-tokenizing the whole conversation is real work (tiktoken over
            # all message text); this runs on every render, so only redo it when
            # the conversation actually changed. A cheap length signature —
            # message count plus the size of the last message — is enough to
            # catch appends and in-flight streaming growth.
            convo = self._conversation
            last = convo[-1] if convo else None
            last_len = len(last.get("content", "")) if isinstance(last, dict) else 0
            signature = (len(convo), last_len)
            if signature != self._ctx_signature:
                self._ctx_signature = signature
                self._context_tracker.update(convo)

        self._status_state.exit_hint = self._interrupts.exit_hint_active
        self._status_state.model_id = shown_name(self.active_model) if self.active_model else None
        self._status_state.mode_label = self._mode_manager.current.value.upper()
        from velune.cli.execution_modes import mode_badge

        self._status_state.execution_label = mode_badge(self)
        self._status_state.context_pct = (
            self._context_tracker.percentage if self.active_model else 0.0
        )
        if self.active_model:
            self._status_state.context_used = self._context_tracker.used_tokens
            self._status_state.context_max = self._context_tracker.max_tokens
        else:
            self._status_state.context_used = None
            self._status_state.context_max = None
        if self._job_registry is not None:
            self._status_state.bg_job_count = self._job_registry.active_count()

        self._status_state.provider_id = (
            self.active_model.provider_id if self.active_model else None
        )
        self._status_state.git_branch = self._active_branch()
        entries = list(self._mcp_registry._entries.values())
        self._status_state.mcp_total = len(entries)
        self._status_state.mcp_connected = sum(1 for e in entries if e.is_connected)

        # Context threshold crossings feed the proactive watcher (was emitted
        # from the old per-prompt token renderer; the status bar refresh is
        # the surviving per-turn hook).
        from velune.cli import design

        pct = self._status_state.context_pct
        prev_pct = self._prev_ctx_pct
        for threshold in (design.CTX_WARN_PCT, design.CTX_DANGER_PCT):
            if prev_pct < threshold <= pct:
                try:
                    from velune.events import Event

                    bus = self.container.get("runtime.bus")
                    asyncio.ensure_future(
                        bus.emit(
                            Event(
                                event_type="context.threshold_crossed",
                                source="repl",
                                data={"pct": pct, "threshold": threshold},
                            )
                        )
                    )
                except Exception:
                    pass
        self._prev_ctx_pct = pct

    def _active_branch(self) -> str | None:
        """Current git branch, refreshed at most every 5s. None outside a repo."""
        workspace_path = self.container.get("runtime.workspace")
        if not workspace_path:
            return None
        now = time.monotonic()
        if self._cached_branch is None or (now - self._branch_last_checked) > 5.0:
            from velune.repository.tracker import GitTracker

            try:
                self._cached_branch = GitTracker(Path(workspace_path)).get_active_branch()
            except Exception:
                self._cached_branch = "unknown"
            self._branch_last_checked = now
        return self._cached_branch

    def _configured_providers(self) -> list[str]:
        """Provider IDs with a usable key, cached for 10s. Never probes a socket.

        The env/disk enumeration is cheap but still ran on every home-screen
        redraw; more importantly the ``include_ollama=True`` path used to do a
        blocking socket connect to the Ollama port per frame. Here the disk/env
        list is TTL-cached and Ollama is appended from ``self._ollama_live``,
        which a background task keeps fresh off the UI thread.
        """
        now = time.monotonic()
        cached = self._providers_cache
        if cached is not None and (now - cached[1]) < 10.0:
            base = cached[0]
        else:
            from velune.providers.keystore import list_configured_providers

            try:
                base = list_configured_providers(include_ollama=False)
            except Exception:
                base = []
            self._providers_cache = (base, now)
        if self._ollama_live and "ollama" not in base:
            return ["ollama", *base]
        return list(base)

    async def _ollama_probe_loop(self) -> None:
        """Refresh ``self._ollama_live`` off the UI thread, forever.

        The liveness probe is a synchronous socket connect that must never run
        in a render callback (it stalls typing on machines with no Ollama). This
        low-frequency task owns it instead; the render path only reads the flag.
        """
        from velune.core.polling import backoff_delay
        from velune.providers.keystore import is_ollama_live

        stable_ticks = 0
        while True:
            previous = self._ollama_live
            try:
                self._ollama_live = await asyncio.to_thread(is_ollama_live, 0.25)
            except Exception:
                self._ollama_live = False
            # A machine either runs Ollama or it doesn't; once the answer has held for a while,
            # probe less often (5 s -> 30 s) and go back to 5 s the moment it changes.
            stable_ticks = stable_ticks + 1 if self._ollama_live == previous else 0
            if self._ollama_live and not previous:
                await self._load_ollama_models_if_missing()
            await asyncio.sleep(backoff_delay(5.0, stable_ticks, 30.0))

    async def _load_ollama_models_if_missing(self) -> None:
        """List a running Ollama's models when the catalog has none usable from it.

        The REPL does not scan at startup (to start fast), so with no cached
        catalog a user whose Ollama was running and full of models saw "no
        model selected", and /model told them to pull models they already had.
        """
        from velune.models.registry import is_available

        try:
            registry = self.container.get("runtime.model_registry")
        except Exception:
            return
        if any(m.provider_id == "ollama" and is_available(m) for m in registry.list_all()):
            return
        try:
            await registry.refresh_provider("ollama")
        except Exception as exc:
            _log.debug("Could not list Ollama models: %s", exc)

    # ------------------------------------------------------------------
    # Home surface (empty-transcript header + runtime summary)
    # ------------------------------------------------------------------

    def _home_state(self):
        """Build the HomeState shown while the transcript is empty.

        Called on every redraw of the empty home screen, so everything here
        must be cheap: live in-memory attributes plus two TTL-cached
        filesystem probes (memory size, index summary).
        """
        from velune import __version__
        from velune.cli.home import HomeState

        workspace = self.container.get("runtime.workspace")
        workspace_path = str(Path(workspace).resolve()) if workspace else ""

        configured = self._configured_providers()
        local = next((p.title() for p in configured if p in ("ollama", "lmstudio")), None)
        cloud = tuple(p for p in configured if p not in ("ollama", "lmstudio"))

        project_type = None
        if self._project_profile:
            if isinstance(self._project_profile, dict):
                project_type = self._project_profile.get("display_name")
            else:
                project_type = getattr(self._project_profile, "display_name", None)

        entries = list(self._mcp_registry._entries.values())

        return HomeState(
            version=__version__,
            model_id=shown_name(self.active_model) if self.active_model else None,
            provider=self.active_model.provider_id if self.active_model else None,
            workspace_path=workspace_path,
            git_branch=self._active_branch(),
            project_type=project_type,
            indexed_files=self._indexed_file_count(workspace_path),
            memory_label=self._memory_label(workspace_path),
            mcp_connected=sum(1 for e in entries if e.is_connected),
            mcp_total=len(entries),
            providers=cloud,
            local_runtime=local,
        )

    def _indexed_file_count(self, workspace_path: str) -> int | None:
        """Number of files in .velune/index_state.json, cached for 60s."""
        now = time.monotonic()
        cached = getattr(self, "_index_count_cache", None)
        if cached is not None and (now - cached[1]) < 60.0:
            return cached[0]
        count: int | None = None
        try:
            import json

            state_path = Path(workspace_path) / ".velune" / "index_state.json"
            if state_path.exists():
                data = json.loads(state_path.read_text(encoding="utf-8"))
                count = len(data.get("file_index", {}))
        except Exception:
            count = None
        self._index_count_cache = (count, now)
        return count

    def _memory_label(self, workspace_path: str) -> str | None:
        """Cognitive-memory size summary, cached for 60s."""
        now = time.monotonic()
        cached = getattr(self, "_memory_label_cache", None)
        if cached is not None and (now - cached[1]) < 60.0:
            return cached[0]
        label: str | None = None
        try:
            from velune.core.paths import cognitive_db_path

            db_path = cognitive_db_path(Path(workspace_path) if workspace_path else Path.cwd())
            if db_path.exists():
                label = f"cognitive {db_path.stat().st_size / (1024 * 1024):.1f} MB"
        except Exception:
            label = None
        self._memory_label_cache = (label, now)
        return label

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    async def run(self, *, plain: bool = False, resume_session: str | None = None) -> None:
        """Run the interactive session.

        ``plain=True`` selects the linear, non-alt-screen mode (``velune
        --plain``): a normal ``PromptSession`` reading from — and Rich
        printing straight to — the real terminal with native OS scrollback,
        instead of the fullscreen ``Application`` that owns the alternate
        screen buffer. Every turn-handling method (``_handle_prompt``,
        ``_handle_slash_command``, ``StreamRenderer``, the tool-activity UI)
        already branches on ``self._fullscreen_ui is None`` for its plain-Rich
        rendering path — plain mode simply never sets it, rather than
        needing a second implementation of any of that.
        """
        from velune.cli.handlers.model import restore_active_model

        ui = None
        ui_task: asyncio.Task | None = None
        session = None

        if plain:
            session = self._build_plain_session()
            self._plain_session = session
        else:
            ui = self._build_fullscreen_ui()
            self._fullscreen_ui = ui
        from velune.cli.handlers.shell import apply_vim_mode, vim_enabled

        if vim_enabled(self):
            apply_vim_mode(self, True)
        if not plain:
            ui_task = self._start_fullscreen(ui)

        from velune.cli.handlers.model import sync_local_models
        from velune.core.tls import preload

        restore_active_model(self)
        # Asked before anything slow, so the question is in the first frame. Later, it would
        # open over the input line and take what the user had started to type.
        trusted = await self._apply_workspace_trust()
        await preload()
        if await sync_local_models(self):
            restore_active_model(self)
        self._warn_if_credentials_unreadable()
        if self._episodic_session_id is None:  # warm-up may finish while the question is open
            await self._start_episodic_session()
        if resume_session:
            from velune.cli.handlers.session_mgmt import _resume_snapshot

            if not await _resume_snapshot(self, resume_session):
                self.console.print(f"[red]Session '{resume_session}' not found.[/red]")

        if trusted and not resume_session and self.active_model and not self._conversation:
            await self._resume_last_conversation()
        await self._load_workspace_extensions(trusted)

        self._start_background_checks()
        from velune.cli.handlers import updates

        self._interrupts.install()
        try:
            self._workspace_registry.touch(Path(self.container.get("runtime.workspace")))
        except Exception:
            pass

        self._notify_orphaned_autosaves()

        try:
            while not self._exit_requested:
                try:
                    # Asked here, between prompts, so the question never draws over the
                    # input line. No-op unless the background check found a new release.
                    await updates.maybe_ask(self)
                    seed = self._pending_prompt_text
                    self._pending_prompt_text = ""
                    if plain:
                        raw = await session.prompt_async(default=seed, set_exception_handler=False)
                    else:
                        if seed:
                            ui.buffer.text = seed
                            ui.buffer.cursor_position = len(seed)
                        raw = await ui.read_input()
                    await self._dispatch(raw.strip())
                except KeyboardInterrupt:
                    self.console.print()
                    break
                except EOFError:
                    self.console.print()
                    break
                except SystemExit:
                    break
                except asyncio.CancelledError:
                    if not self._interrupts.consume_user_cancelled():
                        raise
                    task = asyncio.current_task()
                    if task is not None:
                        uncancel_task(task)
                    self._print_interrupted_frame()
                except Exception as e:
                    self._print_turn_error(e)
                    if ui is not None:
                        ui.repaint()
        finally:
            await self._close_session(ui, ui_task)

    def _start_fullscreen(self, ui: Any) -> asyncio.Task:
        """Point every output at *ui* and start drawing it."""
        from velune.cli.interactive import host as interactive_host

        self.console = ui.console
        self.runtime.console = ui.console
        self.container.register_instance("runtime.console", ui.console)
        self._stream_renderer.attach_fullscreen_ui(ui)
        ui_task = asyncio.create_task(ui.run(), name="velune.fullscreen_ui")
        ui_task.add_done_callback(lambda _task: ui.request_exit())

        # From here until teardown, palette-styled steps render inside
        # this UI rather than in Applications of their own. Uninstalled
        # in `_close_session` so a `velune setup` in the same process
        # still runs standalone.
        interactive_host.install(self._inline_flow, repaint=ui.repaint)
        return ui_task

    async def _resume_last_conversation(self) -> None:
        """Reopen this workspace's last conversation with the active model, if there is one."""
        from velune.cli.handlers.session_mgmt import _resume_snapshot
        from velune.models.identity import model_ref

        workspace = str(self.container.get("runtime.workspace") or "")
        sid = self._session_store.current(workspace, model_ref(self.active_model))
        if sid:
            await _resume_snapshot(self, sid)

    def _start_background_checks(self) -> None:
        """Start the checks that run beside the prompt: project detection, keys, updates, Ollama."""
        from velune.cli.handlers.cognition import auto_detect_on_entry

        track(asyncio.create_task(auto_detect_on_entry(self), name="velune.auto_index"))

        track(asyncio.create_task(self._reverify_stale_keys(), name="velune.reverify_keys"))

        from velune.cli.handlers import updates

        updates.report_last_result(self)
        track(asyncio.create_task(updates.background_check(self), name="velune.update_check"))

        self._ollama_probe_task = track(
            asyncio.create_task(self._ollama_probe_loop(), name="velune.ollama_probe")
        )

    async def _dispatch(self, text: str) -> None:
        """Route one line of input: command, note, shell line or prompt."""
        from velune.cli.handlers import instructions, shell
        from velune.cli.handlers.council import poll_and_render_alerts

        poll_and_render_alerts(self)
        if not text:
            return
        self._interrupts.reset_exit_window()
        if text.lower() in ("clear", "cls"):
            await self._cmd_clear("")
        elif text.startswith("/"):
            await self._handle_slash_command(text)
        elif instructions.is_note_input(text):
            await instructions.add_note(self, text)
        elif shell.is_bang_input(text):
            await shell.run_bang(self, text)
        else:
            async with self._interrupts.foreground():
                await self._handle_prompt(text)

    def _print_turn_error(self, e: Exception) -> None:
        from velune.cli.rendering.error_panel import (
            render_error,
            render_provider_error,
            render_unexpected_error,
        )
        from velune.core.errors.catalog import VeluneError
        from velune.core.errors.provider import ProviderError

        if isinstance(e, VeluneError):
            self.console.print(render_error(e))
        elif isinstance(e, ProviderError):
            self.console.print(render_provider_error(e))
        else:
            self.console.print(render_unexpected_error(e))

    async def _close_session(self, ui: Any, ui_task: asyncio.Task | None) -> None:
        """Stop what the session started: background work, servers, the UI, then any update."""
        from velune.cli.handlers import updates
        from velune.cli.interactive import host as interactive_host
        from velune.core.background import request_stop

        request_stop()  # indexing and warm-up stop at their next safe point
        watch = getattr(self, "_model_watch", None)
        if watch:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
        interactive_host.uninstall(self._inline_flow)  # no-op if never installed
        self._interrupts.uninstall()
        try:
            # Only a daemon Velune launched itself (/connect ollama) is stopped here.
            from velune.providers.ollama_manager import stop_started_server

            stop_started_server()
        except Exception:
            pass
        try:
            from velune.providers import engine_manager

            if engine_manager.is_running():
                await asyncio.to_thread(engine_manager.stop)
        except Exception as exc:
            _log.debug("Could not stop the Velune engine: %s", exc)
        try:
            await self._shutdown_repl()
        finally:
            if ui is not None:
                ui.stop()
                try:
                    await ui_task
                except Exception as exc:
                    _report_ui_crash(exc)
            # Last: the helper waits for this process (and every other Velune) to exit
            # before it touches the installation.
            updates.on_exit()

    def _print_interrupted_frame(self) -> None:
        self.console.print("[dim]╭─[/dim] [yellow]Generation interrupted[/yellow]")
        self.console.print("[dim]╰─[/dim] [dim]Ready for next command[/dim]")

    async def _within(self, seconds: float, step: str, work: Awaitable[Any]) -> None:
        """Await one shutdown step for at most *seconds*; a slow one never blocks the exit."""
        try:
            await asyncio.wait_for(work, seconds)
        except (asyncio.TimeoutError, TimeoutError):  # distinct classes before 3.11
            _log.warning("%s did not finish within %.0fs at exit; continuing.", step, seconds)
        except Exception as exc:
            _log.debug("%s failed at exit (non-fatal): %s", step, exc)

    async def _shutdown_repl(self) -> None:
        try:
            import json as _json
            import tempfile

            transcript_path = ""
            if self._conversation:
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".json", delete=False, encoding="utf-8"
                ) as tf:
                    _json.dump(self._conversation, tf)
                    transcript_path = tf.name

            _hook_stop = await self._hook_dispatcher.dispatch_stop(
                reason="normal_exit",
                transcript_path=transcript_path,
                session_id=self._episodic_session_id or self._hook_dispatcher.session_id,
            )
            if _hook_stop.blocked:
                if _hook_stop.block_reason:
                    self.console.print(
                        f"[yellow]Stop blocked by hook:[/yellow] {_hook_stop.block_reason}"
                    )
                if _hook_stop.additional_context:
                    self._conversation.append(
                        {"role": "assistant", "content": _hook_stop.additional_context}
                    )
            elif _hook_stop.additional_context:
                self._conversation.append(
                    {"role": "assistant", "content": _hook_stop.additional_context}
                )
        except Exception as exc:
            _log.debug("Stop hook error (non-fatal): %s", exc)

        self.console.print("[dim]Saving session...[/dim]")
        try:
            self._archive_current_session()
        except Exception as exc:
            _log.warning("Session archive on exit failed: %s", exc)
        await self._within(5.0, "Closing the session record", self._end_episodic_session())

        if self._mcp_watch_task is not None and not self._mcp_watch_task.done():
            self._mcp_watch_task.cancel()
            await asyncio.wait([self._mcp_watch_task], timeout=5.0)

        await self._within(10.0, "MCP disconnect", self._mcp_registry.disconnect_all())
        await self._disconnect_resources()

        self.console.print("[dim]Stopping background tasks...[/dim]")

        # Background processes (dev servers, watchers) the agent started must
        # not outlive the session: kill their process trees before cancelling
        # the tasks that supervise them.
        try:
            from velune.execution.processes import cleanup_background_jobs

            stopped = cleanup_background_jobs(self._job_registry)
            if stopped:
                _log.info("Stopped %d background process(es) at exit.", stopped)
        except Exception as exc:
            _log.warning("Background process cleanup failed: %s", exc)

        # Two independent task universes exist: BackgroundTaskRegistry.submit()
        # and the module-level track(). Only the former was being cancelled here,
        # so tracked tasks — record_turn writes, the Ollama probe loop, turn event
        # emission — kept running into lifecycle shutdown and wrote to a SQLite
        # pool that had already been closed. Drain both.
        from velune.core.task_registry import cancel_tracked

        try:
            await cancel_tracked(timeout=5.0)
        except Exception as exc:
            _log.warning("Tracked task cancellation failed: %s", exc)

        try:
            task_registry = self.container.get("runtime.task_registry")
            await task_registry.cancel_all(timeout=5.0)
        except Exception as exc:
            _log.warning("Background task cancellation failed: %s", exc)
        self.console.print("[dim]Goodbye.[/dim]")

    def _autosave(self, *, force: bool = False) -> None:
        """Crash-guard the live conversation (throttled to ~5s between writes)."""
        if not self._conversation:
            return
        now = time.monotonic()
        if not force and (now - self._last_autosave) < 5.0:
            return
        self._last_autosave = now
        try:
            workspace = str(self.container.get("runtime.workspace") or "")
            self._session_store.autosave(
                self._conversation,
                session_id=self._session_id,
                workspace=workspace,
                model_id=self.active_model.model_id if self.active_model else "unknown",
                mode=self._mode_manager.current.value,
                total_tokens=self.session_tokens,
            )
        except Exception as exc:  # pragma: no cover - best effort
            _log.debug("Autosave failed (non-fatal): %s", exc)

    def _archive_current_session(self) -> None:
        has_user = any(m.get("role") == "user" for m in self._conversation)
        has_assistant = any(m.get("role") == "assistant" for m in self._conversation)
        if not (has_user and has_assistant):
            return
        workspace = str(self.container.get("runtime.workspace") or "")
        self._session_store.save(
            self._conversation,
            workspace=workspace,
            model_id=self.active_model.model_id if self.active_model else "unknown",
            mode=self._mode_manager.current.value,
            total_tokens=self.session_tokens,
            session_id=self._session_id,
        )
        if self.active_model:
            from velune.models.identity import model_ref

            self._session_store.remember_current(
                workspace, self._session_id, model_ref(self.active_model)
            )
        # Clean exit — drop the crash-guard sidecar so it isn't flagged as orphaned.
        self._session_store.clear_autosave(self._session_id)

    # ------------------------------------------------------------------
    # Slash command dispatch
    # ------------------------------------------------------------------

    async def _handle_slash_command(self, text: str) -> None:
        # Imported here, not at module scope: inline_flow pulls in
        # prompt_toolkit, and this module is kept import-light so `velune
        # --version` and friends stay fast.
        from velune.cli import design
        from velune.cli.inline_flow import FlowCancelled

        parts = text[1:].split(None, 1)
        if not parts:  # a bare "/" (or "/" plus spaces) names no command
            self.console.print("[dim]Type /help to see all commands.[/dim]")
            return
        cmd_name = parts[0].lower()
        args = parts[1] if len(parts) > 1 else ""

        cmd = self._registry.get(cmd_name)
        if cmd is None:
            self.console.print(
                f"[red]Unknown command: /{cmd_name}[/red]  "
                f"[dim]Type /help to see all commands.[/dim]"
            )
            return

        if self._completer is not None:
            self._completer.record_use(cmd.name)

        if "confirm" in cmd.permissions:
            from velune.cli.handlers.confirm import confirm_destructive

            if not await confirm_destructive(self, f"Run /{cmd.name}?", default=False):
                self.console.print("[dim]Cancelled.[/dim]")
                return

        try:
            await cmd.handler(args)
        except SystemExit:
            raise
        except FlowCancelled:
            # Ctrl+C inside an interactive flow (/connect's provider picker or
            # key field). The command is abandoned wherever it had got to and
            # the prompt comes straight back — this is explicitly not an exit,
            # and not an error worth a red panel.
            self.console.print(f"[{design.MUTED}]Cancelled.[/{design.MUTED}]")
            # The press was consumed by the flow, so it never reached the
            # "press Ctrl+C again to exit" window. Clear that window anyway:
            # an earlier stray press must not combine with this one to exit the
            # REPL, when all the user asked for was to back out of /connect.
            self._interrupts.reset_exit_window()
        except Exception as e:
            from velune.cli.rendering.error_panel import (
                render_error,
                render_provider_error,
                render_unexpected_error,
            )
            from velune.core.errors.catalog import VeluneError
            from velune.core.errors.provider import ProviderError

            if isinstance(e, VeluneError):
                self.console.print(render_error(e))
            elif isinstance(e, ProviderError):
                self.console.print(render_provider_error(e))
            else:
                self.console.print(render_unexpected_error(e))
            if ui := getattr(self, "_fullscreen_ui", None):
                ui.repaint()
        finally:
            self._refresh_invalid_keys()

    def _refresh_invalid_keys(self) -> None:
        """Re-read which stored keys the provider has rejected.

        The status bar's "<provider> key invalid — /connect" banner was
        populated once, by the background sweep on REPL entry, and never again
        — so connecting that very provider left the banner up, telling the user
        to go and connect something they had just connected.

        Done here, once per slash command, rather than in `_refresh_status_state`:
        that runs on every render, and this reads the credential store from
        disk. A command is the only thing that can change provider state from
        the foreground, and the background sweep already sets this itself.
        """
        try:
            from velune.providers.keystore import list_invalid_providers

            self._status_state.invalid_keys = tuple(list_invalid_providers())
        except Exception as exc:
            _log.debug("Could not refresh invalid-key status (non-fatal): %s", exc)

    def _build_registry(self) -> SlashCommandRegistry:
        from velune.cli.slash_dispatcher import build_slash_registry

        return build_slash_registry(self)

    # ------------------------------------------------------------------
    # Core helpers (used by handlers and prompt loop)
    # ------------------------------------------------------------------

    def _require(self, key: str, label: str):
        """Return container[key] or print an error and return None."""
        try:
            val = self.container.get(key)
            if val is None:
                raise ValueError
            return val
        except Exception:
            self.console.print(
                f"[red]{label.capitalize()} is unavailable.[/red] "
                f"[dim]→ Run [bold]/doctor[/bold] to diagnose.[/dim]"
            )
            return None

    async def _resolve_active_model_and_provider(
        self,
    ) -> tuple[ModelDescriptor | None, ModelProvider | None]:
        from velune.providers.registry import provider_for

        if self.active_model:
            provider_registry = self.container.get("runtime.provider_registry")
            provider = provider_for(provider_registry, self.active_model)
            return self.active_model, provider

        model_registry = self.container.get("runtime.model_registry")
        models = model_registry.list_all()
        if not models:
            return None, None

        provider_registry = self.container.get("runtime.provider_registry")
        for model in models:
            if not _model_usable(model, provider_registry):
                continue
            provider = provider_for(provider_registry, model)
            if provider:
                self.active_model = model
                return model, provider
        return None, None

    async def _ensure_active_model_usable(self, model: ModelDescriptor, text: str) -> bool:
        """Check a local model before a turn; explain (and keep the prompt) if it is down.

        The catalog's availability is only as fresh as the last scan — the
        REPL does not rescan at startup — so a local model is re-tested here:
        always when it is known to be unavailable, otherwise at most once per
        throttle window (one ``/api/tags`` call and a ``stat``). The typed
        prompt is put back in the composer so nothing is lost while the user
        reconnects the drive or starts the server.
        """
        from velune.models.registry import is_available

        if not model.is_local:
            return True
        try:
            registry = self.container.get("runtime.model_registry")
            model = await registry.recheck(model, force=not is_available(model))
        except Exception as exc:
            _log.debug("Recheck of %s failed: %s", model.model_id, exc)
            return True  # let the turn report the real error
        self.active_model = model
        if is_available(model):
            return True
        from velune.cli.handlers.model_local import print_unavailable

        print_unavailable(
            self,
            model,
            headline=f"{shown_name(model)} is unavailable, so the message was not sent.",
        )
        self._pending_prompt_text = text
        return False

    def _next_fallback_candidate(
        self, tried_provider_ids: set[str], *, local_only: bool = False
    ) -> tuple[ModelDescriptor, ModelProvider] | None:
        """Next configured model/provider not already tried this turn.

        Candidate order follows ``model_registry.list_all()`` (its own
        provider/cost-aware ordering) filtered to providers not yet attempted
        and with a usable adapter (a configured key). Returns None once every
        configured provider has been tried, so the caller surfaces the last
        real error instead of looping forever.

        ``local_only`` keeps a prompt written for a local model on this
        machine: cloud models are skipped, so a failure never sends it to a
        cloud provider without the user choosing that model themselves.
        """
        from velune.providers.registry import provider_for

        try:
            model_registry = self.container.get("runtime.model_registry")
            provider_registry = self.container.get("runtime.provider_registry")
        except Exception:
            return None
        for candidate_model in model_registry.list_all():
            if candidate_model.provider_id in tried_provider_ids:
                continue
            if local_only and not candidate_model.is_local:
                continue
            if not _model_usable(candidate_model, provider_registry):
                continue
            candidate_provider = provider_for(provider_registry, candidate_model)
            if candidate_provider is not None:
                return candidate_model, candidate_provider
        return None

    def _load_project_profile(self):
        workspace = self.container.get("runtime.workspace")
        if not workspace:
            return None
        profile_path = Path(workspace) / ".velune" / "project_profile.json"
        if profile_path.exists():
            try:
                import json

                return json.loads(profile_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        try:
            from velune.repository.project_type import ProjectTypeDetector

            return ProjectTypeDetector().detect(Path(workspace))
        except Exception:
            return None

    def _display_usage(
        self,
        model: ModelDescriptor,
        usage: UsageTally,
    ) -> None:
        """Count a finished turn and print what it used."""
        from velune.cli.session_stats import money

        cost = self._record_usage(model, usage)
        self._stats.replies += 1
        mark = "≈" if usage.estimated else ""
        line = f"{mark}{usage.total_tokens:,} tokens"
        if cost:
            line += f" · {money(cost)}"
        self.console.print(f"[dim]{line}[/dim]")

    def _record_usage(self, model: ModelDescriptor, usage: UsageTally | None) -> float | None:
        """Add *usage* to the session's counters and the usage log; returns its price."""
        if usage is None or not usage.calls:
            return None
        cost = self._stats.record(model, usage)
        self.session_tokens += usage.total_tokens
        self.session_cost += cost or 0.0
        self._record_usage_telemetry(model, usage)
        return cost

    def _record_usage_telemetry(self, model: ModelDescriptor, usage: UsageTally) -> None:
        """Feed the per-turn token counts into the telemetry stores.

        Both stores existed with working schemas and readers — ``/usage`` and
        ``/doctor`` — but nothing ever called their record functions, so both
        reported 0 tokens and $0.00 for the life of the product.

        Best-effort throughout: telemetry must never break a turn.
        """
        if usage.total_tokens <= 0:
            return

        try:
            from velune.telemetry.token_tracker import TokenUsage, current_session

            current_session.add(
                TokenUsage.from_response(
                    provider_id=model.provider_id,
                    model_id=model.model_id,
                    prompt_tokens=usage.input_tokens,
                    completion_tokens=usage.output_tokens,
                )
            )
        except Exception as exc:
            _log.debug("Token tracker update failed (non-fatal): %s", exc)

        try:
            from velune.telemetry.usage_tracker import record_usage

            record_usage(
                session_id=self._episodic_session_id or self._session_id,
                provider_id=model.provider_id,
                model_id=model.model_id,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                latency_ms=usage.seconds * 1000 / usage.calls,
                cache_read_tokens=usage.cached_tokens,
            )
        except Exception as exc:
            _log.debug("Usage tracker update failed (non-fatal): %s", exc)

    async def _emit_turn_events(
        self,
        user_text: str,
        response_text: str,
        model_id: str,
        tokens: int,
        intent: Any | None = None,
        intent_confidence: float | None = None,
        context_report: Any | None = None,
    ) -> None:
        try:
            from velune.events import Event

            sections_present: list[str] = []
            data: dict[str, Any] = {
                "user": user_text[:200],
                "response": response_text[:200],
                "model_id": model_id,
                "tokens": tokens,
            }
            if intent is not None:
                data["intent"] = str(intent)
                data["intent_confidence"] = intent_confidence
            if context_report is not None:
                report_dict = context_report.to_dict()
                data["context_report"] = report_dict
                sections_present = report_dict.get("sections_present", [])
                data["three_brain"] = {
                    "retrieved_context_present": "RETRIEVED_CONTEXT" in sections_present,
                }
                data["repository_brain"] = {
                    "snapshot_present": "REPOSITORY_SNAPSHOT" in sections_present,
                    "drift_present": "ARCHITECTURAL_DRIFT" in sections_present,
                }

            bus = self.container.get("runtime.bus")
            await bus.emit(
                Event(
                    event_type="turn.completed",
                    source="repl",
                    data=data,
                )
            )
        except Exception:
            pass

    async def _start_episodic_session(self) -> None:
        try:
            episodic = self.container.get("runtime.episodic_session_memory")
            workspace = str(self.container.get("runtime.workspace") or "")
            model_id = self.active_model.model_id if self.active_model else "unknown"
            self._episodic_session_id = await episodic.start_session(
                workspace_root=workspace,
                model=model_id,
                mode=self._mode_manager.current.value,
                session_id=self._session_id,
            )
        except Exception as exc:
            _log.debug("Could not start episodic session: %s", exc)

    async def on_warm_complete(self) -> None:
        """Called by `entrypoint.py` once Tier-1 background warm-up finishes.

        `_start_episodic_session()` above already runs once, synchronously,
        near the top of `run()` — but on a fresh launch that happens before
        Tier-1 (which owns `runtime.episodic_session_memory`) has
        necessarily finished bootstrapping in the background, so
        `container.get(...)` raises and the first attempt is swallowed at
        DEBUG level. Every turn recorded afterwards then falls back to a
        session id with no matching row in `sessions`, and
        `EpisodicMemory.record_turn()` fails its `turns.session_id` foreign
        key on every single write for the rest of the process. Retrying here
        — now that Tier-1 is actually up — closes that window instead of
        leaving episodic persistence permanently broken for the session.
        """
        if self._episodic_session_id is None:
            await self._start_episodic_session()

    async def _end_episodic_session(self) -> None:
        if not self._episodic_session_id:
            return
        try:
            episodic = self.container.get("runtime.episodic_session_memory")
            await episodic.end_session(self._episodic_session_id)
        except Exception as exc:
            _log.debug("Could not end episodic session: %s", exc)
        finally:
            self._episodic_session_id = None

    def _record_turn_async(
        self,
        role: str,
        content: str,
        model_id: str,
        workspace_root: str,
        tokens: int | None = None,
        local: bool | None = None,
    ) -> None:
        """Fire-and-forget ``MemoryLifecycleManager.record_turn()`` for one turn.

        Tracked via the background task registry so a slow SQLite/embedding
        write never blocks the prompt loop. *local* marks a turn held with a local model,
        which is never recalled into a cloud model's prompt.
        """
        try:
            manager = self.container.get("runtime.memory_lifecycle")
        except Exception:
            return
        if not manager:
            return

        track(
            asyncio.create_task(
                manager.record_turn(
                    session_id=self._episodic_session_id or "unknown",
                    role=role,
                    content=content,
                    model=model_id,
                    tokens=tokens,
                    workspace_root=workspace_root,
                    local=local,
                ),
                name=f"record_turn_{role}",
            )
        )

    async def _handle_prompt(
        self,
        text: str,
        *,
        model_override: ModelDescriptor | None = None,
        provider_override: ModelProvider | None = None,
    ) -> None:
        """Process a freeform (non-slash-command) user prompt.

        *model_override*/*provider_override* let a caller (``/retry
        <model>``) run this one turn against a specific model without
        touching ``self.active_model`` — a real switch persists via
        ``activate_model()``; this is deliberately a one-turn-only detour.
        """
        # Defense in depth: the main loop already routes on `text.startswith
        # ("/")` before this method is ever called, so this should be
        # unreachable — but that routing lives in one caller, and this is the
        # only gate standing between arbitrary text and a real InferenceRequest.
        # A slash command must never reach the provider as ordinary prompt
        # content, even if some future caller (a retry, a hook, a plugin)
        # invokes this method directly.
        if text.lstrip().startswith("/"):
            _log.warning(
                "Refusing to submit slash-command-shaped text as an LLM prompt: %r",
                text[:80],
            )
            self.console.print(
                "[yellow]That looks like a command, not a message — "
                "it was not sent to the model.[/yellow]"
            )
            return

        if model_override is not None and provider_override is not None:
            model, provider = model_override, provider_override
        else:
            model, provider = await self._resolve_active_model_and_provider()
            if model is not None and not await self._ensure_active_model_usable(model, text):
                return
            if model is not None:
                model = self.active_model or model
        if model is None or provider is None:
            from velune.cli.rendering.error_panel import render_error
            from velune.core.errors.catalog import NoModelsAvailableError

            self.console.print(render_error(NoModelsAvailableError()))
            self.console.print("[dim]→ Run [bold]/connect[/bold] to configure a model.[/dim]")
            return

        prepared = await self._prepare_prompt(text)
        if prepared is None:
            return
        text = prepared

        # Near the context limit: summarize older messages before this turn is
        # assembled. Failures are swallowed inside; the turn always proceeds.
        from velune.cli.handlers.compact import maybe_auto_compact
        from velune.cli.handlers.tool_chat import sync_context_window

        await sync_context_window(self, model, provider)
        await maybe_auto_compact(self, model, provider)

        # Plan mode: tell the model whether this message starts a plan,
        # revises the waiting plan, or approves it for execution.
        from velune.cli.handlers import plan_flow

        self._turn_outcome = None
        plan_flow.drop_stale_instructions(self._conversation)
        try:
            plan_instruction = plan_flow.before_turn(self, text)
            if plan_instruction:
                # One-turn instruction: removed again after the turn so a stale
                # "revise"/"execute" directive never leaks into later turns.
                self._conversation.append({"role": "system", "content": plan_instruction})
            await self._run_turn(text, model, provider)
        finally:
            # Also after Ctrl+C or an error: an approved plan never stays unlocked.
            plan_flow.drop_stale_instructions(self._conversation)
            plan_flow.end_turn(self)

        if await plan_flow.offer_choices(self):
            await self._handle_prompt(
                "approve", model_override=model_override, provider_override=provider_override
            )

    async def _run_turn(self, text: str, model: ModelDescriptor, provider: ModelProvider) -> None:
        """Send one accepted prompt to the model, then record and show the outcome."""
        from velune.cli.handlers import plan_flow
        from velune.cli.handlers.tool_chat import tool_definition_tokens
        from velune.core.types.inference import InferenceRequest

        self._conversation.append({"role": "user", "content": text})

        # The accepted prompt is the newest turn: clear the previous turn's journal now, before
        # any fallible work (context assembly, provider setup). If one of those raises, the
        # main loop carries on and /rewind must not reach back to an older turn. A turn that
        # runs the tool loop replaces this with its own journal (run_tool_chat).
        self._last_turn_journal = None

        mode_config = self._mode_manager.config

        # Canonical context assembly: ContextAssembler (priority ordering,
        # trust-based trimming, budget enforcement) fed by IntentClassifier,
        # ThreeBrainCoordinator, and the cached Repository Brain snapshot —
        # replaces the old ad-hoc compress/retrieve/fit_messages sequence.
        from velune.cli.handlers.prompt_context import build_turn_context
        from velune.context.budget import ContextBudget

        tool_tokens = tool_definition_tokens(self, model, provider)
        effective_messages, context_report, intent, intent_confidence = await build_turn_context(
            self, text, model, reserved_tokens=tool_tokens
        )

        budget = ContextBudget.for_chat(
            self._mode_manager.current,
            model.context_length,
            reserved_tokens=tool_tokens,
            local=bool(model.is_local),
        )

        request = InferenceRequest(
            model_id=model.model_id,
            messages=effective_messages,
            temperature=mode_config.temperature,
            max_tokens=budget.output_reservation,
        )

        turn_workspace = str(self.container.get("runtime.workspace") or "")
        self._record_turn_async(
            role="user",
            content=text,
            model_id=model.model_id,
            workspace_root=turn_workspace,
            local=bool(model.is_local),
        )

        answered = await self._run_with_fallback(model, provider, request, intent_confidence)
        if answered is None:
            return  # interrupted; already reported and recorded
        model, assistant_text, usage = answered
        assistant_text = await self._apply_display_hook(assistant_text)

        self._conversation.append({"role": "assistant", "content": assistant_text})
        try:
            plan_flow.after_turn(self, assistant_text, self._turn_outcome)
        except Exception as exc:
            _log.debug("plan flow after-turn failed (non-fatal): %s", exc)
        plan_flow.drop_stale_instructions(self._conversation)
        self._autosave()
        effective_tokens = usage.total_tokens
        self._display_usage(model, usage)
        self._record_turn_async(
            role="assistant",
            content=assistant_text,
            model_id=model.model_id,
            workspace_root=turn_workspace,
            tokens=effective_tokens,
            local=bool(model.is_local),
        )
        from velune.core.task_registry import track

        track(
            asyncio.create_task(
                self._emit_turn_events(
                    text,
                    assistant_text,
                    model.model_id,
                    effective_tokens,
                    intent=intent,
                    intent_confidence=intent_confidence,
                    context_report=context_report,
                ),
                name="emit_turn_events",
            )
        )

    async def _prepare_prompt(self, text: str) -> str | None:
        """Resolve @file mentions and run the prompt hooks. None means a hook blocked it."""
        try:
            from velune.context.mentions import build_mention_context, parse_mentions

            workspace = Path(self.container.get("runtime.workspace") or ".")
            cleaned_text, mentioned_files, _unresolved = parse_mentions(text, workspace)
            if mentioned_files:
                text = cleaned_text
                mention_context = build_mention_context(mentioned_files)
                if mention_context:
                    self._conversation.append({"role": "system", "content": mention_context})

            _hook_pre = await self._hook_dispatcher.dispatch_user_prompt(
                user_prompt=text,
                session_id=self._episodic_session_id or self._hook_dispatcher.session_id,
            )
            if _hook_pre.transformed_prompt:
                text = _hook_pre.transformed_prompt
            if _hook_pre.system_message:
                self._conversation.append({"role": "system", "content": _hook_pre.system_message})
            if _hook_pre.blocked:
                if _hook_pre.block_reason:
                    self.console.print(
                        f"[yellow]Prompt blocked by hook:[/yellow] {_hook_pre.block_reason}"
                    )
                return None
        except Exception as exc:
            _log.debug("Mention resolution error (non-fatal): %s", exc)
        return text

    async def _run_with_fallback(
        self,
        model: ModelDescriptor,
        provider: ModelProvider,
        request: Any,
        intent_confidence: Any,
    ) -> tuple[ModelDescriptor, str, Any] | None:
        """Answer the turn, moving to another provider when that is safe.

        Returns the model that answered, its text and usage, or None when interrupted.
        """
        # Native tool loop first (models that support function calling can act
        # on the workspace); returns None when unsupported/disabled, in which
        # case the legacy streaming path below is used unchanged.
        #
        # Wrapped in a fallback loop: a provider/connectivity failure (not a
        # "this model can't do tools" rejection — see TurnProviderError) on a
        # turn that hasn't executed any tool yet is safe to silently retry
        # against the next configured provider, rather than surfacing a raw
        # error to the user for an outage they had no part in. Once a tool has
        # run, side effects are already real, so that case still surfaces as
        # a hard error instead of risking a silent replay elsewhere.
        from velune.cli.handlers.tool_chat import TurnProviderError
        from velune.core.errors.provider import (
            ModelNotFoundError,
            ProviderAuthenticationError,
            ProviderConnectionError,
            ProviderTimeoutError,
            RateLimitError,
        )

        tried_provider_ids = {provider.provider_id}
        # Decided once, from the model the user picked: a local turn stays local
        # for every fallback step, not just the first.
        local_only = bool(model.is_local)
        while True:
            try:
                reply = await self._answer_once(model, provider, request, intent_confidence)
                return None if reply is None else (model, *reply)
            except (
                TurnProviderError,
                ProviderConnectionError,
                ProviderAuthenticationError,
                RateLimitError,
                ModelNotFoundError,
                ProviderTimeoutError,
            ) as exc:
                # The legacy StreamRenderer path never executes tools, so a
                # bare provider exception from it is always safe to retry
                # elsewhere; TurnProviderError carries that verdict explicitly
                # for the tool-loop path, where it isn't always true. A raw
                # ModelNotFoundError (404) or ProviderTimeoutError (no
                # response within budget) reaching here directly, rather than
                # wrapped in TurnProviderError, means it came from the legacy
                # path too, so it is likewise always safe to retry elsewhere.
                safe = exc.safe_to_retry_elsewhere if isinstance(exc, TurnProviderError) else True
                original = exc.original if isinstance(exc, TurnProviderError) else exc
                self._stats.failed_requests += 1
                if isinstance(exc, TurnProviderError):
                    self._record_usage(model, exc.usage)
                if not safe:
                    raise original
                fallback = self._next_fallback_candidate(tried_provider_ids, local_only=local_only)
                if fallback is None:
                    raise original
                model, provider = fallback
                tried_provider_ids.add(provider.provider_id)
                request = request.model_copy(update={"model_id": model.model_id})
                self.console.print(
                    f"[dim]{original}[/dim]\n"
                    f"[yellow]Falling back to {model.model_id} "
                    f"({model.provider_id})...[/yellow]"
                )
            except Exception:
                self._stats.failed_requests += 1
                raise

    async def _answer_once(
        self,
        model: ModelDescriptor,
        provider: ModelProvider,
        request: Any,
        intent_confidence: Any,
    ) -> tuple[str, Any] | None:
        """One attempt with one model: the tool loop, or a plain reply when it has no tools."""
        from velune.cli.handlers.tool_chat import run_tool_chat

        loop_result = await run_tool_chat(
            self, model, provider, request, intent_confidence=intent_confidence
        )
        if loop_result is not None:
            return self._finish_tool_turn(model, loop_result)
        return await self._stream_reply(model, provider, request)

    def _finish_tool_turn(self, model: ModelDescriptor, loop_result: Any) -> tuple[str, Any] | None:
        """Record what the tool loop did. Returns (text, usage), or None when interrupted."""
        self._turn_outcome = loop_result
        if loop_result.stop_reason == "interrupted":
            self._record_usage(model, loop_result.usage)
            self._stats.interrupted += 1
            self.console.print()
            self._print_interrupted_frame()
            # Tools that already ran changed the workspace. Keep the user
            # turn and the record of those side effects; only a turn that
            # did nothing at all is safe to erase.
            if loop_result.invocations:
                from velune.orchestration.tool_loop import format_tool_activity

                activity = format_tool_activity(loop_result.invocations)
                if activity:
                    self._conversation.append(
                        {
                            "role": "tool",
                            "content": activity + "\n[turn interrupted by user]",
                        }
                    )
                self._autosave(force=True)
            elif self._conversation and self._conversation[-1].get("role") == "user":
                self._conversation.pop()
            return None
        assistant_text = loop_result.content

        # Persist what the tools actually did. Previously only the final
        # assistant text survived the turn, so on the next prompt the model
        # had no record that it had read a file or run a command — and read
        # the same files again, every turn.
        if loop_result.invocations:
            from velune.orchestration.tool_loop import format_tool_activity

            activity = format_tool_activity(loop_result.invocations)
            if activity:
                self._conversation.append({"role": "tool", "content": activity})

        from velune.orchestration.progress import TurnProgress

        progress = TurnProgress.from_calls(loop_result.invocations)
        if loop_result.stop_reason == "max_turns" and not assistant_text.strip():
            summary = progress.summary() or f"{len(loop_result.invocations)} tool calls recorded"
            assistant_text = (
                f"[Velune] Reached the tool turn limit. Partial work only. {summary}. "
                "Review the last results before continuing."
            )
            self.console.print(assistant_text, style="yellow", markup=False)
        elif progress.unfinished():
            warning = f"[Velune] {progress.unfinished()}."
            self.console.print(warning, style="yellow", markup=False)
            assistant_text = f"{assistant_text.rstrip()}\n\n{warning}".strip()
        elif not assistant_text.strip():
            # A turn can legitimately finish with no text at all —
            # e.g. the provider's last turn was tool-calls only,
            # with no accompanying explanation. Silently recording
            # an empty assistant turn is confusing both in the
            # transcript and in token accounting (0 tokens looks
            # identical to "still running"); say so explicitly.
            assistant_text = "[Velune] The model finished this turn without returning any text." + (
                " See the tool activity above." if loop_result.invocations else ""
            )
        return assistant_text, loop_result.usage

    async def _stream_reply(
        self, model: ModelDescriptor, provider: ModelProvider, request: Any
    ) -> tuple[str, Any] | None:
        """Stream a reply without tools. Returns (text, usage), or None when interrupted."""
        render = await self._stream_renderer.render(provider, request)
        full_content = render.full_content
        usage = render.usage
        interrupted = render.interrupted

        if interrupted:
            self._record_usage(model, usage)
            self._stats.interrupted += 1
            self.console.print()
            self._print_interrupted_frame()
            partial = "".join(full_content)
            if partial.strip():
                self._conversation.append(
                    {
                        "role": "assistant",
                        "content": partial + "\n\n[response interrupted]",
                    }
                )
            else:
                if self._conversation and self._conversation[-1].get("role") == "user":
                    self._conversation.pop()
            return None

        return "".join(full_content), usage

    async def _apply_display_hook(self, assistant_text: str) -> str:
        """Let a MessageDisplay hook change the reply before it is stored."""
        try:
            _hook_msg = await self._hook_dispatcher.dispatch_message_display(
                message=assistant_text,
                role="assistant",
                session_id=self._episodic_session_id or self._hook_dispatcher.session_id,
            )
            if _hook_msg.transformed_message:
                assistant_text = _hook_msg.transformed_message
            if _hook_msg.system_message:
                self.console.print(f"[dim]{_hook_msg.system_message}[/dim]")
        except Exception as exc:
            _log.debug("MessageDisplay hook error (non-fatal): %s", exc)
        return assistant_text

    # ------------------------------------------------------------------
    # Thin _cmd_* delegation stubs — all logic lives in handlers/
    # ------------------------------------------------------------------

    async def _cmd_help(self, args: str) -> None:
        from velune.cli.handlers.session import cmd_help

        await cmd_help(self, args)

    async def _cmd_exit(self, args: str) -> None:
        from velune.cli.handlers.session import cmd_exit

        await cmd_exit(self, args)

    async def _cmd_clear(self, args: str) -> None:
        from velune.cli.handlers.session import cmd_clear

        await cmd_clear(self, args)

    async def _cmd_new(self, args: str) -> None:
        from velune.cli.handlers.session import cmd_new

        await cmd_new(self, args)

    async def _cmd_fork(self, args: str) -> None:
        from velune.cli.handlers.session import cmd_fork

        await cmd_fork(self, args)

    async def _cmd_history(self, args: str) -> None:
        from velune.cli.handlers.session import cmd_history

        await cmd_history(self, args)

    async def _cmd_stats(self, args: str) -> None:
        from velune.cli.handlers.session import cmd_stats

        await cmd_stats(self, args)

    async def _cmd_rig(self, args: str) -> None:
        from velune.cli.handlers.rig import cmd_rig

        await cmd_rig(self, args)

    async def _cmd_config(self, args: str) -> None:
        from velune.cli.handlers.settings import cmd_config

        await cmd_config(self, args)

    async def _cmd_hooks(self, args: str) -> None:
        from velune.cli.handlers.settings import cmd_hooks

        await cmd_hooks(self, args)

    async def _cmd_manual(self, args: str) -> None:
        from velune.cli.handlers.execution_mode import cmd_set_mode
        from velune.permissions import ExecutionMode

        await cmd_set_mode(self, ExecutionMode.MANUAL, args)

    async def _cmd_plan(self, args: str) -> None:
        from velune.cli.handlers.execution_mode import cmd_set_mode
        from velune.permissions import ExecutionMode

        if args.split()[:1] in (["--status"], ["--resume"]):
            from velune.cli.handlers.plan_checkpoint import handle_command
            from velune.cli.handlers.plan_flow import plan_manager

            handle_command(self, plan_manager(self), args)
            return
        await cmd_set_mode(self, ExecutionMode.PLAN, args)

    async def _cmd_auto(self, args: str) -> None:
        from velune.cli.handlers.execution_mode import cmd_set_mode
        from velune.permissions import ExecutionMode

        await cmd_set_mode(self, ExecutionMode.AUTO, args)

    async def _cmd_doctor(self, args: str) -> None:
        from velune.cli.handlers.settings import cmd_doctor

        await cmd_doctor(self, args)

    async def _cmd_trace(self, args: str) -> None:
        from velune.cli.handlers.trace import cmd_trace

        await cmd_trace(self, args)

    async def _cmd_backup(self, args: str) -> None:
        from velune.cli.handlers.recovery import cmd_backup

        await cmd_backup(self, args)

    async def _cmd_restore(self, args: str) -> None:
        from velune.cli.handlers.recovery import cmd_restore

        await cmd_restore(self, args)

    async def _cmd_recover(self, args: str) -> None:
        from velune.cli.handlers.recovery import cmd_recover

        await cmd_recover(self, args)

    def _notify_orphaned_autosaves(self) -> None:
        """On startup, hint that an unsaved/crashed session can be recovered."""
        try:
            workspace = self.container.get("runtime.workspace")
            orphans = self._session_store.list_orphaned_autosaves(workspace=workspace)
        except Exception:
            return
        if not orphans:
            return
        from velune.cli import design

        n = len(orphans)
        self.console.print(
            f"[{design.WARN}]Recovered crash guard:[/{design.WARN}] "
            f"{n} unsaved session{'s' if n > 1 else ''} found — "
            f"run [bold]/recover[/bold] to restore."
        )

    async def _cmd_sandbox(self, args: str) -> None:
        from velune.cli.handlers.settings import cmd_sandbox

        await cmd_sandbox(self, args)

    async def _cmd_model(self, args: str) -> None:
        from velune.cli.handlers.model import cmd_model

        await cmd_model(self, args)

    async def _cmd_pull(self, args: str) -> None:
        from velune.cli.handlers.model import cmd_pull

        await cmd_pull(self, args)

    async def _cmd_delete(self, args: str) -> None:
        from velune.cli.handlers.model import cmd_delete

        await cmd_delete(self, args)

    async def _cmd_cognition(self, args: str) -> None:
        from velune.cli.handlers.cognition import cmd_cognition

        await cmd_cognition(self, args)

    async def _cmd_jobs(self, args: str) -> None:
        from velune.cli.handlers.council import cmd_jobs

        await cmd_jobs(self, args)

    async def _cmd_dashboard(self, args: str) -> None:
        from velune.cli.handlers.council import cmd_dashboard

        await cmd_dashboard(self, args)

    async def _cmd_session(self, args: str) -> None:
        from velune.cli.handlers.session_mgmt import cmd_session

        await cmd_session(self, args)

    async def _cmd_project(self, args: str) -> None:
        from velune.cli.handlers.workspace import cmd_project

        await cmd_project(self, args)

    async def _cmd_memory(self, args: str) -> None:
        from velune.cli.handlers.memory import cmd_memory

        await cmd_memory(self, args)

    async def _cmd_review(self, args: str) -> None:
        from velune.cli.handlers.review import cmd_review

        await cmd_review(self, args)

    async def _cmd_websearch(self, args: str) -> None:
        from velune.cli.handlers.web import cmd_websearch

        await cmd_websearch(self, args)

    async def _cmd_vim(self, args: str) -> None:
        from velune.cli.handlers.shell import cmd_vim

        await cmd_vim(self, args)

    async def _cmd_todos(self, args: str) -> None:
        from velune.cli.handlers.memory import cmd_todos

        await cmd_todos(self, args)

    async def _cmd_compact(self, args: str) -> None:
        from velune.cli.handlers.compact import cmd_compact

        await cmd_compact(self, args)

    async def _cmd_init(self, args: str) -> None:
        from velune.cli.handlers.instructions import cmd_init

        await cmd_init(self, args)

    async def _cmd_context(self, args: str) -> None:
        from velune.cli.handlers.memory import cmd_context

        await cmd_context(self, args)

    async def _cmd_mode(self, args: str) -> None:
        from velune.cli.handlers.mode import cmd_mode

        await cmd_mode(self, args)

    async def _cmd_skills(self, args: str) -> None:
        from velune.cli.handlers.skills import cmd_skills

        await cmd_skills(self, args)

    async def _cmd_diff(self, args: str) -> None:
        from velune.cli.handlers.git import cmd_diff

        await cmd_diff(self, args)

    async def _cmd_rewind(self, args: str) -> None:
        from velune.cli.handlers.git import cmd_rewind

        await cmd_rewind(self, args)

    async def _cmd_retry(self, args: str) -> None:
        from velune.cli.handlers.retry import cmd_retry

        await cmd_retry(self, args)

    async def _cmd_theme(self, args: str) -> None:
        from velune.cli.handlers.settings import cmd_theme

        await cmd_theme(self, args)

    async def _cmd_crashreports(self, args: str) -> None:
        from velune.cli.handlers.settings import cmd_crashreports

        await cmd_crashreports(self, args)

    async def _cmd_push(self, args: str) -> None:
        from velune.cli.handlers.git import cmd_push

        await cmd_push(self, args)

    async def _cmd_pr(self, args: str) -> None:
        from velune.cli.handlers.git import cmd_pr

        await cmd_pr(self, args)

    async def _cmd_issue(self, args: str) -> None:
        from velune.cli.handlers.git import cmd_issue

        await cmd_issue(self, args)

    async def _cmd_mcp(self, args: str) -> None:
        from velune.cli.handlers.mcp import cmd_mcp

        await cmd_mcp(self, args)

    async def _cmd_plugin(self, args: str) -> None:
        from velune.cli.handlers.plugins import cmd_plugin

        await cmd_plugin(self, args)

    def _build_resource_manager(self, workspace_path):
        """Construct the ResourceManager with config, workspace, and the session gate.

        Isolated in a try/except so a resources-config problem can never block
        the REPL from starting — a bare manager (all connectors, fail-closed
        approver) is always a safe fallback.
        """
        from velune.resources.manager import build_default_manager

        resources_cfg: dict = {}
        try:
            config = self.container.get("runtime.config")
            if config is not None and hasattr(config, "resources"):
                resources_cfg = config.resources.model_dump()
        except Exception as exc:
            _log.debug("Could not load resources config (using defaults): %s", exc)

        manager = build_default_manager(
            config=resources_cfg,
            workspace=Path(workspace_path) if workspace_path else None,
        )
        try:
            from velune.cli.handlers.resources import make_resource_context_factory

            # Resource actions are authorized by the session's PermissionGate
            # (execution mode, grants, audit) — not by a separate approver.
            manager.set_context_factory(make_resource_context_factory(self))
        except Exception as exc:
            # Without the factory the manager falls back to its fail-closed
            # read-only approver: nothing that changes state can run.
            _log.debug("Could not install the resource permission context: %s", exc)
        return manager

    async def _cmd_resource(self, args: str) -> None:
        from velune.cli.handlers.resources import cmd_resource

        await cmd_resource(self, args)

    def _stop_foreground(self) -> bool:
        stopped = self._interrupts.cancel_foreground()
        self._interrupts.reset_exit_window()
        return stopped

    async def _cmd_stop(self, args: str) -> None:
        if args.strip():
            self.console.print(
                "Use /stop for current work or /tasks cancel <id> for a background job."
            )
        elif not self._stop_foreground():
            self.console.print("No foreground task is running.")

    async def _cmd_disconnect(self, args: str) -> None:
        from velune.cli.handlers.providers import cmd_disconnect

        await cmd_disconnect(self, args)

    async def _cmd_login(self, args: str) -> None:
        from velune.cli.handlers.providers import cmd_login

        await cmd_login(self, args)

    # Backwards-compat aliases used by the old private API in tests/tools

    def _register_plugin_commands(self, plugins) -> None:
        from velune.cli.handlers.plugins import register_plugin_commands

        register_plugin_commands(self, plugins)
