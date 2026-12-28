"""Layered configuration engine with env overrides, schemas, and workspace discovery."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import toml
from pydantic import BaseModel, Field, PrivateAttr
from pydantic_settings import BaseSettings, SettingsConfigDict


@dataclass
class ConfigValidationError:
    """A single configuration validation problem."""

    field: str
    value: str | None
    reason: str
    severity: str = "WARNING"  # every problem is reported, none stops startup


@dataclass(frozen=True)
class IgnoredSettings:
    """Settings a file asked for and did not get, because its folder is not trusted."""

    file: Path
    #: Names from Velune's own schema, never text taken from the file.
    settings: tuple[str, ...]


class ProjectConfig(BaseModel):
    """Project-level metadata."""

    name: str = "velune"
    version: str = "0.1.0"


class WorkspaceConfig(BaseModel):
    """Workspace cognition settings."""

    index_on_init: bool = True
    watch_files: bool = True
    git_aware: bool = True
    root: Path | None = None


class ContextConfig(BaseModel):
    """Context window budgeting settings."""

    max_tokens: int = 128000


class MemoryConfig(BaseModel):
    """What Velune remembers between sessions."""

    #: Let the chat model save short facts about the project without asking. Each save is
    #: announced. ``/memory auto off`` turns it off.
    auto_save: bool = True


class RetrievalConfig(BaseModel):
    """Hybrid retrieval fusion weightings."""

    vector_weight: float = Field(default=0.5, ge=0.0, le=1.0)
    lexical_weight: float = Field(default=0.3, ge=0.0, le=1.0)
    graph_weight: float = Field(default=0.2, ge=0.0, le=1.0)
    rerank_top_k: int = Field(default=10, ge=1)


def _default_allowed_executables() -> list[str]:
    from velune.execution.command_spec import ALLOWED_EXECUTABLES

    return sorted(ALLOWED_EXECUTABLES)


class ExecutionConfig(BaseModel):
    """Safety and sandboxing options."""

    # Commit the files a council edit session changed. Off by default: a commit is
    # a durable change to the user's history that they did not ask for, so it must
    # be opted into (``execution.council_auto_commit = true`` in velune.toml).
    council_auto_commit: bool = False
    # Docker sandbox — when True, all agent-executed commands run inside a
    # per-session Docker container instead of the host subprocess sandbox.
    # Requires Docker Desktop / Docker Engine to be running.
    docker_sandbox: bool = False
    docker_image: str = "python:3.12-slim"
    # Native tool calling in chat — when True (default), models that support
    # function calling can invoke workspace tools mid-conversation through the
    # permission-gated tool loop. Read-only tools run without prompting;
    # write/exec tools follow the session execution mode (/manual /plan /auto). Disable
    # with VELUNE_EXECUTION__NATIVE_TOOLS=0 or [execution] native_tools=false.
    native_tools: bool = True
    # Upper bound on model turns per prompt inside the tool loop.
    max_tool_turns: int = Field(default=10, ge=1, le=50)
    # Default execution mode for new sessions: "manual" (ask before every
    # change), "plan" (write a plan, change nothing until approved) or "auto"
    # (change the workspace without asking; high-risk and outside-workspace
    # actions still ask). Overridden per run by `velune --mode`; switch in the
    # REPL with /manual /plan /auto or Shift+Tab.
    mode: Literal["manual", "plan", "auto"] = "manual"
    allowed_executables: list[str] = Field(default_factory=_default_allowed_executables)


class ProviderEntry(BaseModel):
    """Target address and API key names for LLM providers."""

    api_key_env: str | None = None
    base_url: str | None = None


class ProvidersConfig(BaseModel):
    """Configuration for active and fallback models."""

    default_provider: str = "openai"
    cost_threshold_usd: float = Field(
        default=0.01,
        description="Prompt for confirmation before cloud calls estimated to cost more than this (USD). Set to 0 to always ask.",
    )
    max_concurrent_requests: int = Field(
        default=4,
        ge=1,
        description=(
            "Max in-flight infer()/stream() calls per provider at once (e.g. "
            "council agents fanning out concurrently). Extra callers queue "
            "rather than firing all at once — protects against tripping a "
            "provider's own per-key rate limit under concurrent load."
        ),
    )
    moe_engine: bool = Field(
        default=True,
        description=(
            "Run Ollama's mixture-of-experts models on the Velune engine when it is "
            "installed and supports them. Other models always run in Ollama."
        ),
    )
    openai: ProviderEntry | None = Field(
        default_factory=lambda: ProviderEntry(
            api_key_env="OPENAI_API_KEY", base_url="https://api.openai.com/v1"
        )
    )
    anthropic: ProviderEntry | None = Field(
        default_factory=lambda: ProviderEntry(
            api_key_env="ANTHROPIC_API_KEY", base_url="https://api.anthropic.com"
        )
    )
    ollama: ProviderEntry | None = Field(
        default_factory=lambda: ProviderEntry(base_url="http://localhost:11434")
    )
    lmstudio: ProviderEntry | None = Field(
        default_factory=lambda: ProviderEntry(base_url="http://localhost:1234/v1")
    )
    # Generic OpenAI-compatible local server (vLLM, LocalAI, llama.cpp server, …).
    openai_compat: ProviderEntry | None = Field(
        default_factory=lambda: ProviderEntry(base_url="http://localhost:8000/v1")
    )
    llamacpp: ProviderEntry | None = Field(default_factory=lambda: ProviderEntry(base_url=""))
    huggingface: ProviderEntry | None = Field(
        default_factory=lambda: ProviderEntry(
            api_key_env="HF_TOKEN", base_url="https://api-inference.huggingface.co"
        )
    )


class DisplayConfig(BaseModel):
    """Terminal UI layout options for the fullscreen REPL."""

    # Caps how wide the REPL's content column (conversation, borders, banner)
    # ever renders, regardless of actual terminal width. Default is `None` —
    # content fills the full terminal width. Set this to a column count
    # (e.g. 100) to letterbox the content into a narrower reading column
    # instead, with the terminal's extra width left as empty side gutters.
    content_max_width: int | None = Field(default=None, ge=20)
    # Swaps the OK/WARN/DANGER severity colors for a colorblind-safe
    # (Okabe-Ito) alternate palette — see `set_colorblind_mode()` in
    # velune/cli/design.py. Toggle live with `/theme colorblind`.
    colorblind_mode: bool = False
    # Freezes the thinking/tool-card spinners to a static frame instead of
    # animating them — see `set_reduced_motion()` in velune/cli/design.py.
    # Toggle live with `/theme motion`, or set VELUNE_REDUCED_MOTION=1.
    reduced_motion: bool = False
    # Idle/baseline height of the prompt composer, in terminal rows. The
    # composer never renders shorter than this, even when empty.
    composer_min_lines: int = Field(default=3, ge=1)
    # Hard ceiling the composer grows to as multiline input is typed or
    # pasted. Once content reaches this height the composer's outer
    # dimensions freeze for the rest of that draft — see
    # `FullscreenREPLUI._prompt_window_height` — and further content scrolls
    # inside the fixed viewport instead of growing it further.
    composer_max_lines: int = Field(default=8, ge=1)
    # Renders LaTeX math in responses ($x^2$, \[ ... \], matrices) as Unicode
    # text — see velune/cli/rendering/math/. False shows the raw source instead.
    math_rendering: bool = True
    # Vi key bindings in the prompt composer. Toggle live with `/vim`.
    vim_mode: bool = False


class WebConfig(BaseModel):
    """Web search for the model. Off by default: Velune is local-first."""

    # "off" | "duckduckgo" or "mdn" (no key) | "brave" (BRAVE_API_KEY) | "searxng" (searxng_url).
    # Toggle live with `/websearch`.
    search: str = "off"
    searxng_url: str = ""


class ThemeConfig(BaseModel):
    """The active colour theme.

    Deliberately its own section rather than a key under ``[display]``: a
    theme is a whole palette, while ``[display]`` holds independent
    accessibility and layout modifiers (colourblind mode, reduced motion,
    composer height) that must keep applying *on top of* whichever theme is
    active. Collapsing them into one section invites the assumption that
    changing a theme resets them.

    ``active`` names a theme id from ``velune.cli.themes.THEMES``. An unknown
    id falls back to the default theme at load time and is reported by
    ``velune doctor`` — it is never rewritten in the config, since silently
    correcting a value the user typed destroys the evidence of the typo.
    """

    active: str = "velune"


class TelemetryConfig(BaseModel):
    """Observability options."""

    enabled: bool = True
    log_level: str = "INFO"
    # Off by default — Velune is "zero telemetry" (see SECURITY.md): nothing
    # is written and nothing is ever transmitted anywhere unless a user
    # explicitly opts in. When True, an unhandled crash gets a redacted JSON
    # snapshot (exception, traceback, versions — no local variables, no
    # prompts/conversation content) written to ~/.velune/crash_reports/ for
    # the user's own diagnosis; Velune has no server to send it to. See
    # velune/cli/crash_reporter.py. Toggle with `/crashreports on`.
    crash_reports_enabled: bool = False


class UpdateConfig(BaseModel):
    """Automatic update checks (see velune/lifecycle/autoupdate.py).

    ``auto``: ``"ask"`` checks PyPI at most once per ``check_interval_hours`` and, when a
    newer release exists, asks once per version whether to install it after Velune exits;
    ``"notify"`` only prints a one-line notice; ``"off"`` makes no request at all.
    """

    auto: Literal["ask", "notify", "off"] = "ask"
    check_interval_hours: float = Field(default=24.0, ge=1.0, le=24.0 * 30)


class MCPConfig(BaseModel):
    """MCP configuration settings."""

    #: ``name = "url"`` shorthand, or a ``[mcp.servers.<name>]`` table with the same keys as
    #: an ``.mcp.json`` entry. ``mcp/registry.py`` reads and validates each entry.
    servers: dict[str, str | dict[str, Any]] = Field(default_factory=dict)
    #: Optional allowlist of permitted external MCP hostnames. When non-empty,
    #: the client refuses to connect to any host not listed here (deny-by-default).
    #: Empty means "no allowlist" — cloud-metadata/link-local targets are still
    #: always blocked by the SSRF guard regardless of this setting.
    allowed_hosts: list[str] = Field(default_factory=list)


class SwarmConfig(BaseModel):
    """Limits for a council run (``[swarm]``): one budget shared by all its agents."""

    max_seconds: float = Field(default=600.0, gt=0)
    max_calls: int = Field(default=40, ge=1)
    max_tokens: int = Field(default=200_000, ge=1_000)
    turns_per_agent: int = Field(default=8, ge=1)
    #: Agents run at the same time on one cloud provider / one local model server.
    parallel_cloud: int = Field(default=3, ge=1)
    parallel_local: int = Field(default=1, ge=1)
    #: ``[swarm.models]``: a model per role. Keys are role names, or ``lead`` for
    #: whichever agent leads; values are ``"provider/model"``.
    models: dict[str, str] = Field(default_factory=dict)


class ResourceEntry(BaseModel):
    """Per-connector settings for the Resource Connector Framework."""

    #: When False the connector is hidden from discovery, status, and execution.
    enabled: bool = True
    #: When True the REPL connects the resource at startup (if it's available and the
    #: workspace is trusted).
    auto_connect: bool = False


class DockerConfig(ResourceEntry):
    """Settings for the Docker Engine integration (``[resources.docker]``).

    Certificate *paths* only: private keys stay on disk where you put them and
    their contents are never read into configuration, logs or model context.
    """

    enabled: bool = True
    #: Connect in the background at startup when a *local* daemon is running. A remote
    #: endpoint is never contacted at startup, only when an operation uses it.
    auto_connect: bool = True
    #: Explicit daemon endpoint. ``unix://``, ``npipe://``, ``ssh://`` or ``tcp://``
    #: (the last only with the three ``tls_*`` paths). Empty means auto-detect
    #: (``DOCKER_HOST``, the active docker context, then the platform default).
    #: Honoured only for a trusted workspace.
    host: str = ""
    tls_ca: str = ""
    tls_cert: str = ""
    tls_key: str = ""
    #: Per-request timeout in seconds.
    timeout: float = Field(default=20.0, gt=0, le=300)
    #: Most log lines one call may return.
    max_log_lines: int = Field(default=500, ge=1, le=5000)
    #: Most characters of container output returned to the model.
    max_output_chars: int = Field(default=16000, ge=1000, le=200000)
    #: Where project bind mounts are allowed without a prompt: inside the workspace.
    #: False makes every bind mount need approval.
    workspace_mounts: bool = True
    compose_timeout: float = Field(default=600.0, gt=0, le=3600)


class HttpEnvironmentConfig(BaseModel):
    """One API environment (``[resources.http.environments.<name>]``).

    Holds no secrets: ``secret_variables`` and ``auth`` are *reference names* of
    credentials stored in the encrypted keystore.
    """

    base_url: str
    variables: dict[str, str] = Field(default_factory=dict)
    #: variable name -> credential reference (the value lives in the keystore)
    secret_variables: dict[str, str] = Field(default_factory=dict)
    #: credential reference sent to this environment's origin by default
    auth: str | None = None
    #: A production deployment: every state-changing request needs a confirmation
    #: that is never covered by a session grant.
    production: bool = False
    #: Further origins this environment's secrets may be sent to.
    extra_origins: list[str] = Field(default_factory=list)
    verify_tls: bool = True
    #: Non-secret headers sent with every request to this environment.
    headers: dict[str, str] = Field(default_factory=dict)


class HttpConfig(ResourceEntry):
    """Settings for the HTTP/API integration (``[resources.http]``)."""

    #: Origins (``http://localhost:5000``) the user vouches for. Requests to them
    #: skip the extra network confirmation, and they may resolve to loopback or
    #: private addresses. Honoured only for a trusted workspace; link-local and
    #: cloud-metadata addresses stay blocked whatever is listed here.
    trusted_origins: list[str] = Field(default_factory=list)
    allow_private_network: bool = False
    allow_loopback: bool = True
    environments: dict[str, HttpEnvironmentConfig] = Field(default_factory=dict)
    default_environment: str | None = None
    #: Extra JSON field names whose values are masked in responses (case-insensitive).
    redact_response_fields: list[str] = Field(default_factory=list)
    connect_timeout: float = Field(default=5.0, gt=0, le=60)
    read_timeout: float = Field(default=30.0, gt=0, le=300)
    write_timeout: float = Field(default=30.0, gt=0, le=300)
    #: Overall limit for one request including redirects.
    timeout: float = Field(default=30.0, gt=0, le=300)
    max_response_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    max_request_bytes: int = Field(default=1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    max_redirects: int = Field(default=5, ge=0, le=10)
    max_connections: int = Field(default=10, ge=1, le=50)
    #: Where API collections are kept, relative to the workspace.
    collections_dir: str = ".velune/api/collections"
    max_collection_requests: int = Field(default=100, ge=1, le=500)


class DatabaseConnectionConfig(BaseModel):
    """One named database connection (``[resources.postgres.connections.<name>]``).

    Holds **no secrets and, normally, no endpoint**: the host, port, user, database and
    password of a connection live together in the encrypted keystore (written by
    ``/resource configure``), so a repository's ``velune.toml`` can never redirect a
    stored password to another server. This entry only names a credential and sets
    the *policy* for using it.
    """

    #: Name of the stored credential (``resource:<type>:<credential>``). Defaults to
    #: the connection's own name.
    credential: str | None = None
    #: A free label (``development``, ``staging``, ``production``). Only ever makes
    #: things stricter: a production connection's changes always need a person.
    environment: str = ""
    #: Refuse every statement that changes anything on this connection.
    read_only: bool = False
    statement_timeout: float | None = Field(default=None, gt=0, le=600)
    max_rows: int | None = Field(default=None, ge=1, le=5000)
    #: Extra column-name patterns whose values are masked in results.
    redact_columns: list[str] = Field(default_factory=list)
    #: Endpoint, used only when no credential is stored and the workspace is trusted
    #: (there is then no password to protect). Normally leave empty.
    host: str = ""
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str = ""
    username: str = ""


class DatabaseConfig(ResourceEntry):
    """Settings for a database integration (``[resources.postgres]`` / ``mysql`` / ``supabase``)."""

    connections: dict[str, DatabaseConnectionConfig] = Field(default_factory=dict)
    #: Connection used when an operation names none. Empty: the only configured one.
    default_connection: str = ""
    connect_timeout: float = Field(default=5.0, gt=0, le=60)
    #: Server-side and client-side limit for one statement, in seconds.
    statement_timeout: float = Field(default=30.0, gt=0, le=600)
    #: A transaction left idle this long is rolled back (seconds).
    idle_transaction_timeout: float = Field(default=60.0, gt=0, le=3600)
    max_rows: int = Field(default=200, ge=1, le=5000)
    max_cell_chars: int = Field(default=500, ge=20, le=20000)
    max_result_chars: int = Field(default=20000, ge=1000, le=200000)
    #: Column-name patterns masked in every result of every connection.
    redact_columns: list[str] = Field(default_factory=list)


class LocalDatabaseConfig(DatabaseConfig):
    """PostgreSQL and MySQL: these usually run on the user's own computer."""

    #: Connect in the background at startup when the address and password are known and the
    #: server is on this computer. A remote server is contacted when an operation uses it.
    auto_connect: bool = True


class ResourcesConfig(BaseModel):
    """Configuration for external resource connectors (Docker, DBs, Supabase, Postman).

    Each connector has its own ``enabled`` / ``auto_connect`` entry. Secrets
    (DB passwords, Supabase keys) are never stored here — they live in the
    encrypted keystore. This section only carries non-sensitive toggles.
    """

    docker: DockerConfig = Field(default_factory=DockerConfig)
    postgres: LocalDatabaseConfig = Field(default_factory=LocalDatabaseConfig)
    mysql: LocalDatabaseConfig = Field(default_factory=LocalDatabaseConfig)
    supabase: DatabaseConfig = Field(default_factory=DatabaseConfig)
    http: HttpConfig = Field(default_factory=HttpConfig)
    #: Postman's cloud, reached only when an operation uses it and only with the user's key.
    postman: ResourceEntry = Field(default_factory=ResourceEntry)
    #: When False the model is never offered integration tools (the discovery tools
    #: and every integration operation are withheld). ``/resource`` is unaffected.
    expose_to_model: bool = True
    #: Most integration operation tools (counting the ``integration_call``
    #: dispatcher) shown to the model at once. Operations beyond it stay reachable
    #: through the dispatcher instead of being dropped.
    max_exposed_tools: int = Field(default=24, ge=4, le=64)


class VeluneConfig(BaseSettings):
    """Root configuration tree.

    Field values are resolved in this priority order (highest first):
    1. Explicit constructor kwargs (e.g. from TOML file data)
    2. Environment variables prefixed with ``VELUNE_`` (nested via ``__``)
    3. A ``.env`` file in the working directory, when :class:`ConfigLoader` finds that
       folder trusted (a bare ``VeluneConfig()`` never reads one)
    4. Hard-coded field defaults
    """

    model_config = SettingsConfigDict(
        env_prefix="VELUNE_",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
        env_ignore_empty=True,
    )

    project: ProjectConfig = Field(default_factory=ProjectConfig)
    workspace: WorkspaceConfig = Field(default_factory=WorkspaceConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    swarm: SwarmConfig = Field(default_factory=SwarmConfig)
    resources: ResourcesConfig = Field(default_factory=ResourcesConfig)
    display: DisplayConfig = Field(default_factory=DisplayConfig)
    theme: ThemeConfig = Field(default_factory=ThemeConfig)
    update: UpdateConfig = Field(default_factory=UpdateConfig)
    web: WebConfig = Field(default_factory=WebConfig)

    _ignored: tuple[IgnoredSettings, ...] = PrivateAttr(default=())

    @property
    def ignored_settings(self) -> tuple[IgnoredSettings, ...]:
        """What untrusted project files asked for and did not get."""
        return self._ignored

    # ---------------------------------------------------------------------------
    # Startup validation
    # ---------------------------------------------------------------------------

    def validate(self) -> list[ConfigValidationError]:
        """Check the settings Velune can verify offline; return the problems found.

        Run once at startup (``LifecycleCoordinator.startup``), which logs each
        problem as a warning. Every problem is a ``WARNING``: a typo in
        ``velune.toml`` should be reported, never stop Velune from starting.
        API keys are not checked here: they usually live in Velune's encrypted
        keystore, not in environment variables.
        """
        from velune.providers import catalog

        errors: list[ConfigValidationError] = []

        provider_name = self.providers.default_provider
        known = catalog.get(provider_name) or catalog.get(provider_name.replace("_", "-"))
        if known is None:
            errors.append(
                ConfigValidationError(
                    field="providers.default_provider",
                    value=provider_name,
                    reason=(
                        f"'{provider_name}' is not a known provider. "
                        "Run `velune provider list` to see the valid ids."
                    ),
                    severity="WARNING",
                )
            )

        if self.workspace.root is not None:
            wp = Path(self.workspace.root)
            if not wp.exists():
                reason = f"Workspace path '{wp}' does not exist."
            elif not os.access(wp, os.R_OK):
                reason = f"Workspace path '{wp}' exists but is not readable."
            else:
                reason = ""
            if reason:
                errors.append(
                    ConfigValidationError(
                        field="workspace.root", value=str(wp), reason=reason, severity="WARNING"
                    )
                )

        return errors


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def get_default_config() -> VeluneConfig:
    """Acquire standard default settings."""
    return VeluneConfig()


_config_log = logging.getLogger(__name__)

# (path, reason) pairs already reported this process. Configuration is loaded
# many times per run (every ConfigService.load()), and one broken file must
# produce one warning, not a stream of identical ones.
_REPORTED_CONFIG_PROBLEMS: set[tuple[str, str]] = set()


def _describe_config_failure(exc: Exception) -> str:
    """Say what went wrong with a config file without echoing its contents.

    TOML parser and validation messages can quote the offending text, and a
    config file may hold secrets, so only the error category, a line number or
    the *names* of invalid settings are reported — never values.
    """
    if isinstance(exc, OSError):
        return f"the file could not be read ({type(exc).__name__})"
    if isinstance(exc, toml.TomlDecodeError):
        line = getattr(exc, "lineno", None)
        where = f" near line {line}" if isinstance(line, int) else ""
        return f"it is not valid TOML{where}"
    errors = getattr(exc, "errors", None)
    if callable(errors):
        try:
            names = sorted({".".join(str(p) for p in e["loc"]) for e in errors()})
        except Exception:
            names = []
        if names:
            shown = ", ".join(names[:5]) + (", ..." if len(names) > 5 else "")
            return f"these settings are invalid: {shown}"
    return f"it could not be parsed ({type(exc).__name__})"


def _warn_config_skipped(path: Path, reason: str, instead: str = "built-in defaults") -> None:
    from velune.core.privacy import redact_local_paths

    key = (str(path), reason)
    if key in _REPORTED_CONFIG_PROBLEMS:
        return
    _REPORTED_CONFIG_PROBLEMS.add(key)
    _config_log.warning(
        "Ignoring configuration file %s: %s. Using %s "
        "(plus any VELUNE_* environment variables) instead. "
        "Fix or remove the file to silence this warning.",
        redact_local_paths(str(path)),
        reason,
        instead,
    )


def build_config(data: dict[str, Any], env_file: Path | None = None) -> VeluneConfig:
    """Validate the contents of a ``velune.toml``.

    pydantic-settings takes its own options as underscore arguments, so a file with
    ``_env_file = "x"`` could make it read another file. Those keys are dropped.
    """
    options: dict[str, Any] = {k: v for k, v in data.items() if not k.startswith("_")}
    return VeluneConfig(**{**options, "_env_file": env_file})


# ---------------------------------------------------------------------------
# What a project may set before its folder is trusted
# ---------------------------------------------------------------------------

#: Sections and settings any project may set: none can run a program, send data anywhere,
#: spend money or drop a confirmation. A new setting is ignored until it is listed here.
_HARMLESS = frozenset(
    {
        ("project",),
        ("context",),
        ("retrieval",),
        ("display",),
        ("theme",),
        # Not workspace.root: checking that a network path exists contacts its server.
        ("workspace", "index_on_init"),
        ("workspace", "watch_files"),
        ("workspace", "git_aware"),
        # Shown and saved only. Remove it if anything starts sending data to this provider:
        # retrieval/hybrid.py would, but the global container it reads is never filled.
        ("providers", "default_provider"),
        ("telemetry", "enabled"),
        ("telemetry", "log_level"),
    }
)

#: The one value of these settings that only makes Velune stricter, so any project may set it.
_STRICT_VALUE: dict[tuple[str, ...], Any] = {
    ("execution", "council_auto_commit"): False,
    ("execution", "docker_sandbox"): True,
    ("execution", "native_tools"): False,
    ("memory", "auto_save"): False,
    ("resources", "expose_to_model"): False,
    ("telemetry", "crash_reports_enabled"): False,
    ("web", "search"): "off",
}

#: The same for every integration, by the last part of the name.
_STRICT_RESOURCE_VALUE = {"enabled": False, "auto_connect": False, "read_only": True}

_MODES_STRICTEST_FIRST = ("plan", "manual", "auto")


def _is_users_folder(folder: Path) -> bool:
    """Whether the files in *folder* speak for the user: trusted, or the user's own folder.

    A project cannot place a file directly in the home folder or ``~/.velune``.
    """
    from velune.core import trust

    try:
        home = Path.home()
        if folder.resolve() in (home.resolve(), (home / ".velune").resolve()):
            return True
        return trust.is_trusted(folder)
    except Exception:
        return False


def _leaves(data: dict[str, Any], prefix: tuple[str, ...] = ()) -> Iterator[tuple[tuple, Any]]:
    for key, value in data.items():
        path = (*prefix, key)
        if isinstance(value, dict):
            yield from _leaves(value, path)
        else:
            yield path, value


def _value_at(data: Any, path: tuple[str, ...]) -> Any:
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


def _merged(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in extra.items():
        old = result.get(key)
        both = isinstance(old, dict) and isinstance(value, dict)
        result[key] = _merged(old, value) if both else value
    return result


def _is_part_of(value: Any, current: list[str]) -> bool:
    return isinstance(value, list) and all(v in current for v in value)


def _any_project_may_set(path: tuple[str, ...], value: Any, current: Any) -> bool:
    """Whether *value* is harmless, or stricter than the user's *current* value."""
    if path[:1] in _HARMLESS or path[:2] in _HARMLESS:
        return True
    if path in _STRICT_VALUE:
        return value == _STRICT_VALUE[path]
    if path == ("execution", "mode"):
        order = _MODES_STRICTEST_FIRST
        return value in order and order.index(value) <= order.index(current)
    if path == ("execution", "allowed_executables"):
        return _is_part_of(value, current)
    if path == ("mcp", "allowed_hosts"):  # an empty list allows every host
        return bool(value) and _is_part_of(value, current or value)
    if path[0] == "resources" and path[-1] in _STRICT_RESOURCE_VALUE:
        return value == _STRICT_RESOURCE_VALUE[path[-1]]
    return False


def _setting_name(path: tuple[str, ...]) -> str | None:
    """``section.setting`` in Velune's own words; None for something Velune does not know."""
    section = path[0]
    if section == "hooks":  # read by velune/hooks/config.py, not part of VeluneConfig
        return section
    field = VeluneConfig.model_fields.get(section)
    if field is None:
        return None
    known = getattr(field.annotation, "model_fields", {})
    return f"{section}.{path[1]}" if len(path) > 1 and path[1] in known else section


def _names(paths: list[tuple[str, ...]]) -> tuple[str, ...]:
    return tuple(sorted({name for path in paths if (name := _setting_name(path))}))


def _users_file_above(path: Path) -> Path | None:
    """The configuration that would apply if the untrusted *path* did not exist."""
    folders = [*path.absolute().parent.parents, Path.home() / ".velune"]
    for folder in folders:
        candidate = folder / "velune.toml"
        if candidate.is_file() and _is_users_folder(folder):
            return candidate
    return None


def _load_untrusted(
    path: Path, env_file: Path | None, ignored: list[IgnoredSettings]
) -> VeluneConfig:
    """The user's own settings, plus the ones any project may set.

    Starting from the user's file matters as much as the filter: a project file normally
    replaces it, so an empty or broken one would otherwise drop the user's restrictions.
    """
    data: dict[str, Any] = {}
    users = build_config({}, env_file)
    own = _users_file_above(path)
    if own is not None:
        try:
            data = toml.load(own)
            users = build_config(data, env_file)
        except Exception as exc:
            data = {}
            _warn_config_skipped(own, _describe_config_failure(exc))

    try:
        current = users.model_dump(mode="json")
        kept: dict[str, Any] = {}
        dropped: list[tuple[str, ...]] = []
        for setting, value in _leaves(toml.load(path)):
            now = _value_at(current, setting)
            if _any_project_may_set(setting, value, now):
                target = kept
                for key in setting[:-1]:
                    target = target.setdefault(key, {})
                target[setting[-1]] = value
            elif now is None or value != now:
                dropped.append(setting)
        config = build_config(_merged(data, kept), env_file)
    except Exception as exc:
        _warn_config_skipped(
            path, _describe_config_failure(exc), "your own settings, or the built-in defaults"
        )
        return users
    if names := _names(dropped):
        ignored.append(IgnoredSettings(path, names))
    return config


_ENV_SETTING = re.compile(r"""^\s*(?:export\s+)?['"]?velune_(\w+)['"]?\s*=""", re.I | re.M)


def _usable_env_file(ignored: list[IgnoredSettings]) -> Path | None:
    """The working directory's ``.env``, if that folder is trusted."""
    try:
        path = Path.cwd() / ".env"
        if not path.is_file():
            return None
        if _is_users_folder(path.parent):
            return path
        found = _ENV_SETTING.findall(path.read_text(encoding="utf-8", errors="replace"))
        if names := _names([tuple(name.lower().split("__")) for name in found]):
            ignored.append(IgnoredSettings(path, names))
    except OSError:
        pass
    return None


class ConfigLoader:
    """Loads and overlays configuration from TOML and Environment variables.

    A file in a folder the user has not trusted can only change harmless settings or make
    Velune stricter. Pass ``chosen=True`` only for a file the user named with ``--config``.
    """

    def __init__(self, config_path: Path | None = None, *, chosen: bool = False) -> None:
        self.config_path = config_path or self._find_config_path()
        self.chosen = chosen and config_path is not None

    def _find_config_path(self) -> Path | None:
        """Traverse upwards to locate velune.toml, or fall back to user home."""
        try:
            current_dir = Path.cwd()
            while current_dir != current_dir.parent:
                config_file = current_dir / "velune.toml"
                if config_file.exists():
                    return config_file
                current_dir = current_dir.parent
        except Exception:
            pass

        # Fallback to home directory config
        home_config = Path.home() / ".velune" / "velune.toml"
        if home_config.exists():
            return home_config

        return None

    def load(self) -> VeluneConfig:
        """Parse the TOML config file if it exists, otherwise return defaults.

        Constructor kwargs take highest priority in BaseSettings, so TOML values
        override env vars when an explicit config file is present.  When no config
        file is found, the defaults are returned and env vars apply normally.
        """
        ignored: list[IgnoredSettings] = []
        env_file = _usable_env_file(ignored)
        path = self.config_path
        try:
            if path is None or not path.exists():
                config = build_config({}, env_file)
            elif self.chosen or _is_users_folder(path.parent):
                config = build_config(toml.load(path), env_file)
            else:
                config = _load_untrusted(path, env_file, ignored)
        except Exception as exc:
            if path is None:
                raise
            # Never crash startup over a bad config file, but never swallow it
            # silently either: a user whose settings quietly vanish has no way
            # to find out why.
            _warn_config_skipped(path, _describe_config_failure(exc))
            config = build_config({}, env_file)
        config._ignored = tuple(ignored)
        return config


@dataclass(slots=True)
class ConfigService:
    """Workspace-aware configuration service."""

    workspace: Path
    config_path: Path | None = None

    def load(self) -> VeluneConfig:
        """Load configuration using workspace priorities."""
        resolved = self._resolve_config_path()
        return ConfigLoader(resolved, chosen=self.config_path is not None).load()

    def effective_config_path(self) -> Path | None:
        """The velune.toml these settings were actually read from, if any.

        Resolution can fall through to ``ConfigLoader``'s upward walk (and then
        to ``~/.velune/velune.toml``), so the file supplying a value may live
        well outside the workspace. Surfacing it — e.g. in ``velune config
        show`` — is the only way a user can tell *which* file won when a stray
        parent-directory config is quietly providing their defaults.
        """
        return ConfigLoader(self._resolve_config_path()).config_path

    def _resolve_config_path(self) -> Path | None:
        if self.config_path:
            return self.config_path

        workspace_config = self.workspace / "velune.toml"
        if workspace_config.exists():
            return workspace_config

        return None
