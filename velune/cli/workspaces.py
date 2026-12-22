"""Multi-project workspace registry and live workspace switching.

Each project Velune opens becomes a persistent *workspace*: its cognitive
core (SQLite), vector stores, sessions, and repository graph are already
isolated per-workspace on disk via :func:`velune.core.paths.workspace_storage_dir`.
This module adds the two missing pieces:

* :class:`WorkspaceRegistry` — a small JSON index at
  ``~/.velune/workspaces.json`` remembering every project Velune has worked
  in (name, path, last opened, detected project type, git status) so the
  ``/project`` picker can list and reopen them instantly.

* :func:`switch_workspace` — rebinds all workspace-scoped runtime services
  (storage pools, memory tiers, repository cognition) to a new root *inside
  the running process*, using the same module factories that built them at
  bootstrap. Old storage handles are shut down first so no connections leak.
  Cross-project memory bleed is prevented structurally: every store opens
  under the new workspace's own storage directory.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

_log = logging.getLogger("velune.cli.workspaces")

DEFAULT_REGISTRY_PATH = Path.home() / ".velune" / "workspaces.json"

# Container keys whose instances are bound to a workspace root and must be
# rebuilt on switch. Anything not listed here (providers, model registry,
# council, hardware profile) is workspace-independent and survives untouched —
# that is what makes switching fast.
_WORKSPACE_SCOPED_KEYS = frozenset(
    {
        "runtime.sqlite_pool",
        "runtime.code_vector_client",
        "runtime.lancedb_store",
        "runtime.embedding_pipeline",
        "runtime.semantic_memory_lance",
        "runtime.episodic_session_memory",
        "runtime.memory_store",
        "runtime.memory_lifecycle",
        "runtime.repository_cognition",
        # The tools, the command sandbox, retrieval and the knowledge graph all
        # capture the workspace root when they are built. Left alone they keep
        # searching, running commands in and indexing the previous project while
        # the permission boundary (rebuilt from ``runtime.workspace``) already
        # points at the new one.
        "runtime.execution_executor",
        "runtime.knowledge_graph",
        "runtime.knowledge_query",
        "runtime.retrieval",
        "runtime.intelligence_engine",
        "runtime.tool_registry",
    }
)

# Of the above, the ones whose old instance is bound to the previous project's files,
# commands or index. If one of these cannot be rebuilt for the new workspace it is
# retired (set to ``None``, which every consumer already tolerates) rather than left
# running against the project the user just left.
_RETIRE_ON_FAILURE = frozenset(
    {
        "runtime.execution_executor",
        "runtime.knowledge_graph",
        "runtime.knowledge_query",
        "runtime.retrieval",
        "runtime.intelligence_engine",
        "runtime.tool_registry",
    }
)


@dataclass(slots=True)
class WorkspaceInfo:
    """One registered project workspace."""

    name: str
    path: str
    last_opened: str
    is_git: bool = False
    project_type: str | None = None
    # Strictly-increasing tiebreaker for recency ordering. `last_opened` alone
    # is not reliable: two `register()`/`touch()` calls in quick succession can
    # land in the same clock tick on coarser system clocks, and a stable sort
    # over equal timestamps would then fall back to dict insertion order
    # (oldest-first) instead of true recency.
    seq: int = 0


class WorkspaceRegistry:
    """Persistent index of every project workspace Velune has opened."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_REGISTRY_PATH
        self._entries: dict[str, WorkspaceInfo] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for raw in data.get("workspaces", []):
                known = set(WorkspaceInfo.__dataclass_fields__)
                info = WorkspaceInfo(**{k: v for k, v in raw.items() if k in known})
                self._entries[self._key(info.path)] = info
        except Exception as exc:
            _log.warning("Could not load workspace registry: %s", exc)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"workspaces": [asdict(w) for w in self._entries.values()]}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _key(path: str | Path) -> str:
        try:
            return str(Path(path).resolve()).lower()
        except Exception:
            return str(path).lower()

    # ── Public API ───────────────────────────────────────────────────────

    def _next_seq(self) -> int:
        return max((info.seq for info in self._entries.values()), default=0) + 1

    def register(self, path: Path) -> WorkspaceInfo:
        """Register (or refresh) *path* as a known project workspace."""
        resolved = path.resolve()
        info = WorkspaceInfo(
            name=resolved.name or str(resolved),
            path=str(resolved),
            # Microsecond precision so "most recent" ordering (used by
            # `workspace resume` and the `/project` picker) stays deterministic
            # even when several workspaces are touched within the same second.
            # Display slices this to the minute, so the extra precision is unseen.
            last_opened=datetime.now().isoformat(timespec="microseconds"),
            is_git=(resolved / ".git").exists(),
            project_type=self._detect_project_type(resolved),
            seq=self._next_seq(),
        )
        self._entries[self._key(resolved)] = info
        self._save()
        return info

    def touch(self, path: Path) -> None:
        """Update the last-opened timestamp, registering if unknown."""
        key = self._key(path)
        if key in self._entries:
            self._entries[key].last_opened = datetime.now().isoformat(timespec="microseconds")
            self._entries[key].seq = self._next_seq()
            self._save()
        else:
            self.register(path)

    def get(self, path: Path) -> WorkspaceInfo | None:
        return self._entries.get(self._key(path))

    def find_by_name(self, name: str) -> WorkspaceInfo | None:
        lowered = name.lower()
        for info in self._entries.values():
            if info.name.lower() == lowered:
                return info
        return None

    def list(self) -> list[WorkspaceInfo]:
        """All workspaces, most recently opened first; prunes deleted paths.

        Sorts by `seq` first (a strictly-increasing counter, immune to clock
        resolution) and falls back to `last_opened` to order legacy entries
        loaded from a registry written before `seq` existed (they all default
        to 0 and tie).
        """
        alive = [w for w in self._entries.values() if Path(w.path).exists()]
        return sorted(alive, key=lambda w: (w.seq, w.last_opened), reverse=True)

    def remove(self, name: str) -> bool:
        info = self.find_by_name(name)
        if info is None:
            return False
        self._entries.pop(self._key(info.path), None)
        self._save()
        return True

    @staticmethod
    def _detect_project_type(path: Path) -> str | None:
        try:
            from velune.repository.project_type import ProjectTypeDetector

            profile = ProjectTypeDetector().detect(path)
            if profile is None:
                return None
            if isinstance(profile, dict):
                return profile.get("display_name")
            return getattr(profile, "display_name", None)
        except Exception:
            return None


def _load_workspace_config(container: Any, workspace: Path, notes: list[str]) -> None:
    """Replace the settings with *workspace*'s own, as launching there would.

    A file given with ``--config`` was chosen for the whole session and stays.
    """
    from velune.kernel.config import ConfigLoader, ConfigService

    try:
        if container.has("runtime.config_path") and container.get("runtime.config_path"):
            return
        # The nearest velune.toml above the workspace, else the user's, else defaults.
        # ConfigLoader's own search starts from the launch folder, which would hand the
        # new project the old one's file.
        folders = [workspace, *workspace.parents, Path.home() / ".velune"]
        path = next(
            (f / "velune.toml" for f in folders if (f / "velune.toml").is_file()),
            workspace / "velune.toml",
        )
        container.register_instance("runtime.config", ConfigLoader(path).load())
        container.register_instance("runtime.config_service", ConfigService(workspace=workspace))
    except Exception as exc:
        _log.warning("Workspace switch: could not load settings: %s", exc)
        notes.append("warning: kept the previous project's settings")


async def switch_workspace(container: Any, new_workspace: Path) -> list[str]:
    """Rebind all workspace-scoped services to *new_workspace* in place.

    Returns human-readable notes about what happened (for the REPL to show).
    The sequence is: close old storage handles → hot-swap rebuilt services →
    initialize the new ones. Failures on individual optional services are
    logged and reported, never fatal — the switch always completes with the
    container in a consistent state for the new root.
    """
    notes: list[str] = []
    new_workspace = new_workspace.resolve()

    # 1. Shut down old storage-owning services so file handles and worker
    #    tasks never leak across workspaces.
    #    The intelligence engine goes first: its background tasks write to the
    #    graph, cognition and stores that are shut down or replaced below.
    for key in (
        "runtime.intelligence_engine",
        "runtime.memory_store",
        "runtime.embedding_pipeline",
        "runtime.lancedb_store",
        "runtime.sqlite_pool",
    ):
        try:
            if container.has(key):
                old = container.get(key)
                if hasattr(old, "shutdown"):
                    await old.shutdown()
        except Exception as exc:
            _log.warning("Shutdown of %s during workspace switch failed: %s", key, exc)
            notes.append(f"warning: {key} did not shut down cleanly")

    #    The command sandbox may be a Docker container; the executor is about to be
    #    replaced, so stop its sandbox or every switch leaks one. The executor's own
    #    shutdown does it off the event loop (``docker stop`` can take 10s+), bounded,
    #    and exactly once -- if the rebuild below fails the old executor stays
    #    registered with the lifecycle, and exit must not stop its sandbox again.
    try:
        if container.has("runtime.execution_executor"):
            old_executor = container.get("runtime.execution_executor")
            if callable(getattr(old_executor, "shutdown", None)):
                await old_executor.shutdown()
            else:
                old_sandbox = getattr(old_executor, "sandbox", None)
                if old_sandbox is not None and callable(getattr(old_sandbox, "stop", None)):
                    old_sandbox.stop()
    except Exception as exc:
        _log.warning("Stopping the previous command sandbox failed: %s", exc)
        notes.append("warning: previous command sandbox did not stop cleanly")

    # 2. Rebind the workspace root itself.
    container.register_instance("runtime.workspace", new_workspace)
    _load_workspace_config(container, new_workspace, notes)

    # 3. Rebuild workspace-scoped modules with the same factories used at
    #    bootstrap, in their declared dependency order.
    from velune.execution.subsystems import EXECUTION_MODULES
    from velune.intelligence.subsystems import INTELLIGENCE_MODULES
    from velune.kernel.bootstrap import RuntimeEnvironment
    from velune.kernel.lifecycle import ComponentStatus
    from velune.knowledge.subsystems import KNOWLEDGE_MODULES
    from velune.memory.subsystems import MEMORY_MODULES
    from velune.repository.subsystems import REPOSITORY_MODULES
    from velune.retrieval.subsystems import RETRIEVAL_MODULES
    from velune.tools.subsystems import TOOL_MODULES

    lifecycle = container.get("runtime.lifecycle")
    env = RuntimeEnvironment(
        workspace=new_workspace,
        config=container.get("runtime.config"),
        container=container,
        lifecycle=lifecycle,
    )

    # Concatenation order is dependency order: retrieval needs the vector client
    # (memory), the engine needs cognition/graph/retrieval, the tools need the
    # executor.
    modules = (
        MEMORY_MODULES
        + REPOSITORY_MODULES
        + EXECUTION_MODULES
        + KNOWLEDGE_MODULES
        + RETRIEVAL_MODULES
        + INTELLIGENCE_MODULES
        + TOOL_MODULES
    )
    rebuilt = 0
    for module in modules:
        if module.container_key not in _WORKSPACE_SCOPED_KEYS:
            continue
        try:
            instance = module.factory(env)
            container.hot_swap(module.container_key, instance)
            if hasattr(instance, "initialize"):
                await instance.initialize()
            if module.lifecycle_key and instance is not None:
                # Track the new instance so exit shuts it down, not the one just replaced.
                lifecycle.register(module.lifecycle_key, instance)
                lifecycle.set_status(module.lifecycle_key, ComponentStatus.HEALTHY)
            rebuilt += 1
        except Exception as exc:
            _log.warning("Workspace switch: module '%s' failed to rebuild: %s", module.name, exc)
            notes.append(f"warning: {module.name} unavailable in this workspace")
            if module.container_key in _RETIRE_ON_FAILURE:
                container.hot_swap(module.container_key, None)

    notes.insert(0, f"{rebuilt} workspace services rebound")
    return notes
