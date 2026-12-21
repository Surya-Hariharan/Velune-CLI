from velune.kernel.bootstrap import RuntimeEnvironment, SubsystemModule


def _create_sqlite_pool(env: RuntimeEnvironment):
    from velune.core.paths import cognitive_db_path, migrate_legacy_storage
    from velune.memory.storage.sqlite_pool import SQLiteConnectionPool

    # One-time relocation of any pre-existing in-workspace (cloud-synced) data.
    migrate_legacy_storage(env.workspace)
    pool = SQLiteConnectionPool(cognitive_db_path(env.workspace))
    return pool


def _create_code_vector_connection(env: RuntimeEnvironment):
    from velune.core.paths import qdrant_store_path
    from velune.memory.tiers.semantic import CodeVectorConnection

    return CodeVectorConnection(path=str(qdrant_store_path(env.workspace)))


def _create_lancedb_store(env: RuntimeEnvironment):
    from velune.core.paths import lancedb_store_path
    from velune.memory.storage.lancedb_store import LanceDBStore

    return LanceDBStore(lancedb_store_path(env.workspace))


def _create_embedding_pipeline(env: RuntimeEnvironment):
    from velune.memory.embedding_pipeline import EmbeddingPipeline

    store = env.container.get("runtime.lancedb_store")
    try:
        provider_registry = env.container.get("runtime.provider_registry")
        provider = provider_registry.get("ollama") if provider_registry else None
    except Exception:
        provider = None

    return EmbeddingPipeline(provider, store)


def _create_semantic_memory_lance(env: RuntimeEnvironment):
    from velune.memory.tiers.semantic import SemanticMemory

    store = env.container.get("runtime.lancedb_store")
    pipeline = env.container.get("runtime.embedding_pipeline")
    return SemanticMemory(store, pipeline)


def _create_episodic_session_memory(env: RuntimeEnvironment):
    from velune.memory.tiers.episodic import EpisodicMemory

    pool = env.container.get("runtime.sqlite_pool")
    return EpisodicMemory(pool)


def _optional(env: RuntimeEnvironment, key: str):
    return env.container.get(key) if env.container.has(key) else None


def _create_memory_store(env: RuntimeEnvironment):
    from velune.core.paths import user_memory_db_path
    from velune.memory.storage.sqlite_pool import SQLiteConnectionPool
    from velune.memory.store import MemoryStore

    episodic = env.container.get("runtime.episodic_session_memory")
    store = MemoryStore(
        env.container.get("runtime.sqlite_pool"),
        SQLiteConnectionPool(user_memory_db_path()),
        episodic=episodic,
        semantic=env.container.get("runtime.semantic_memory_lance"),
        firewall=_optional(env, "runtime.firewall"),
        workspace_root=str(env.workspace),
    )

    async def still_stored(item_id: str) -> bool:
        if item_id.startswith("p-"):
            return await store.exists(item_id)
        return bool(await episodic.get_turns([item_id]))

    env.container.get("runtime.embedding_pipeline").still_stored = still_stored
    return store


def _create_memory_lifecycle(env: RuntimeEnvironment):
    from velune.memory.lifecycle import MemoryLifecycleManager

    return MemoryLifecycleManager(
        episodic_memory=env.container.get("runtime.episodic_session_memory"),
        semantic_memory=env.container.get("runtime.semantic_memory_lance"),
        embedding_pipeline=env.container.get("runtime.embedding_pipeline"),
        store=env.container.get("runtime.memory_store"),
        kg_query=_optional(env, "runtime.knowledge_query"),
    )


MEMORY_MODULES = [
    SubsystemModule(
        name="sqlite_pool",
        factory=_create_sqlite_pool,
        container_key="runtime.sqlite_pool",
        lifecycle_key="sqlite_pool",  # pool.initialize() → pool.startup()
    ),
    SubsystemModule(
        # Qdrant connection for code/repository vector search (used by
        # HybridRetriever) — not a conversational memory tier. Renamed from
        # "semantic_memory" alongside CodeVectorConnection (see
        # velune.memory.tiers.semantic) specifically so this can no longer be
        # mistaken for a second, competing implementation of
        # "runtime.semantic_memory_lance" (the real one, LanceDB-backed).
        name="code_vector_client",
        factory=_create_code_vector_connection,
        container_key="runtime.code_vector_client",
    ),
    SubsystemModule(
        name="lancedb_store",
        factory=_create_lancedb_store,
        container_key="runtime.lancedb_store",
        lifecycle_key="lancedb_store",  # calls LanceDBStore.initialize()
    ),
    SubsystemModule(
        name="embedding_pipeline",
        factory=_create_embedding_pipeline,
        container_key="runtime.embedding_pipeline",
        lifecycle_key="embedding_pipeline",  # calls EmbeddingPipeline.initialize()
        dependencies=["runtime.lancedb_store"],
    ),
    SubsystemModule(
        name="semantic_memory_lance",
        factory=_create_semantic_memory_lance,
        container_key="runtime.semantic_memory_lance",
        dependencies=["runtime.lancedb_store", "runtime.embedding_pipeline"],
    ),
    SubsystemModule(
        name="episodic_session_memory",
        factory=_create_episodic_session_memory,
        container_key="runtime.episodic_session_memory",
        lifecycle_key="episodic_session_memory",  # calls EpisodicMemory.initialize()
        dependencies=["runtime.sqlite_pool"],
    ),
    SubsystemModule(
        name="memory_store",
        factory=_create_memory_store,
        container_key="runtime.memory_store",
        lifecycle_key="memory_store",  # prepares the tables, opens the user database
        dependencies=[
            "runtime.sqlite_pool",
            "runtime.episodic_session_memory",
            "runtime.semantic_memory_lance",
            "runtime.embedding_pipeline",
        ],
    ),
    SubsystemModule(
        name="memory_lifecycle",
        factory=_create_memory_lifecycle,
        container_key="runtime.memory_lifecycle",
        dependencies=[
            "runtime.episodic_session_memory",
            "runtime.semantic_memory_lance",
            "runtime.embedding_pipeline",
            "runtime.memory_store",
            "runtime.knowledge_query",
        ],
    ),
]
