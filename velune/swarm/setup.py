"""Build what a swarm run needs from the runtime container.

Shared by every entry point: ``/review`` in the REPL, ``velune ask``,
``velune run`` and the MCP council tool. The container is
always passed in.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from velune.permissions import ExecutionMode
from velune.swarm.agent import AgentEnv, ModelChoice
from velune.swarm.library import Skill, SkillLibrary
from velune.swarm.run import SwarmOutcome, SwarmSettings, run_swarm

_log = logging.getLogger("velune.swarm.setup")

SNAPSHOT_TIMEOUT_S = 5.0  # a cold repository index must not hold up a run
CONTEXT_TOKENS = 6_000  # repository summary given to every agent


def _optional(container: Any, key: str) -> Any:
    try:
        return container.get(key)
    except Exception:
        return None


def workspace_of(container: Any) -> Path:
    workspace = _optional(container, "runtime.workspace")
    return Path(workspace) if workspace else Path.cwd()


def runs_root(workspace: Path) -> Path:
    from velune.core.paths import workspace_storage_dir

    return workspace_storage_dir(workspace) / "runs"


def pick_model(container: Any, preferred: Any = None) -> tuple[Any, Any]:
    """The model and provider to run with: *preferred* if usable, else the first usable one.

    *preferred* is anything with ``provider_id`` and ``model_id`` (the saved
    default model). Returns ``(None, None)`` when nothing can be used.
    """
    from velune.models.identity import same_model
    from velune.models.registry import model_usable
    from velune.providers.registry import provider_for

    models = _optional(container, "runtime.model_registry")
    providers = _optional(container, "runtime.provider_registry")
    if models is None or providers is None:
        return None, None
    candidates = list(models.list_all())
    if preferred is not None:
        candidates.sort(key=lambda m: not same_model(m, preferred))
    for model in candidates:
        if not model_usable(model, providers):
            continue
        provider = provider_for(providers, model)
        if provider is not None:
            return model, provider
    return None, None


def supports_tools(provider: Any) -> bool:
    try:
        return bool(getattr(provider.get_capabilities(), "supports_function_calling", False))
    except Exception:
        return False


def swarm_settings(config: Any, model: Any) -> SwarmSettings:
    """Settings from the ``[swarm]`` section; one agent at a time on a local model server."""
    from velune.kernel.config import SwarmConfig

    cfg = getattr(config, "swarm", None) or SwarmConfig()
    local = bool(getattr(model, "is_local", False))
    return SwarmSettings(
        max_seconds=cfg.max_seconds,
        max_calls=cfg.max_calls,
        max_tokens=cfg.max_tokens,
        turns_per_agent=cfg.turns_per_agent,
        parallel=cfg.parallel_local if local else cfg.parallel_cloud,
        parallel_cloud=cfg.parallel_cloud,
        parallel_local=cfg.parallel_local,
    )


def find_model(container: Any, ref: str) -> tuple[Any, Any, str]:
    """``(model, provider, problem)`` for a ``"provider/model"`` reference.

    *model* is None when the reference names no known model. *problem* says why
    the reference cannot be used right now ("" when it can).
    """
    from velune.models.registry import model_usable, select_model
    from velune.providers.registry import provider_for

    provider_id, _, model_id = ref.partition("/")
    models = _optional(container, "runtime.model_registry")
    providers = _optional(container, "runtime.provider_registry")
    model = None
    if models is not None and provider_id and model_id:
        found = select_model(models, ref)
        if found.ambiguous:
            return None, None, "is on several servers; use one of: " + ", ".join(found.refs)
        model = found.model
    if model is None:
        return None, None, "is not a known model (write it as provider/model; see /models)"
    try:
        usable = providers is not None and model_usable(model, providers)
        provider = provider_for(providers, model) if usable else None
    except Exception as exc:
        _log.debug("Provider for %s unavailable: %s", ref, exc)
        provider = None
    return model, provider, "" if provider is not None else "is not available right now"


def role_models(
    container: Any, config: Any, tools_for: Callable[[Any, Any], bool]
) -> dict[str, ModelChoice]:
    """``[swarm.models]``, resolved. *tools_for* says whether a model may use tools."""
    configured = getattr(getattr(config, "swarm", None), "models", None) or {}
    choices: dict[str, ModelChoice] = {}
    for role, ref in configured.items():
        model, provider, problem = find_model(container, ref)
        if problem:
            choices[role.lower()] = ModelChoice(ref, problem=problem)
            continue
        choices[role.lower()] = ModelChoice(
            ref,
            provider=provider,
            model_id=model.model_id,
            context_window=int(getattr(model, "context_length", 0) or 32_768),
            tools=tools_for(model, provider),
            local=bool(getattr(model, "is_local", False)),
        )
    return choices


async def repository_summary(container: Any, max_tokens: int = CONTEXT_TOKENS) -> str:
    """A short repository summary, wrapped as untrusted content ("" if unavailable)."""
    summary, _drift = await repository_texts(container, max_tokens)
    return summary


async def agent_context(container: Any) -> str:
    """Project instructions, the user's pinned memories, then the repository summary."""
    from velune.cli.handlers.prompt_context import pinned_memories
    from velune.context.instructions import load_project_instructions

    instructions = load_project_instructions(workspace_of(container))
    pinned = await pinned_memories(container)
    summary = await repository_summary(container)
    return "\n\n".join(part for part in (instructions.text, pinned, summary) if part)


def only_local_models(container: Any) -> bool:
    """True when a council run would use local models alone, whatever role an agent has.

    Turns recorded with a local model may be recalled only then.
    """
    try:
        model, _ = pick_model(container)
        if model is None or not getattr(model, "is_local", False):
            return False
        swarm = getattr(_optional(container, "runtime.config"), "swarm", None)
        for ref in dict(getattr(swarm, "models", None) or {}).values():
            role_model, _, _ = find_model(container, ref)
            if role_model is None or not getattr(role_model, "is_local", False):
                return False
    except Exception:
        return False
    return True


async def repository_texts(container: Any, max_tokens: int) -> tuple[str, str]:
    """The repository summary and architectural-drift notes, each wrapped as untrusted.

    Reads the repository cache (a full index only on a cold start, bounded by a
    timeout). Text that looks like an injection is neutralized, never refused.
    Either part is "" when unavailable.
    """
    service = _optional(container, "runtime.repository_cognition")
    if not service:
        return "", ""
    try:
        fresh = getattr(service, "get_snapshot_fresh", None)
        if fresh is not None:
            snapshot = await asyncio.wait_for(fresh(), timeout=SNAPSHOT_TIMEOUT_S)
        else:
            snapshot = service.get_snapshot()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # includes the timeout: the run goes on without it
        _log.debug("Repository snapshot unavailable: %s", exc)
        return "", ""
    if snapshot is None:
        return "", ""
    try:
        from velune.repository.context_builder import WorkspaceContextBuilder

        text, drift = WorkspaceContextBuilder().build(
            snapshot,
            delta=None,
            max_snapshot_tokens=max_tokens,
            api_map=getattr(snapshot, "api_map", None),
        )
    except Exception as exc:
        _log.debug("Repository summary failed: %s", exc)
        return "", ""
    return (
        wrap_untrusted(container, "repository_context", text) if text else "",
        wrap_untrusted(container, "architectural_drift", drift) if drift else "",
    )


def wrap_untrusted(container: Any, name: str, content: str) -> str:
    """Mark workspace text as data, neutralizing anything that looks like an injection."""
    firewall = _optional(container, "runtime.firewall")
    if firewall is None:
        from velune.cognition.firewall import CognitiveFirewall

        firewall = CognitiveFirewall()
    try:
        scan = firewall.scan_file_for_injection(name, content)
        if scan.get("quarantined"):
            content = scan.get("neutralized_content", "")
        return firewall.wrap_workspace_content(name, content)
    except Exception:
        return content


def load_library(container: Any, plugin_skills: list | None = None) -> SkillLibrary:
    from velune.core import trust

    workspace = workspace_of(container)
    try:
        trusted = bool(trust.is_trusted(workspace))
    except Exception:
        trusted = False
    return SkillLibrary.load(
        workspace=workspace, trusted=trusted, plugin_skills=plugin_skills or []
    )


async def run_headless(
    container: Any,
    task: str,
    *,
    mode: ExecutionMode = ExecutionMode.PLAN,
    skill: str | None = None,
    permission: str | None = None,
    ask: Any = None,
    max_seconds: float | None = None,
    preferred: Any = None,
    ui: Any = None,
    context: str | None = None,
    offer_integrations: bool = False,
) -> SwarmOutcome:
    """Run *task* with no screen (``velune ask``/``run``, MCP).

    *ask* answers approval requests (``(tool_name, decision) -> Approval``);
    without it anything that needs approval is refused. *context* replaces the
    repository summary (already wrapped as untrusted). Raises ``RuntimeError``
    when no model is usable and ``RouteError`` for an unknown skill or profile.
    """
    from velune.permissions.boundary import Boundary
    from velune.permissions.gate import PermissionGate
    from velune.permissions.policy import PolicyState
    from velune.tools.base.tool import ToolCallContext

    model, provider = pick_model(container, preferred)
    if model is None:
        raise RuntimeError("No usable model is configured. Run `velune models scan`.")
    workspace = workspace_of(container)
    gate = PermissionGate(state=PolicyState(), boundary=Boundary(workspace), ask=ask)
    gate.state.mode = mode
    ctx = ToolCallContext(run_id="swarm", actor="swarm", workspace=workspace)
    ctx.gate = gate
    config = _optional(container, "runtime.config")
    settings = swarm_settings(config, model)
    if max_seconds is not None:
        settings.max_seconds = min(settings.max_seconds, max_seconds)
    env = AgentEnv(
        provider=provider,
        model_id=model.model_id,
        registry=_optional(container, "runtime.tool_registry"),
        ctx=ctx,
        context=context if context is not None else await agent_context(container),
        context_window=int(getattr(model, "context_length", 0) or 32_768),
        tools=supports_tools(provider),
        local=bool(getattr(model, "is_local", False)),
        role_models=role_models(container, config, lambda _model, p: supports_tools(p)),
    )

    library = load_library(container)
    direct = False

    async def execute() -> SwarmOutcome:
        return await run_swarm(
            task,
            library,
            env,
            runs_root=runs_root(workspace),
            settings=settings,
            ui=ui,
            skill=skill,
            permission=permission,
            use_router_model=not direct,
            mode=mode,
        )

    resources = getattr(config, "resources", None)
    if not offer_integrations or not env.tools or not getattr(resources, "expose_to_model", True):
        return await execute()

    from velune.resources.manager import build_default_manager
    from velune.resources.tools import IntegrationToolSource

    manager = build_default_manager(
        config=resources.model_dump() if resources is not None else {}, workspace=workspace
    )

    # Explicit integration runs need a service operator, without a coding team's
    # repository investigation or generated subtasks. Respect explicit skills.
    if permission == "integrations" and not skill:
        direct = True
        env.context = ""
        skill = "live-integrations"
        library.skills[skill] = Skill(
            slug=skill,
            source="headless-integrations",
            name="Live integrations",
            description="Use connected services",
            triggers=(),
            team=("operator",),
            flow=(("operator",),),
            lead="operator",
            writers=(),
            default_permission="integrations",
            output="text",
            max_agents=1,
            body="Use available integrations for the requested task. Verify the results.",
            roles={"operator": "Call the service tools directly and report the observed results."},
        )

    sources: list[IntegrationToolSource] = []

    def for_agent(text: str) -> IntegrationToolSource:
        source = IntegrationToolSource(
            manager, max_tools=getattr(resources, "max_exposed_tools", 24)
        )
        source.begin_run(f"{task}\n{text}")
        sources.append(source)
        return source

    # Only agents whose permission profile includes integrations receive this source.
    # Open connections lazily and never carry a session into the next headless run.
    env.integrations = for_agent
    mcp = None
    try:
        if permission == "integrations":
            from velune.core.trust import is_trusted
            from velune.mcp.registry import MCPServerRegistry

            hosts = getattr(getattr(config, "mcp", None), "allowed_hosts", None)
            mcp = MCPServerRegistry(workspace, allowed_hosts=hosts or None)
            mcp.load_config(trusted=is_trusted(workspace))
            mcp.load_env()
            await mcp.connect_all()
            env.mcp_registry = mcp
        outcome = await execute()
        if sources and outcome.ok:
            operations = sorted(
                {op for source in sources for op in source.completed_operations}
                | (mcp.completed_operations if mcp else set())
            )
            if operations:
                evidence = "Completed Velune operations: " + ", ".join(operations)
            else:
                evidence = "No Velune integration operation succeeded. Live results are unverified."
            outcome.content += "\n\n" + evidence
            if (
                mcp
                and "context7_resolve-library-id" in mcp.completed_operations
                and "context7_query-docs" not in mcp.completed_operations
            ):
                outcome.content += (
                    "\n\nContext7 returned library matches only. No documentation was retrieved."
                )
            if mcp and mcp.documentation_links:
                outcome.content += "\n\nDocumentation returned by MCP\n" + "\n".join(
                    f"- <{url}>" for url in mcp.documentation_links
                )
        return outcome
    finally:
        if mcp:
            await mcp.disconnect_all()
        await manager.disconnect_all()
