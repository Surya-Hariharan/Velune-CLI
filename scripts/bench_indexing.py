"""Time Velune's repository-indexing stages, one by one and end to end.

    python scripts/bench_indexing.py                    # a fixed synthetic repository
    python scripts/bench_indexing.py --root .           # a copy of a real repository
    python scripts/bench_indexing.py --root . --json before.json

The corpus always lives in a temporary directory, so the ``.velune/`` folder of ``--root`` is
never written to. Rounds are interleaved (every stage once, then every stage again) so that a
slow moment on the machine does not land on one stage only. Compare minimums first: they are
the least affected by other programs.

Informational only. It is not a CI gate, because shared runners are too variable.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_WORDS = (
    "session user order token cache index graph parser config route model worker queue "
    "state event signal buffer stream result record policy scope trace budget"
).split()


def write_synthetic_repo(root: Path, modules: int, seed: int = 7) -> None:
    """A deterministic Python + TypeScript project of *modules* modules per language."""
    rng = random.Random(seed)  # noqa: S311 - reproducible test data, not security
    for n in range(modules):
        package = root / "app" / f"pkg{n % 20:02d}"
        package.mkdir(parents=True, exist_ok=True)
        (package / "__init__.py").touch()
        lines = [f'"""Module {n} — {rng.choice(_WORDS)} handling."""', "import os"]
        lines += [f"from app.pkg{rng.randrange(20):02d} import mod{rng.randrange(modules)}"] * 2
        for c in range(4):
            lines += ["", "", f"class {rng.choice(_WORDS).title()}{n}_{c}(Base):"]
            for m in range(6):
                a, b = rng.choice(_WORDS), rng.choice(_WORDS)
                lines += [
                    f"    def {a}_{b}_{m}(self, {a}: int, {b}: str) -> dict:",
                    f'        """Return the {a} for a {b}."""',
                    f"        rows = [self.{b}(x, key='{a}') for x in range({a}) if x % {m + 2}]",
                    f"        if not rows or {a} > {rng.randrange(999)}:",
                    f"            return {{'{a}': len(rows), '{b}': str({b}).strip().lower()}}",
                    f"        return dict(zip(rows, map(str, rows), strict=False), {a}={a})",
                ]
        (package / f"mod{n}.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
        web = root / "web" / f"part{n % 20:02d}"
        web.mkdir(parents=True, exist_ok=True)
        name = rng.choice(_WORDS)
        (web / f"view{n}.ts").write_text(
            f"import {{ api }} from './view{rng.randrange(modules)}';\n"
            + "".join(
                f"export async function {name}{k}(id: string) {{\n"
                f"  return fetch(`/api/{name}/${{id}}`);\n}}\n"
                for k in range(8)
            ),
            encoding="utf-8",
        )


def copy_real_repo(source: Path, root: Path) -> None:
    from velune.repository.scanner import FilesystemScanner

    for path in FilesystemScanner(source).scan_code_files():
        target = root / path.relative_to(source.resolve())
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def commit_all(root: Path) -> None:
    identity = ["-c", "user.name=bench", "-c", "user.email=bench@example.invalid"]
    for args in (["init", "-q"], ["add", "-A"], [*identity, "commit", "-qm", "corpus"]):
        subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
            cwd=root,
            check=True,
            capture_output=True,
        )


def loop_delay_ms(work: Callable[[], object]) -> dict[str, float]:
    """How late a 5 ms timer fires on the event loop while *work* runs in a thread."""
    late: list[float] = []

    async def main() -> None:
        async def tick() -> None:
            while True:
                start = time.perf_counter()
                await asyncio.sleep(0.005)
                late.append((time.perf_counter() - start - 0.005) * 1000)

        ticker = asyncio.create_task(tick())
        await asyncio.to_thread(work)
        ticker.cancel()

    asyncio.run(main())
    late.sort()
    if not late:
        return {"p95": 0.0, "max": 0.0}
    return {"p95": late[int((len(late) - 1) * 0.95)], "max": late[-1]}


def build_stages(root: Path) -> dict[str, Callable[[], object]]:
    from velune.cognition.firewall import CognitiveFirewall
    from velune.repository.analyzer import CodebaseAnalyzer
    from velune.repository.api_mapper import APIMapper
    from velune.repository.cognition import RepositoryCognitionService
    from velune.repository.file_scan import sha256_file
    from velune.repository.grapher import RepositoryGrapher
    from velune.repository.incremental_indexer import IncrementalIndexer, IndexDelta
    from velune.repository.parser import RepositorySnapshotParser
    from velune.repository.scanner import FilesystemScanner

    files = FilesystemScanner(root).scan_code_files()
    rel = [f.relative_to(root).as_posix() for f in files]
    texts = [(f, f.read_text(encoding="utf-8", errors="ignore")) for f in files]
    parser, firewall = RepositorySnapshotParser(), CognitiveFirewall()
    symbols = [s for f, code in texts for s in parser.parse(f, code)[0]]
    # The service of a running session. "cold index" replaces it with the one that did the
    # indexing: its import graph is in memory, and an edit has to update and save all of it.
    session = {"service": RepositoryCognitionService(root)}
    analyzer, code_by_path = (
        CodebaseAnalyzer(root),
        dict(zip(rel, (c for _, c in texts), strict=True)),
    )

    def graph() -> None:
        grapher = RepositoryGrapher(root)
        for path in rel:
            grapher.add_file(path, "python", 1)
        for symbol in symbols:
            grapher.add_symbol(symbol)
        grapher.resolve_import_dependencies(rel, symbols)

    def cold() -> None:
        shutil.rmtree(root / ".velune", ignore_errors=True)
        fresh = RepositoryCognitionService(root)
        fresh._seed_pipeline_cache_from_snapshot(fresh.index(force=True))
        session["service"] = fresh

    edited = next(r for r in rel if r.endswith(".py"))

    def one_edit() -> None:
        with open(root / edited, "a", encoding="utf-8") as handle:
            handle.write("\n# edited\n")
        session["service"]._refresh_pipeline_cache_sync(IndexDelta(to_update=[edited]))

    def idle_check() -> None:
        # What a poll costs when the tree is dirty but nothing changed since the last one.
        indexer = IncrementalIndexer(root, session["service"]._state_path)
        delta = asyncio.run(indexer.compute_delta())
        if not delta.is_empty:
            asyncio.run(indexer.apply_delta(delta))
            raise RuntimeError("idle check found changes; its timing would be wrong")

    def settle() -> None:
        indexer = IncrementalIndexer(root, session["service"]._state_path)
        asyncio.run(indexer.apply_delta(asyncio.run(indexer.compute_delta())))

    print(
        f"{len(files)} files, {sum(len(c) for _, c in texts) / 1e6:.1f} MB, {len(symbols)} symbols"
    )
    return {
        "scan files": lambda: FilesystemScanner(root).scan_code_files(),
        "sha256": lambda: [sha256_file(f) for f in files],
        "firewall": lambda: [firewall.scan_file_for_injection(str(f), c) for f, c in texts],
        "parse": lambda: [parser.parse(f, c) for f, c in texts],
        "import graph": graph,
        "framework detection": lambda: analyzer.detect_framework_footprint(code_by_path),
        "api map": lambda: APIMapper(root).build_map(rel),
        "END TO END cold index": cold,
        "END TO END refresh after one edit": one_edit,
        "(settle)": settle,
        "END TO END idle check, dirty tree": idle_check,
        "END TO END snapshot, first prompt": lambda: asyncio.run(
            session["service"].get_snapshot_fresh()
        ),
        "END TO END snapshot, next prompts": lambda: asyncio.run(
            session["service"].get_snapshot_fresh()
        ),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, help="benchmark a copy of this repository")
    ap.add_argument("--modules", type=int, default=300, help="synthetic corpus size")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--json", type=Path, help="also write the results here")
    args = ap.parse_args()
    logging.disable(logging.CRITICAL)

    with tempfile.TemporaryDirectory(prefix="velune-bench-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp).resolve() / "repo"
        root.mkdir()
        if args.root:
            copy_real_repo(args.root, root)
        else:
            write_synthetic_repo(root, args.modules)
        commit_all(root)
        stages = build_stages(root)

        times: dict[str, list[float]] = {name: [] for name in stages}
        for _ in range(max(1, args.rounds)):
            for name, run in stages.items():
                start = time.perf_counter()
                run()
                times[name].append(time.perf_counter() - start)
        delays = {name: loop_delay_ms(stages[name]) for name in ("firewall", "parse", "api map")}

    rows = {
        name: {"min": min(t), "median": statistics.median(t), "max": max(t)}
        for name, t in times.items()
        if not name.startswith("(")
    }
    print(f"\n{'stage':36}{'min':>10}{'median':>10}{'max':>10}   (ms)")
    for name, row in rows.items():
        print(f"{name:36}" + "".join(f"{row[k] * 1000:10.1f}" for k in ("min", "median", "max")))
    print("\nevent-loop delay while a stage runs in a thread (ms)")
    for name, delay in delays.items():
        print(f"{name:36}p95 {delay['p95']:7.1f}   max {delay['max']:7.1f}")
    if args.json:
        payload = {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "corpus": "real" if args.root else f"synthetic-{args.modules}",
            "seconds": rows,
            "loop_delay_ms": delays,
        }
        args.json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
