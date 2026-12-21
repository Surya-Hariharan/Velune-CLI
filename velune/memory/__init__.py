"""What Velune remembers between turns and sessions.

* :class:`~velune.memory.store.MemoryStore` — explicit memories, for one project or for all.
* :class:`~velune.memory.tiers.episodic.EpisodicMemory` — recorded turns of past sessions.
* :class:`~velune.memory.lifecycle.MemoryLifecycleManager` — records turns, recalls both, and
  reports on the stores.

The conversation in progress is not here: it is ``VeluneREPL._conversation``.
"""

from velune.memory.lifecycle import MemoryLifecycleManager
from velune.memory.store import Memory, MemoryRejected, MemoryStore
from velune.memory.tiers.episodic import EpisodicMemory
from velune.memory.tiers.semantic import CodeVectorConnection

__all__ = [
    # Qdrant connection for code search, not conversational memory (that is SemanticMemory).
    "CodeVectorConnection",
    "EpisodicMemory",
    "Memory",
    "MemoryLifecycleManager",
    "MemoryRejected",
    "MemoryStore",
]
