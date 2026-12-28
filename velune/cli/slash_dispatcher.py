"""Slash-command registry factory.

Extracted from ``VeluneREPL._build_registry`` so that the command table lives
in one dedicated module rather than adding bulk to the 4,000-line REPL file.

Usage::

    from velune.cli.slash_dispatcher import build_slash_registry
    registry = build_slash_registry(repl_instance)
"""

from __future__ import annotations

import logging
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from velune.cli.handlers import shortcuts
from velune.cli.slash_commands import SlashCommand, SlashCommandRegistry, Subcommand

if TYPE_CHECKING:
    from velune.cli.repl import VeluneREPL

_log = logging.getLogger("velune.cli.slash_dispatcher")


# Canonical category for every built-in slash command, co-located with the
# registrations below. Applied onto each command's ``category`` field so /help
# and the completer share one source of truth. A test asserts every registered
# command name appears here (no silent "General" fallback for built-ins).
_BUILTIN_CATEGORIES: dict[str, str] = {
    "permissions": "Execution",
    "effort": "AI",
    "agents": "AI",
    "resume": "System",
    "rename": "System",
    "export": "System",
    "copy": "System",
    # Execution modes — who may change what
    "manual": "Execution",
    "plan": "Execution",
    "auto": "Execution",
    # AI
    "skills": "AI",
    "tasks": "AI",
    "status": "AI",
    "mode": "AI",
    "retry": "AI",
    # Providers
    "connect": "Providers",
    "disconnect": "Providers",
    "stop": "Execution",
    # Models
    "model": "Models",
    "pull": "Models",
    "delete": "Models",
    # Projects
    "project": "Projects",
    "index": "Projects",
    # Memory
    "memory": "Memory",
    "context": "Memory",
    "init": "Memory",
    "compact": "Memory",
    "todos": "Memory",
    # Tools
    "plugin": "Tools",
    "hooks": "Tools",
    # MCP
    "mcp": "MCP",
    # Resources
    "resource": "Resources",
    # Git
    "diff": "Git",
    "rewind": "Git",
    "review": "Git",
    "push": "Git",
    "pr": "Git",
    "issue": "Git",
    "sandbox": "Git",
    # Settings
    "config": "Settings",
    "theme": "Settings",
    "vim": "Settings",
    "websearch": "Settings",
    "crashreports": "Settings",
    # System
    "help": "System",
    "exit": "System",
    "clear": "System",
    "new": "System",
    "fork": "System",
    "history": "System",
    "usage": "System",
    "rig": "System",
    "session": "System",
    "doctor": "System",
    "trace": "System",
    "backup": "System",
    "restore": "System",
    "recover": "System",
}


_S = Subcommand

# Discoverable subcommands per built-in, shown as rows in the command palette so a new
# user can find e.g. "/connect ollama" without knowing it exists. Applied onto each command
# in build_slash_registry. A test keeps these in step with each command's ``usage`` string.
_BUILTIN_SUBCOMMANDS: dict[str, tuple[Subcommand, ...]] = {
    "plan": (
        _S("--status", "List saved plans and unresolved checks"),
        _S("--resume", "Reopen a waiting plan for review", args_hint="[name]"),
    ),
    "permissions": (
        _S("manual", "Ask before making changes"),
        _S("plan", "Plan before making changes"),
        _S("auto", "Allow changes automatically, retaining high-risk checks"),
        _S("sandbox", "Inspect the active sandbox"),
        _S("status", "Show current permissions"),
    ),
    "effort": (
        _S("fast", "Prioritize speed"),
        _S("normal", "Use balanced settings"),
        _S("max", "Use deeper context"),
        _S("status", "Show current settings"),
    ),
    "crashreports": (
        _S("on", "Enable crash reporting"),
        _S("off", "Disable crash reporting"),
    ),
    "copy": (_S("code", "Copy the last fenced code block"),),
    "doctor": (
        _S("hardware", "Inspect CPU, GPU and memory"),
        _S("trace", "Inspect recent trace events"),
    ),
    "config": (
        _S("vim", "Inspect Vim editing or set on/off"),
        _S("websearch", "Inspect or configure web search"),
        _S("crashreports", "Set crash reporting", args_hint="<on|off>"),
    ),
    "disconnect": (
        _S("ollama", "Disconnect Ollama and keep model files"),
        _S("cloud", "Disconnect a cloud provider", args_hint="<provider-id>"),
        _S("mcp", "Disconnect an MCP server", args_hint="<name>"),
        _S("resource", "Disconnect a local resource", args_hint="<id>"),
        _S("<provider>", "Disconnect another provider", args_hint="<provider-id>"),
    ),
    "connect": (
        _S(
            "ollama",
            "Local models: find Ollama models here or on an external drive",
            search_terms=("local model", "gguf", "ssd", "external drive", "usb", "drive", "folder"),
        ),
        _S(
            "lmstudio",
            "Local models: connect LM Studio's running server",
            search_terms=("local model", "lm studio", "gguf"),
        ),
        _S(
            "llamacpp",
            "Local models: connect a llama.cpp server",
            search_terms=("local model", "llama.cpp", "gguf"),
        ),
        _S(
            "openai-compat",
            "Local models: any OpenAI-compatible server (vLLM, LocalAI)",
            search_terms=("local model", "vllm", "localai", "self-hosted"),
        ),
        _S(
            "velune-engine",
            "Local models: large mixture-of-experts models on a small GPU",
            search_terms=("local model", "moe", "mixture of experts", "low vram"),
        ),
        _S(
            "<provider>",
            "Cloud: paste an API key (anthropic, openai, google, groq, ...)",
            args_hint="<provider-id>",
            search_terms=("api key", "anthropic", "openai", "gemini", "claude", "cloud"),
        ),
    ),
    "model": (
        _S("use", "Switch to a model by id", args_hint="<model-id>"),
        _S("list", "List every model you can use"),
        _S("status", "Show the active model and whether it is ready"),
        _S("remove", "Remove a model from the list", args_hint="<model-id>"),
        _S("pull", "Download an Ollama model", args_hint="<id>"),
        _S("delete", "Delete installed Ollama files", args_hint="<id>"),
    ),
    "session": (
        _S("list", "List saved sessions"),
        _S("resume", "Resume a session", args_hint="<id>"),
        _S("summary", "Summarize a session", args_hint="<id>"),
        _S("save", "Save this session"),
        _S("export", "Export this session to a file"),
        _S("import", "Import a session from a file", args_hint="<path>"),
        _S("rename", "Rename a session", args_hint="<id> <title>"),
        _S("search", "Search past sessions", args_hint="<query>"),
    ),
    "mcp": (
        _S("servers", "List MCP servers"),
        _S("tools", "List tools the servers provide"),
        _S("resources", "List resources the servers provide"),
        _S("connect", "Connect to a server", args_hint="<name>"),
        _S("disconnect", "Disconnect a server", args_hint="<name>"),
        _S("refresh", "Reload a server's tools", args_hint="<name>"),
        _S("catalog", "Browse available MCP presets"),
        _S("search", "Find MCP presets", args_hint="[text]"),
        _S("list", "List configured MCP servers"),
        _S("add", "Set up a preset", args_hint="<name>"),
        _S("login", "Renew a preset login", args_hint="<name>"),
        _S("test", "Check a server connection", args_hint="<name>"),
        _S("doctor", "Check enabled MCP servers"),
        _S("enable", "Enable a server", args_hint="<name>"),
        _S("disable", "Disable a server", args_hint="<name>"),
        _S("restrict", "Limit the tools available from a preset", args_hint="<name> <tools>"),
        _S("remove", "Remove a preset and its stored login", args_hint="<name>"),
    ),
    "resource": (
        _S("list", "List known local resources"),
        _S("discover", "Look for Docker, databases, Postman and more on this machine"),
        _S("configure", "Save credentials for a resource", args_hint="<id>"),
        _S("connect", "Connect a resource", args_hint="<id>"),
        _S("disconnect", "Disconnect a resource", args_hint="<id>"),
        _S("status", "Show connected resources"),
        _S("info", "Show what a resource can do", args_hint="<id>"),
    ),
    "index": (
        _S("init", "Index this workspace (standard depth)"),
        _S("quick", "Fast, shallow index"),
        _S("standard", "Balanced index"),
        _S("deep", "Thorough index (slowest)"),
        _S("status", "Show indexing progress"),
        _S("cancel", "Stop indexing"),
        _S("rebuild", "Re-index everything from scratch"),
    ),
    "project": (
        _S("open", "Open a project folder", args_hint="<path>"),
        _S("close", "Close the current project"),
        _S("status", "Show the current project"),
        _S("list", "List known projects"),
        _S("add", "Remember a project folder", args_hint="<path>"),
        _S("index", "Build or inspect the project index"),
    ),
    "memory": (
        _S("add", "Remember something", args_hint="<text>"),
        _S("search", "Search memories and past sessions", args_hint="<words>"),
        _S("show", "Show one memory in full", args_hint="<id>"),
        _S("edit", "Change, pin or move a memory", args_hint="<id>"),
        _S(
            "forget",
            "Delete a memory or recorded history (asks first)",
            args_hint="<id>|session|auto|history",
            search_terms=("delete memory", "clear history", "erase"),
        ),
        _S("auto", "Whether the model may save memories itself", args_hint="on|off"),
        _S("status", "Show what is stored and what is off"),
    ),
    "theme": (
        _S("colorblind", "Colorblind-safe colours", args_hint="on|off"),
        _S("motion", "Animated spinners", args_hint="on|off"),
    ),
    "plugin": (
        _S("list", "List plugins"),
        _S("enable", "Enable a plugin", args_hint="<name>"),
        _S("disable", "Disable a plugin", args_hint="<name>"),
        _S("reload", "Reload plugins"),
        _S("show", "Show a plugin's details", args_hint="<name>"),
    ),
    "mode": (
        _S("manual", "Ask before every change"),
        _S("plan", "Write a plan first; run it after approval"),
        _S("auto", "Change the workspace without asking"),
        _S("fast", "Smaller model, less context: quicker answers"),
        _S("max", "Largest model, full context"),
        _S("normal", "Balanced default"),
        _S("status", "Show the current modes"),
    ),
    "websearch": (
        _S("on", "Turn web search on (DuckDuckGo unless you picked another)"),
        _S("off", "Turn web search off"),
        _S("status", "Show whether web search is on"),
        _S("duckduckgo", "Use DuckDuckGo (no key)"),
        _S("mdn", "Search MDN Web Docs (no key)"),
        _S("brave", "Use Brave Search (needs BRAVE_API_KEY)"),
        _S("searxng", "Use your own SearXNG server"),
    ),
    "vim": (
        _S("on", "Use vi key bindings"),
        _S("off", "Back to the default bindings"),
        _S("status", "Show whether vim mode is on"),
    ),
    "review": (
        _S("--bg", "Run the review as a background job"),
        _S("<branch>", "Changes on this branch since another (e.g. main)", args_hint="<branch>"),
        _S("<A..B>", "A commit range, e.g. HEAD~3..HEAD", args_hint="<range>"),
        _S("<path>", "Uncommitted changes in a file or folder", args_hint="<path>"),
    ),
    "init": (_S("--force", "Replace an existing VELUNE.md with a fresh draft"),),
    # create, view and delete work with nothing after them (they open a box or a picker), so
    # they have no args_hint: Enter in the palette runs them at once.
    "skills": (
        _S(
            "create",
            "Add a skill: paste its contents or give a file path",
            search_terms=("add skill", "new skill", "import skill"),
        ),
        _S("view", "Show one skill or permission profile"),
        _S("delete", "Delete one of your skills (asks first)", search_terms=("remove skill",)),
        _S("use", "Run a skill's team on a task", args_hint="<name> <task>"),
        _S("git", "Push, create a PR or read an issue", args_hint="<push|pr|issue>"),
    ),
    "tasks": (
        _S("task", "Only task jobs"),
        _S("cognition", "Only indexing jobs"),
        _S("shell", "Only shell jobs"),
        _S("cancel", "Cancel a job", args_hint="<id>"),
        _S("todos", "Show the current checklist"),
    ),
}


def build_slash_registry(repl: VeluneREPL) -> SlashCommandRegistry:
    """Build and return the full SlashCommandRegistry bound to *repl*'s handlers.

    All ``_cmd_*`` methods remain on the REPL instance; this function merely
    registers them into the registry so the REPL class stays focused on
    execution logic rather than command-table book-keeping.
    """
    registry = SlashCommandRegistry()

    registry.register(
        SlashCommand(
            name="permissions",
            aliases=[],
            description="View permissions, change execution mode or inspect the sandbox",
            usage="/permissions [manual|plan|auto|sandbox|status]",
            handler=partial(shortcuts.permissions, repl),
        )
    )
    registry.register(
        SlashCommand(
            name="effort",
            aliases=[],
            description="Choose speed and context depth without changing permissions",
            usage="/effort [fast|normal|max|status]",
            handler=partial(shortcuts.effort, repl),
        )
    )
    registry.register(
        SlashCommand(
            name="agents",
            aliases=[],
            description="Inspect agent teams and their execution order",
            usage="/agents [skill]",
            handler=partial(shortcuts.agents, repl),
        )
    )
    registry.register(
        SlashCommand(
            name="resume",
            aliases=[],
            description="Pick a saved session or resume one by ID",
            usage="/resume [id]",
            handler=partial(shortcuts.resume, repl),
        )
    )
    registry.register(
        SlashCommand(
            name="rename",
            aliases=[],
            description="Rename the current conversation",
            usage="/rename <title>",
            handler=partial(shortcuts.rename, repl),
        )
    )
    registry.register(
        SlashCommand(
            name="export",
            aliases=[],
            description="Export the current or a saved session to Markdown",
            usage="/export [id]",
            handler=partial(shortcuts.export, repl),
        )
    )
    registry.register(
        SlashCommand(
            name="copy",
            aliases=[],
            description="Copy the last response or its last code block",
            usage="/copy [code]",
            handler=partial(shortcuts.copy, repl),
        )
    )
    # ── Core session ─────────────────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="help",
            aliases=["h", "?"],
            description="Show all available commands, or search them by keyword",
            usage="/help [--all] [query]",
            handler=repl._cmd_help,
            examples=("/help", "/help --all", "/help git"),
            search_terms=("commands", "reference", "documentation", "list", "search"),
            shortcut="/?",
        )
    )
    registry.register(
        SlashCommand(
            name="exit",
            aliases=["quit", "q"],
            description="Exit the Velune session",
            usage="/exit",
            handler=repl._cmd_exit,
            examples=("/exit",),
            search_terms=("quit", "close", "bye", "leave"),
            shortcut="/q",
        )
    )
    registry.register(
        SlashCommand(
            name="clear",
            aliases=["cls"],
            description="Clear the terminal screen (conversation context is preserved)",
            usage="/clear",
            handler=repl._cmd_clear,
            examples=("/clear",),
            search_terms=("screen", "clean terminal", "reset screen"),
            shortcut="/cls",
        )
    )
    registry.register(
        SlashCommand(
            name="new",
            aliases=["fresh"],
            description="Start a new conversation session (project memory persists)",
            usage="/new [title]",
            handler=repl._cmd_new,
            examples=("/new", '/new "feature exploration"'),
            search_terms=("fresh start", "reset conversation", "new chat", "new session"),
            shortcut="/fresh",
        )
    )
    registry.register(
        SlashCommand(
            name="fork",
            aliases=["f"],
            description="Branch into a new session seeded from an earlier turn (original is preserved)",
            usage="/fork [turn]",
            handler=repl._cmd_fork,
            examples=("/fork", "/fork 4"),
            search_terms=("branch", "checkpoint", "explore alternative", "diverge", "save point"),
            shortcut="/f",
        )
    )
    registry.register(
        SlashCommand(
            name="project",
            aliases=["proj", "workspace"],
            description="Open, inspect or index project workspaces",
            usage="/project [open <path>|close|status|list|add <path>|index [profile]|<name|path>]",
            handler=repl._cmd_project,
            examples=("/project", "/project open ~/myproject", "/project list", "/project close"),
            search_terms=("workspace", "directory", "folder", "open project", "switch project"),
            shortcut="/proj",
        )
    )
    registry.register(
        SlashCommand(
            name="index",
            hidden=True,
            aliases=["cognition", "cog"],
            description="Index the workspace so Velune understands its code: quick, standard, or deep",
            usage="/index [init|quick|standard|deep|status|cancel|rebuild]",
            handler=repl._cmd_cognition,
            examples=("/index", "/index quick", "/index deep", "/index status"),
            search_terms=(
                "cognition",
                "understand code",
                "code context",
                "codebase",
                "ai context",
                "scan",
            ),
            shortcut="/cog",
        )
    )

    # ── Environment / diagnostics ─────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="stop",
            hidden=True,
            aliases=[],
            category="Execution",
            description="Cancel the foreground task (Ctrl+C)",
            usage="/stop",
            handler=repl._cmd_stop,
            search_terms=("cancel", "interrupt", "abort"),
        )
    )
    registry.register(
        SlashCommand(
            name="disconnect",
            aliases=[],
            category="Providers",
            description="Disconnect a provider, MCP server or resource",
            usage="/disconnect [ollama|cloud <provider-id>|<provider-id>|mcp <name>|resource <id>]",
            handler=repl._cmd_disconnect,
            examples=("/disconnect ollama", "/disconnect cloud openai"),
            search_terms=("logout", "sign out", "disable provider"),
        )
    )
    # The former
    # ``/providers`` command (and its ``/provider`` / ``/prov`` aliases) was
    # removed: it duplicated this entry point behind a management menu, so two
    # commands owned "connect a provider" and neither was canonical. The
    # management operations it also carried — discover / refresh / test /
    # remove / status — were not deleted, they moved to the non-REPL
    # ``velune provider ...`` CLI (cli/commands/providers.py), which already
    # implemented every one of them against the same subsystem.
    registry.register(
        SlashCommand(
            name="connect",
            aliases=["login", "auth"],
            category="Providers",
            description="Connect a provider or find local models — cloud keys, Ollama, LM Studio, external drives",
            usage="/connect [ollama|lmstudio|llamacpp|velune-engine|openai-compat|<provider-id>] [path]",
            handler=repl._cmd_login,
            examples=(
                "/connect",
                "/connect anthropic",
                "/connect ollama",
                "/connect ollama E:\\Ollama\\models",
            ),
            search_terms=(
                "anthropic",
                "claude",
                "openai",
                "google",
                "gemini",
                "groq",
                "mistral",
                "deepseek",
                "cohere",
                "nvidia",
                "xai",
                "grok",
                "meta",
                "llama",
                "huggingface",
                "ollama",
                "provider",
                "providers",
                "api key",
                "sign in",
                "login",
                "authenticate",
                "connect provider",
                "credentials",
                "auth",
                "add key",
                "paste key",
                "local model",
                "lm studio",
                "gguf",
                "external drive",
                "ssd",
                "usb",
                "locate model",
                "find models",
                "discover models",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="doctor",
            aliases=["diag"],
            description="Run environment health checks across all subsystems",
            usage="/doctor [hardware|trace [limit] [type-filter]]",
            handler=repl._cmd_doctor,
            examples=("/doctor",),
            search_terms=("health", "diagnostics", "environment", "check", "broken", "debug setup"),
        )
    )
    registry.register(
        SlashCommand(
            name="trace",
            hidden=True,
            aliases=["logs"],
            description="Show recent execution trace events for this workspace",
            usage="/trace [limit] [type-filter]",
            handler=repl._cmd_trace,
            examples=("/trace", "/trace 50", "/trace 50 tool_call"),
            search_terms=("trace", "logs", "events", "what happened", "execution log", "debug"),
        )
    )
    registry.register(
        SlashCommand(
            name="backup",
            hidden=True,
            aliases=[],
            description="Snapshot all Velune state (sessions, config, providers, memory, trust)",
            usage="/backup [path] [--include a,b] [--with-secrets]",
            handler=repl._cmd_backup,
            examples=("/backup", "/backup --include sessions,memory"),
            search_terms=("backup", "snapshot", "archive", "export", "save state"),
        )
    )
    registry.register(
        SlashCommand(
            name="restore",
            hidden=True,
            aliases=[],
            description="Restore Velune state from a backup archive",
            usage="/restore <archive> [--include a,b] [--overwrite] [--dry-run]",
            handler=repl._cmd_restore,
            examples=("/restore velune-backup-20260630.tar.gz", "/restore backup.tar.gz --dry-run"),
            search_terms=("restore", "import", "recover state", "unpack archive"),
        )
    )
    registry.register(
        SlashCommand(
            name="recover",
            hidden=True,
            aliases=[],
            description="Recover an unsaved session left behind by a crash",
            usage="/recover [id] [--all]",
            handler=repl._cmd_recover,
            examples=("/recover", "/recover --all"),
            search_terms=(
                "recover",
                "crash",
                "unsaved",
                "autosave",
                "lost session",
                "restore session",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="config",
            aliases=["cfg"],
            description="Show settings or configure Vim, web search and crash reports",
            usage="/config [vim|websearch|crashreports] [value]",
            handler=repl._cmd_config,
            examples=("/config",),
            search_terms=("configuration", "show config", "current settings", "velune.toml"),
            shortcut="/cfg",
        )
    )
    registry.register(
        SlashCommand(
            name="usage",
            aliases=["stats"],
            description="Show this conversation's tokens, cost, context, requests and tools",
            usage="/usage",
            handler=repl._cmd_stats,
            examples=("/usage",),
            search_terms=("tokens", "cost", "usage", "turns", "uptime", "spending", "speed"),
        )
    )
    registry.register(
        SlashCommand(
            name="rig",
            hidden=True,
            aliases=["hardware"],
            description="Show this computer's CPU, GPU, memory, disks and runtime",
            usage="/rig",
            handler=repl._cmd_rig,
            examples=("/rig",),
            search_terms=("cpu", "gpu", "vram", "ram", "ssd", "disk space", "specs", "system info"),
        )
    )
    registry.register(
        SlashCommand(
            name="history",
            hidden=True,
            aliases=["hist"],
            description="Show REPL command execution history",
            usage="/history",
            handler=repl._cmd_history,
            examples=("/history",),
            search_terms=("previous commands", "command log", "past commands"),
            shortcut="/hist",
        )
    )
    registry.register(
        SlashCommand(
            name="hooks",
            aliases=[],
            description="List active lifecycle hooks and their config",
            usage="/hooks",
            handler=repl._cmd_hooks,
            examples=("/hooks",),
            search_terms=("lifecycle", "events", "callbacks", "pre-run", "post-run"),
        )
    )

    # ── Model management ─────────────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="model",
            aliases=["m"],
            description="Select, download or remove models",
            usage="/model [model-id|use <id>|list|status|remove <id>|pull <id>|delete <id>]",
            handler=repl._cmd_model,
            examples=(
                "/model",
                "/model use gpt-4o",
                "/model status",
            ),
            search_terms=(
                "llm",
                "ai model",
                "switch model",
                "active model",
            ),
            shortcut="/m",
        )
    )
    # ``/models`` is deliberately absent: it was a duplicate registration that
    # only forwarded to ``/model list``, so the palette listed two commands for
    # one capability. ``/model`` is canonical. Typing ``/models`` still opens
    # the model palette (see ``_TRIGGERS`` in cli/model_palette.py), so the
    # muscle memory keeps working without a second registry entry.
    registry.register(
        SlashCommand(
            name="pull",
            hidden=True,
            aliases=["download", "get"],
            description="Download an Ollama model interactively",
            usage="/pull [model-id]",
            handler=repl._cmd_pull,
            examples=("/pull", "/pull llama3.2", "/pull mistral"),
            search_terms=("download model", "install model", "ollama pull", "get model"),
        )
    )
    registry.register(
        SlashCommand(
            name="delete",
            hidden=True,
            aliases=[],
            description="Delete an Ollama model's files from this computer",
            usage="/delete <model-id>",
            handler=repl._cmd_delete,
            examples=("/delete llama3.2",),
            search_terms=("remove model", "uninstall model", "free space"),
        )
    )
    # ── Council / orchestration ───────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="skills",
            aliases=["skill"],
            description="List skills and permission profiles, or create, view, delete or use one",
            usage="/skills [create [path or contents]|view [name]|delete [name]|use <name> <task>|git <push|pr|issue>]",
            handler=repl._cmd_skills,
            examples=(
                "/skills",
                "/skills create ~/notes/house-style.md",
                "/skills view coding",
                "/skills use house-style tidy up the README",
                "/skills delete house-style",
            ),
            search_terms=("skill", "skills", "permission profile", "agent team", "swarm"),
        )
    )
    registry.register(
        SlashCommand(
            name="tasks",
            aliases=["jobs", "job"],
            description="List or cancel background jobs and view the task checklist",
            usage="/tasks [task|cognition|shell|todos|cancel <id>]",
            handler=repl._cmd_jobs,
            examples=("/tasks", "/tasks cognition", "/tasks shell", "/tasks cancel abc123"),
            search_terms=(
                "background",
                "running",
                "tasks",
                "cancel job",
                "progress",
                "queue",
                "filter",
                "indexing",
                "shell",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="status",
            aliases=["dashboard", "dash"],
            description="System dashboard: session, state, jobs, alerts, health",
            usage="/status",
            handler=repl._cmd_dashboard,
            examples=("/status",),
            search_terms=(
                "monitor",
                "status",
                "health",
                "progress",
                "overview",
                "state",
                "what is velune doing",
                "what's running",
                "current model",
                "active provider",
                "system state",
            ),
            shortcut="/status",
        )
    )

    # ── Session / memory ─────────────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="session",
            hidden=True,
            aliases=["s"],
            description="Pick, resume, save, export, import, rename, or search sessions (no args = interactive picker)",
            usage=(
                "/session [list|resume <id>|summary <id>|save|export|import <path>|"
                "rename <id> <title>|search <query>]"
            ),
            handler=repl._cmd_session,
            examples=("/session", "/session list", "/session resume", "/session save"),
            search_terms=(
                "history",
                "conversation",
                "resume",
                "save session",
                "past sessions",
                "switch session",
                "import conversation",
                "rename session",
                "search sessions",
                "find conversation",
            ),
            shortcut="/s",
        )
    )
    registry.register(
        SlashCommand(
            name="memory",
            aliases=["mem"],
            description="See, add, edit and delete what Velune remembers",
            usage=(
                "/memory [add <text>|search <words>|show <id>|edit <id>|"
                "forget <id>|auto <on|off>|status]"
            ),
            handler=repl._cmd_memory,
            examples=(
                "/memory",
                "/memory add Run the tests with make test",
                "/memory add --user --pin Answer in British English",
                "/memory search auth tokens",
                "/memory forget history --older-than 90",
            ),
            search_terms=("remember", "recall", "knowledge", "forget", "pin", "preferences"),
            shortcut="/mem",
        )
    )
    registry.register(
        SlashCommand(
            name="context",
            aliases=["ctx"],
            description="Show context window usage for the current conversation",
            usage="/context",
            handler=repl._cmd_context,
            examples=("/context",),
            search_terms=("tokens", "context window", "usage", "conversation length", "how full"),
            shortcut="/ctx",
        )
    )
    registry.register(
        SlashCommand(
            name="todos",
            hidden=True,
            aliases=["todo"],
            description="Show the model's task checklist for the current request",
            usage="/todos",
            handler=repl._cmd_todos,
            examples=("/todos",),
            search_terms=("checklist", "tasks", "progress", "steps", "plan progress"),
        )
    )
    registry.register(
        SlashCommand(
            name="compact",
            aliases=[],
            description="Summarize older messages to free context (keeps the latest turns)",
            usage="/compact [focus]",
            handler=repl._cmd_compact,
            examples=("/compact", "/compact keep the auth refactor details"),
            search_terms=(
                "summarize",
                "summary",
                "context full",
                "shrink",
                "free tokens",
                "long conversation",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="init",
            aliases=[],
            description="Create VELUNE.md: project instructions Velune reads every turn",
            usage="/init [--force]",
            handler=repl._cmd_init,
            examples=("/init", "/init --force"),
            search_terms=(
                "instructions",
                "velune.md",
                "agents.md",
                "claude.md",
                "rules",
                "project notes",
                "conventions",
            ),
        )
    )

    # ── Session mode ─────────────────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="mode",
            hidden=True,
            aliases=[],
            description="Show or switch modes: manual | plan | auto, or fast | max | normal",
            usage="/mode [manual|plan|auto|fast|max|normal|status]",
            handler=repl._cmd_mode,
            examples=("/mode", "/mode plan", "/mode fast", "/mode status"),
            search_terms=("switch mode", "speed mode", "session mode", "change mode"),
        )
    )

    # ── Diff / editing ───────────────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="diff",
            aliases=["d"],
            description="Show the uncommitted changes in the working tree",
            usage="/diff",
            handler=repl._cmd_diff,
            examples=("/diff",),
            search_terms=("changes", "uncommitted", "git diff", "edits", "what changed"),
            shortcut="/d",
        )
    )
    registry.register(
        SlashCommand(
            name="review",
            aliases=["code-review"],
            description="Review your changes with the review council (read-only)",
            usage="/review [--bg] [branch|A..B|path] [-- focus]",
            handler=repl._cmd_review,
            examples=(
                "/review",
                "/review main",
                "/review HEAD~3..HEAD",
                "/review src/ -- error handling",
            ),
            search_terms=(
                "code review",
                "bugs",
                "audit",
                "pull request",
                "pr review",
                "check my changes",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="rewind",
            aliases=[],
            description=(
                "Undo the file changes the agent made in its last turn (skips files changed since)"
            ),
            usage="/rewind",
            handler=repl._cmd_rewind,
            examples=("/rewind",),
            search_terms=("undo turn", "revert files", "rollback", "restore files", "undo edit"),
        )
    )
    registry.register(
        SlashCommand(
            name="retry",
            hidden=True,
            aliases=[],
            description="Regenerate the last response, optionally on a different model",
            usage="/retry [model]",
            handler=repl._cmd_retry,
            examples=("/retry", "/retry gpt-4o"),
            search_terms=("regenerate", "redo", "try again", "different model", "resubmit"),
        )
    )
    registry.register(
        SlashCommand(
            name="manual",
            hidden=True,
            aliases=[],
            description="Manual mode: read freely, ask before every change",
            usage="/manual",
            handler=repl._cmd_manual,
            examples=("/manual",),
            search_terms=("execution mode", "ask before changes", "approval", "confirm edits"),
        )
    )
    registry.register(
        SlashCommand(
            name="plan",
            aliases=[],
            description="Plan mode: write a plan to .velune/plans/, change nothing until you approve",
            usage="/plan [task | --status | --resume [name]]",
            handler=repl._cmd_plan,
            examples=(
                "/plan",
                "/plan add rate limiting to the login endpoint",
                "/plan --status",
                "/plan --resume",
            ),
            search_terms=("execution mode", "planning", "plan first", "review before changes"),
        )
    )
    registry.register(
        SlashCommand(
            name="auto",
            hidden=True,
            aliases=[],
            description="Auto mode: change the workspace without asking (high-risk still asks)",
            usage="/auto",
            handler=repl._cmd_auto,
            examples=("/auto",),
            search_terms=("execution mode", "autonomous", "agent", "auto-approve", "yolo"),
        )
    )
    registry.register(
        SlashCommand(
            name="websearch",
            hidden=True,
            aliases=["web"],
            description="Let the model search the web (off by default; asks before each query in MANUAL)",
            usage="/websearch [on|off|status|duckduckgo|mdn|brave|searxng]",
            handler=repl._cmd_websearch,
            examples=("/websearch", "/websearch on", "/websearch brave", "/websearch off"),
            search_terms=("internet", "search engine", "google", "online", "browse", "duckduckgo"),
        )
    )
    registry.register(
        SlashCommand(
            name="vim",
            hidden=True,
            aliases=[],
            description="Toggle vi key bindings in the prompt",
            usage="/vim [on|off|status]",
            handler=repl._cmd_vim,
            examples=("/vim", "/vim on", "/vim off"),
            search_terms=("vi", "keybindings", "key bindings", "editing mode", "modal"),
        )
    )
    registry.register(
        SlashCommand(
            name="theme",
            aliases=["appearance"],
            description="Switch the colour theme, or toggle an accessibility modifier",
            usage="/theme [theme-id|colorblind|motion] [on|off]",
            handler=repl._cmd_theme,
            examples=("/theme", "/theme emerald", "/theme colorblind on", "/theme motion off"),
            search_terms=(
                "colorblind",
                "color blind",
                "accessibility",
                "palette",
                "severity colors",
                "okabe-ito",
                "reduced motion",
                "animation",
                "spinner",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="crashreports",
            hidden=True,
            aliases=["crash-reports"],
            description="Show or toggle opt-in local crash reporting (off by default, never transmitted)",
            usage="/crashreports [on|off]",
            handler=repl._cmd_crashreports,
            examples=("/crashreports", "/crashreports on", "/crashreports off"),
            search_terms=(
                "crash",
                "crash report",
                "telemetry",
                "diagnostics",
                "bug report",
                "traceback",
                "zero telemetry",
            ),
        )
    )

    # ── Benchmarks ────────────────────────────────────────────────────────────

    # ── MCP / plugins ─────────────────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="mcp",
            aliases=[],
            description="Inspect MCP servers, tools, and resources — connect external capabilities",
            usage="/mcp [catalog|search|add|login|list|tools|resources|test|doctor|enable|disable|restrict|remove|servers|connect|disconnect|refresh] [name]",
            handler=repl._cmd_mcp,
            examples=("/mcp", "/mcp servers", "/mcp tools", "/mcp connect myserver"),
            search_terms=(
                "model context protocol",
                "tools",
                "server",
                "resources",
                "external tools",
                "integrations",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="resource",
            aliases=["resources", "res"],
            description="Connect and inspect Docker, PostgreSQL, MySQL, MariaDB, Supabase and Postman",
            usage="/resource [list|discover|configure <id> [name]|connect <id> [name]|disconnect <id>|status|info <id>]",
            handler=repl._cmd_resource,
            examples=(
                "/resource discover",
                "/resource connect docker",
                "/resource configure supabase staging",
                "/resource configure mariadb reports --allow-remote --read-only",
                "/resource info postgres",
                "/resource status",
            ),
            search_terms=(
                "docker",
                "postman",
                "postgres",
                "postgresql",
                "mysql",
                "mariadb",
                "supabase",
                "database",
                "connectors",
                "integrations",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="plugin",
            aliases=["plugins", "pl"],
            description="List, enable, disable, or reload declarative TOML/Markdown plugins",
            usage="/plugin [list|enable <name>|disable <name>|reload [name]|show <name>]",
            handler=repl._cmd_plugin,
            examples=("/plugin list", "/plugin enable myplugin", "/plugin reload"),
            search_terms=(
                "extensions",
                "markdown commands",
                "custom commands",
                "SKILL.md",
                "plugins",
            ),
            shortcut="/pl",
        )
    )

    # ── Git provider ──────────────────────────────────────────────────────────

    registry.register(
        SlashCommand(
            name="push",
            hidden=True,
            aliases=["gp"],
            description="Push current branch to remote origin",
            usage="/push [--force]",
            handler=repl._cmd_push,
            examples=("/push", "/push --force"),
            search_terms=("git push", "upload", "remote", "publish branch"),
            shortcut="/gp",
        )
    )
    registry.register(
        SlashCommand(
            name="pr",
            hidden=True,
            aliases=["pull-request", "mr"],
            description="Create a pull request / merge request on GitHub or GitLab",
            usage="/pr <title> [--base <branch>] [--draft]",
            handler=repl._cmd_pr,
            examples=('/pr "Add user auth" --base main', "/pr my-feature --draft"),
            search_terms=(
                "pull request",
                "merge request",
                "github",
                "gitlab",
                "create pr",
                "open pr",
            ),
        )
    )
    registry.register(
        SlashCommand(
            name="issue",
            hidden=True,
            aliases=["gh-issue", "gl-issue"],
            description="Fetch a GitHub/GitLab issue and inject it as conversation context",
            usage="/issue <number>",
            handler=repl._cmd_issue,
            examples=("/issue 42", "/issue 123"),
            search_terms=("github issue", "ticket", "bug report", "issue context"),
        )
    )
    registry.register(
        SlashCommand(
            name="sandbox",
            hidden=True,
            aliases=["sb"],
            description="Show current sandbox type and status (subprocess or Docker)",
            usage="/sandbox",
            handler=repl._cmd_sandbox,
            examples=("/sandbox",),
            search_terms=("isolation", "docker", "security", "execution environment", "container"),
            shortcut="/sb",
        )
    )

    # ── Code intelligence ─────────────────────────────────────────────────────

    # Assign the canonical category onto each built-in command so /help and the
    # completer derive grouping from the command itself — never a parallel dict.
    for cmd in registry.all_unique():
        cmd.category = _BUILTIN_CATEGORIES.get(cmd.name, cmd.category)
        cmd.subcommands = _BUILTIN_SUBCOMMANDS.get(cmd.name, cmd.subcommands)

    # Everything registered above is a built-in. Seal it: a command file or a plugin loaded
    # from here on cannot take any of these names or aliases, or a reserved name.
    registry.seal_builtins()

    # ── TOML-defined user / workspace commands ────────────────────────────────
    # Registered after categorisation so they keep their own category (default
    # "General", surfaced under a trailing group in /help).
    _load_file_commands(repl, registry)

    return registry


class _ReplConsole:
    """The console the REPL is using *now*.

    Commands are loaded while the registry is built, before the full-screen interface
    replaces the console, and one that kept the first printed over the input box.
    """

    def __init__(self, repl: VeluneREPL) -> None:
        self._repl = repl

    def __getattr__(self, name: str) -> Any:
        return getattr(self._repl.console, name)


def _load_file_commands(
    repl: VeluneREPL, registry: SlashCommandRegistry, trusted: bool | None = None
) -> None:
    """Discover and register TOML command files from user + workspace dirs.

    Workspace command files are shell commands chosen by the repository's author, so they
    load only for a trusted workspace. *trusted* is the decision just made; ``None`` reads
    the stored one.
    """
    from velune.cli.commands.file_commands import FileCommandLoader

    workspace_path: Path | None = None
    try:
        raw = repl.container.get("runtime.workspace")
        if raw:
            workspace_path = Path(raw)
    except Exception:
        pass

    if trusted is None:
        from velune.core import trust

        trusted = workspace_path is not None and trust.is_trusted(workspace_path)
    loader = FileCommandLoader(workspace=workspace_path, trusted=bool(trusted))
    existing = {cmd.name for cmd in registry.all_unique()}
    try:
        new_cmds = loader.load(_ReplConsole(repl), existing_names=existing)
        for cmd in new_cmds:
            registry.register(cmd)
        if new_cmds:
            _log.debug("Loaded %d TOML command(s)", len(new_cmds))
    except Exception as exc:
        _log.debug("TOML command load error (non-fatal): %s", exc)
