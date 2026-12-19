"""The fast paths of repository indexing must give exactly what the plain ones give.

Each optimised step is compared with a straightforward implementation of the same rule, on input
chosen to hit the places where a shortcut could diverge.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from velune.repository.cognition import RepositoryCognitionService
from velune.repository.grapher import RepositoryGrapher
from velune.repository.incremental_indexer import IncrementalIndexer, IndexDelta
from velune.repository.parser import RepositorySnapshotParser
from velune.repository.scanner import CODE_EXTENSIONS, FilesystemScanner


def _write(root: Path, rel: str, text: str = "x = 1\n") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _link_dir(link: Path, target: Path) -> None:
    """A directory link that needs no privileges: a junction on Windows, else a symlink."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


# ── file scan ────────────────────────────────────────────────────────────────


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    for rel in (
        "b.py",
        "A.py",
        "a-b/z.py",
        "a/z.py",
        "a.b/z.py",
        "pkg/UPPER.PY",
        "pkg/notes.txt",
        "pkg/.hidden.py",
        "pkg/generated/out.py",
        "pkg/generated/keep.py",
        "node_modules/lib/index.js",
        "src/vendor/x.py",
        "src/app.min.js",
        "Ünïcode/naïve.py",
        "deploy/Dockerfile",
        "deploy/Dockerfile.dev",
        "deploy/stack.yml",
        ".venv/Dockerfile",
    ):
        _write(root, rel)
    _write(root, ".gitignore", "pkg/generated/*\n!pkg/generated/keep.py\n")
    return root


def _plain_scan(root: Path) -> list[Path]:
    scanner = FilesystemScanner(root)
    found: list[Path] = []
    scanner._recursive_scan(scanner.root_path, CODE_EXTENSIONS, found, {scanner.root_path})
    return found


def test_index_scan_matches_the_plain_walk(tree: Path) -> None:
    found = FilesystemScanner(tree).scan_code_files()
    assert found == _plain_scan(tree)
    names = {p.relative_to(tree.resolve()).as_posix() for p in found}
    assert {"A.py", "pkg/UPPER.PY", "pkg/generated/keep.py"} <= names
    assert not names & {"pkg/generated/out.py", "node_modules/lib/index.js", "src/vendor/x.py"}


def test_index_scan_matches_the_plain_walk_through_links(tree: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write(outside, "secret.py")
    _link_dir(tree / "a_link", tree / "pkg")  # sorts before its target
    _link_dir(tree / "z_link", tree / "a")  # sorts after it
    _link_dir(tree / "pkg" / "loop", tree)
    _link_dir(tree / "escape", outside)
    _link_dir(tree / "to_ignored", tree / "node_modules")

    found = FilesystemScanner(tree).scan_code_files()

    assert found == _plain_scan(tree)
    assert not any("secret" in p.name or p.name == "index.js" for p in found)
    real = [p.resolve() for p in found]
    assert len(real) == len(set(real))


def test_index_scan_never_opens_an_ignored_directory(tree: Path, monkeypatch) -> None:
    opened: list[str] = []
    real_scandir = os.scandir

    def scandir(path):
        opened.append(Path(path).name)
        return real_scandir(path)

    monkeypatch.setattr("velune.repository.scanner.os.scandir", scandir)
    FilesystemScanner(tree).scan_code_files()

    assert "pkg" in opened
    assert not {"node_modules", ".venv", "vendor"} & set(opened)


def test_layer_paths_add_infra_files_but_not_ignored_ones(tree: Path) -> None:
    paths = RepositoryCognitionService(tree)._paths_for_layer_classification(["b.py"])
    assert paths == ["b.py", "deploy/stack.yml", "deploy/Dockerfile", "deploy/Dockerfile.dev"]


# ── import graph ─────────────────────────────────────────────────────────────


def test_graph_normalises_every_spelling_of_a_path_to_one_node(tmp_path: Path) -> None:
    path = _write(tmp_path, "pkg/mod.py", "import pkg.other\n\n\ndef run():\n    pass\n")
    _write(tmp_path, "pkg/other.py")
    symbols, _ = RepositorySnapshotParser().parse(path, path.read_text(encoding="utf-8"))

    grapher = RepositoryGrapher(tmp_path)
    for rel in ("pkg/mod.py", "pkg/other.py"):
        grapher.add_file(rel, "python", 1)
    for _ in range(2):  # the second pass is answered from the memo
        for symbol in symbols:
            grapher.add_symbol(symbol)  # symbols carry absolute paths
    grapher.resolve_import_dependencies(["pkg/mod.py", "pkg/other.py"], symbols)

    files = {n for n, d in grapher.graph.nodes(data=True) if d.get("type") == "file"}
    assert files == {"pkg/mod.py", "pkg/other.py"}
    assert grapher.get_dependencies(str(path)) == ["pkg/other.py"]


# ── cached snapshots ─────────────────────────────────────────────────────────


@pytest.fixture
def service(tmp_path: Path) -> RepositoryCognitionService:
    _write(tmp_path, "one.py", "import two\n\n\ndef first():\n    pass\n")
    _write(tmp_path, "two.py", "def second():\n    pass\n")
    svc = RepositoryCognitionService(tmp_path)
    svc._seed_pipeline_cache_from_snapshot(svc.index(force=True))
    return svc


def test_a_caller_cannot_change_the_next_callers_snapshot(service) -> None:
    first = asyncio.run(service.get_snapshot_fresh())
    edges = len(first.edges)
    assert edges and first.files
    first.edges.clear()
    first.files.clear()
    first.symbols.clear()
    first.summary.clear()

    second = asyncio.run(service.get_snapshot_fresh())

    assert len(second.edges) == edges
    assert [f.path for f in second.files] == ["one.py", "two.py"]
    assert second.summary["total_files"] == 2
    assert service.get_snapshot().edges == []


def test_an_unchanged_cache_is_parsed_once(service, monkeypatch) -> None:
    asyncio.run(service.get_snapshot_fresh())
    monkeypatch.setattr(json, "load", lambda *_: pytest.fail("parsed an unchanged cache again"))
    assert len(asyncio.run(service.get_snapshot_fresh()).files) == 2


def test_a_snapshot_after_an_edit_shows_the_edit(service) -> None:
    asyncio.run(service.get_snapshot_fresh())
    _write(service.root_path, "two.py", "def second():\n    pass\n\n\ndef third():\n    pass\n")
    service._refresh_pipeline_cache_sync(IndexDelta(to_update=["two.py"]))

    snapshot = asyncio.run(service.get_snapshot_fresh())

    assert "third" in {s.name for s in snapshot.symbols}
    third = next(s for s in snapshot.symbols if s.name == "third")
    assert any(e.target == third.symbol_id for e in snapshot.edges)


def _age(path: Path) -> None:
    """Rewrite a cache as an older parser left it: no version, and a wrong name inside."""
    data = json.loads(path.read_text(encoding="utf-8"))
    for entry in data.values():
        if isinstance(entry, dict) and entry.pop("parser_version", None):
            for symbol in entry["symbols"]:
                symbol["name"] = "wrong"
    data.pop("parser_version", None)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_caches_from_an_older_parser_are_rebuilt_without_an_edit(service) -> None:
    folder = service.root_path / ".velune"
    for name in ("index_cache.json", "pipeline_cache.json", "index_state.json"):
        _age(folder / name)
    later = RepositoryCognitionService(service.root_path)
    assert later.get_snapshot() is None

    # The background engine: every file counts as updated, so stale graph nodes get replaced.
    indexer = IncrementalIndexer(service.root_path, service._state_path)
    delta = asyncio.run(indexer.compute_delta())
    assert (delta.to_add, sorted(delta.to_update)) == ([], ["one.py", "two.py"])
    asyncio.run(indexer.apply_delta(delta))
    assert asyncio.run(indexer.compute_delta()).is_empty

    # A prompt: indexes again by itself, then is served from the cache.
    for _ in range(2):
        snapshot = asyncio.run(later.get_snapshot_fresh())
        assert {"first", "second"} <= {s.name for s in snapshot.symbols}
        assert "wrong" not in {s.name for s in snapshot.symbols}
        assert [e.target for e in snapshot.edges if e.edge_type == "imports"] == ["two.py"]
    assert (later.pipeline_cache_misses, later.pipeline_cache_hits) == (1, 1)


def test_a_failed_pipeline_save_keeps_the_last_good_file(service, monkeypatch) -> None:
    path = service._pipeline_cache_path
    before = path.read_bytes()

    def refuse(*_args, **_kwargs):
        raise PermissionError("held open")

    monkeypatch.setattr("velune.repository.index_state._replace_with_retry", refuse)
    service._save_pipeline_cache({"edges": []})

    assert path.read_bytes() == before
    assert not list(path.parent.glob("*.tmp"))


# ── symbols ──────────────────────────────────────────────────────────────────


def test_symbols_match_a_walk_of_the_whole_tree(monkeypatch) -> None:
    """The visitor skips expressions; visiting them as well must add nothing."""
    import ast

    from velune.repository import parser as parser_mod

    sources = sorted(Path(parser_mod.__file__).parent.glob("*.py"))
    parser = RepositorySnapshotParser()
    texts = [(path, path.read_text(encoding="utf-8")) for path in sources]
    fast = [parser._parse_python_ast(path, code) for path, code in texts]
    shared = [parser._parse_python_ast(path, code, ast.parse(code)) for path, code in texts]

    monkeypatch.setattr(parser_mod, "child_statements", ast.iter_child_nodes)
    plain = [parser._parse_python_ast(path, code) for path, code in texts]

    assert fast == plain == shared
    assert sum(len(symbols) for symbols, _ in fast) > 200


# ── API map ──────────────────────────────────────────────────────────────────

_PY_API = """
@router.get("/users/{id}")
async def read_user(id): ...
@app.route('/flask/<int:n>', methods=['GET', 'POST'])
def flask_view(n): ...
rows = session.query(User).all()
db.session.add(x)
q = select(Order)
Post.objects.filter(a=1)
Post .objects .bulk_create (xs)
cur.execute("SELECT * FROM accounts")
cur.execute('delete from logs')
text = "select a colour"
"""
_JS_API = """
export const Users = () => {
  fetch('/api/users'); fetch(`/api/users/${id}`);
  axios.post('/api/orders', body); axios.get(`/api/orders/${id}`)
  useSWR('/api/me'); useQuery(['me', '/api/me'])
  prisma.user.findMany({}); User.findByIdAndUpdate(1); Order.countDocuments()
  Thing.insertMany([]); Thing.deleteOne({}); Thing.aggregate([]); Thing.updateOne({})
}
router.post('/orders', create); app.use('/x', y)
"""


def test_api_map_matches_searching_every_line_with_every_pattern(tmp_path, monkeypatch) -> None:
    from velune.repository import api_mapper

    rels = []
    # Whole files, then one file per line, so that each pattern is also met on its own.
    for stem, ext, text in (("api", ".py", _PY_API), ("view", ".ts", _JS_API)):
        for i, chunk in enumerate([text, *text.strip().splitlines()]):
            rels.append(f"{stem}{i}{ext}")
            _write(tmp_path, rels[-1], chunk)
    for rel, text in (
        ("shop/urls.py", "urlpatterns = [path('orders/<int:pk>', v), url(r'^old$', v)]\n"),
        ("web/app/api/users/[id]/route.ts", "export async function GET(r) {}\n"),
        ("split.py", "session.\nquery(User)\n'\nSELECT x'\nAxObjects.y\n"),
        ("quiet.py", "def nothing():\n    return 1\n"),
    ):
        _write(tmp_path, rel, text)
        rels.append(rel)

    fast = api_mapper.APIMapper(tmp_path).build_map(rels)
    monkeypatch.setattr(api_mapper, "_occurs", lambda *_: True)
    plain = api_mapper.APIMapper(tmp_path).build_map(rels)

    assert fast == plain
    assert {r.framework for r in fast.routes} == {"fastapi", "flask", "express", "django", "nextjs"}
    assert {q.orm for q in fast.db_queries} == {
        "prisma",
        "sqlalchemy",
        "django",
        "mongoose",
        "raw_sql",
    }
    assert len(fast.frontend_calls) >= 6


def _saved_imports(service: RepositoryCognitionService) -> list[tuple[str, str]]:
    cache = service._load_pipeline_cache()
    assert cache is not None
    return sorted(
        (e.source, e.target) for e in service._edges_of(cache) if e.edge_type == "imports"
    )


@pytest.mark.parametrize("edited", ["a.py", "b.py"])
def test_first_edit_after_a_restart_keeps_the_whole_import_graph(
    tmp_path: Path, edited: str
) -> None:
    _write(tmp_path, "a.py")
    for name in ("b.py", "c.py", "d.py"):
        _write(tmp_path, name, "import a\n")
    first = RepositoryCognitionService(tmp_path)
    first.index(force=True)
    asyncio.run(first.get_snapshot_fresh())
    before = _saved_imports(first)
    assert before == [("b.py", "a.py"), ("c.py", "a.py"), ("d.py", "a.py")]

    # A new process: the caches are on disk, the graph is not in memory.
    restarted = RepositoryCognitionService(tmp_path)
    _write(tmp_path, edited, (tmp_path / edited).read_text(encoding="utf-8") + "y = 2\n")
    asyncio.run(restarted.refresh_pipeline_cache(IndexDelta(to_update=[edited])))
    assert _saved_imports(restarted) == before

    # And it is the same graph a full index of the edited tree would give.
    full = RepositoryCognitionService(tmp_path)
    full.index(force=True)
    assert set(restarted.grapher.graph.edges()) == set(full.grapher.graph.edges())


def test_every_kind_of_edit_leaves_the_import_graph_a_full_build_would_give(
    tmp_path: Path,
) -> None:
    """Including imports *of* the changed file, which belong to files that did not change."""
    _write(tmp_path, "a.py")
    _write(tmp_path, "b.py", "import a\nimport later\n")
    _write(tmp_path, "c.py", "import a\nimport b\n")
    _write(tmp_path, "plugins/one.py")
    _write(tmp_path, "load.py", "import importlib\nimportlib.import_module(f'plugins.{name}')\n")
    service = RepositoryCognitionService(tmp_path)
    service.index(force=True)
    asyncio.run(service.get_snapshot_fresh())

    def check(delta: IndexDelta) -> list[tuple[str, str, str]]:
        asyncio.run(service.refresh_pipeline_cache(delta))
        cache = service._load_pipeline_cache()
        assert cache is not None
        full = RepositoryCognitionService(tmp_path)
        full.index(force=True)
        want = sorted(
            (src, tgt, data["edge_type"]) for src, tgt, data in full.grapher.graph.edges(data=True)
        )
        got = sorted((e.source, e.target, e.edge_type) for e in service._edges_of(cache))
        assert got == want
        return [e for e in got if e[2].startswith("imports")]

    _write(tmp_path, "a.py", "x = 2\n")
    edges = check(IndexDelta(to_update=["a.py"]))
    assert ("b.py", "a.py", "imports") in edges and ("c.py", "a.py", "imports") in edges
    assert ("load.py", "plugins/one.py", "imports_dynamic") in edges

    _write(tmp_path, "later.py")
    _write(tmp_path, "plugins/two.py")
    edges = check(IndexDelta(to_add=["later.py", "plugins/two.py"]))
    assert ("b.py", "later.py", "imports") in edges
    assert ("load.py", "plugins/two.py", "imports_dynamic") in edges

    _write(tmp_path, "c.py", "import a\n")
    assert ("c.py", "b.py", "imports") not in check(IndexDelta(to_update=["c.py"]))

    (tmp_path / "a.py").unlink()
    assert not [e for e in check(IndexDelta(to_remove=["a.py"])) if "a.py" in e]
