"""AI-optimized query interface for the Repository Knowledge Graph.

Provides higher-level queries that return structured context ready for
insertion into an LLM prompt. Methods here must be fast (sub-50 ms on
typical repos) and return well-bounded results.
"""

from __future__ import annotations

import logging

from velune.knowledge.graph import KnowledgeGraph
from velune.knowledge.schemas import KnowledgeNode

logger = logging.getLogger("velune.knowledge.query")


class KnowledgeQuery:
    """Higher-level AI-optimized queries over a KnowledgeGraph.

    Wraps the low-level graph I/O in domain-meaningful calls whose
    return types are directly usable by context assembly pipelines.
    """

    def __init__(self, graph: KnowledgeGraph) -> None:
        self._graph = graph

    async def find_by_label(self, label: str) -> list[KnowledgeNode]:
        """Case-insensitive prefix search over node labels.

        Implemented with SQLite LIKE for simplicity; fast enough for
        interactive completion (<5k nodes is the common case).
        """

        pattern = f"{label.lower()}%"
        async with self._graph._read() as conn:  # noqa: SLF001
            cursor = await conn.execute(
                "SELECT * FROM kg_nodes WHERE LOWER(label) LIKE ? LIMIT 50",
                (pattern,),
            )
            rows = await cursor.fetchall()
        from velune.knowledge.graph import _row_to_node

        return [_row_to_node(r) for r in rows]

    async def summary_text(self) -> str:
        """One-paragraph natural language summary of the graph for use in a system prompt."""
        stats = await self._graph.stats()
        if stats.node_count == 0:
            return "No repository knowledge graph available. Run /cognition to index the workspace."
        return (
            f"Repository knowledge graph: {stats.file_count} files, "
            f"{stats.symbol_count} symbols ({stats.node_count} total nodes, "
            f"{stats.edge_count} relationships). "
            f"Root: {stats.root_path or 'unknown'}."
        )
