"""Refresh the ignored, standalone Velune code graph from the working tree."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import posixpath
import re
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/code-graph.html"
TEMPLATE = ROOT / "scripts/code_graph_template.html"
MARKER = "__VELUNE_REPOSITORY_DATA__"
FILE_REFERENCE = re.compile(r"(?<![\w/])(?:velune|tests|scripts|docs|\.github|\.githooks)/[\w./-]+")
MARKDOWN_LINK = re.compile(r"\]\(([^)\s]+)\)")
MODULE_NAME = re.compile(r"velune(?:\.[\w]+)+")
SERVICE_KEY = re.compile(r"runtime\.[\w.]+")
REFERENCE_SUFFIXES = {".md", ".yml", ".yaml", ".toml", ".ps1", ".sh"}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def project_paths() -> list[str]:
    """Include tracked and new project files and omit generated or ignored files."""
    names = git("ls-files", "--cached", "--others", "--exclude-standard", "-z")
    paths = sorted({os.fsdecode(name) for name in names.split(b"\0") if name})
    if OUTPUT.relative_to(ROOT).as_posix() in paths:
        raise ValueError("docs/code-graph.html must stay ignored and outside the Git index.")
    return [
        path
        for path in paths
        if (ROOT / path).is_file()
        and not (ROOT / path).is_symlink()
        and (ROOT / path).resolve().is_relative_to(ROOT)
    ]


def node_group(path: str) -> tuple[str, str]:
    parts = path.split("/")
    if len(parts) > 2 and parts[0] == "velune":
        return "/".join(parts[:2]), "runtime"
    if len(parts) == 1:
        return "root", "support"
    role = "test" if parts[0] == "tests" else "runtime" if parts[0] == "velune" else "support"
    return parts[0], role


def python_symbols(tree: ast.Module | ast.ClassDef, owner: str = "") -> list[list[str | int]]:
    symbols: list[list[str | int]] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            symbols.extend(python_symbols(node, owner + node.name + "."))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append([owner + node.name, node.lineno])
    return symbols


def string_value(node: ast.AST) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


class CodeGraph:
    def __init__(self, paths: list[str]) -> None:
        self.paths = paths
        self.ids = {path: number for number, path in enumerate(paths)}
        self.modules = {
            path[:-3].replace("/", ".").removesuffix(".__init__"): path
            for path in paths
            if path.endswith(".py")
        }
        self.edges: dict[tuple[int, int, str], set[int]] = defaultdict(set)
        self.producers: dict[str, set[str]] = defaultdict(set)
        self.consumers: dict[str, set[tuple[str, int]]] = defaultdict(set)

    def link(self, source: str, target: str | None, kind: str, line: int) -> None:
        if target is not None and target != source and target in self.ids:
            self.edges[self.ids[source], self.ids[target], kind].add(line)

    def add_python(self, source: str, tree: ast.Module) -> None:
        package = source[:-3].replace("/", ".").split(".")[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for name in node.names:
                    self.link(source, self.modules.get(name.name), "Import", node.lineno)
            elif isinstance(node, ast.ImportFrom):
                absolute = node.module or ""
                if node.level:
                    relative = package[: len(package) - node.level + 1]
                    absolute = ".".join(filter(None, [*relative, absolute]))
                for name in node.names:
                    target = self.modules.get(f"{absolute}.{name.name}") or self.modules.get(
                        absolute
                    )
                    self.link(source, target, "Import", node.lineno)
            elif isinstance(node, ast.Constant):
                name = string_value(node)
                if MODULE_NAME.fullmatch(name):
                    while name not in self.modules and "." in name:
                        name = name.rsplit(".", 1)[0]
                    if name != "velune":
                        self.link(source, self.modules.get(name), "Module string", node.lineno)
            elif isinstance(node, ast.Call):
                self.add_service_call(source, node)

    def add_service_call(self, source: str, call: ast.Call) -> None:
        function = call.func.id if isinstance(call.func, ast.Name) else ""
        method = call.func.attr if isinstance(call.func, ast.Attribute) else ""
        if function == "SubsystemModule":
            for keyword in call.keywords:
                if keyword.arg == "container_key":
                    self.producers[string_value(keyword.value)].add(source)
                elif keyword.arg == "dependencies" and isinstance(
                    keyword.value, (ast.List, ast.Tuple)
                ):
                    for dependency in keyword.value.elts:
                        self.consumers[string_value(dependency)].add((source, call.lineno))
        if call.args:
            key = string_value(call.args[0])
            if SERVICE_KEY.fullmatch(key):
                if method in {"register", "register_instance", "hot_swap"}:
                    self.producers[key].add(source)
                elif method in {
                    "get",
                    "get_optional",
                    "has",
                    "wait_ready",
                    "_require",
                    "_optional",
                }:
                    self.consumers[key].add((source, call.lineno))
        if function in {"_optional", "_get_optional"} and len(call.args) > 1:
            key = string_value(call.args[1])
            if SERVICE_KEY.fullmatch(key):
                self.consumers[key].add((source, call.lineno))

    def add_text(self, source: str, raw: bytes, suffix: str) -> None:
        for number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
            for match in FILE_REFERENCE.finditer(line):
                self.link(source, match.group().rstrip("."), "File reference", number)
            if suffix == ".md":
                for match in MARKDOWN_LINK.finditer(line):
                    relative = match.group(1).split("#", 1)[0]
                    if relative and not relative.startswith(("/", "http", "mailto:")):
                        target = posixpath.normpath(
                            posixpath.join(posixpath.dirname(source), relative)
                        )
                        self.link(source, target, "File reference", number)
            if source == "pyproject.toml":
                for match in re.finditer(r'"(velune\.[\w.]+):\w+"', line):
                    self.link(source, self.modules.get(match.group(1)), "Module string", number)

    def build(self) -> dict[str, Any]:
        nodes = []
        parse_errors = []
        fingerprint = hashlib.sha256()
        python_files = 0
        for source in self.paths:
            raw = (ROOT / source).read_bytes()
            fingerprint.update(os.fsencode(source) + b"\0" + hashlib.sha256(raw).digest())
            group, role = node_group(source)
            suffix = Path(source).suffix
            symbols = []
            if suffix == ".py":
                python_files += 1
                try:
                    tree = ast.parse(raw, filename=source)
                except (SyntaxError, ValueError):
                    parse_errors.append(source)
                else:
                    symbols = python_symbols(tree)
                    self.add_python(source, tree)
            elif suffix in REFERENCE_SUFFIXES:
                self.add_text(source, raw, suffix)
            nodes.append([source, group, role, len(raw.splitlines()), symbols])

        for key, consumers in self.consumers.items():
            for source, line in consumers:
                for provider in self.producers.get(key, ()):
                    self.link(source, provider, "Runtime service", line)

        return {
            "fingerprint": fingerprint.hexdigest()[:12],
            "nodes": nodes,
            "edges": [[*edge, sorted(lines)] for edge, lines in sorted(self.edges.items())],
            "python": python_files,
            "kinds": dict(Counter(edge[2] for edge in self.edges)),
            "parseErrors": parse_errors,
        }


def render() -> tuple[bytes, int, int]:
    data = CodeGraph(project_paths()).build()
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(MARKER) != 1:
        raise ValueError(f"{TEMPLATE.name} needs exactly one data marker.")
    payload = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    html = template.replace(MARKER, payload).encode("utf-8")
    return html, len(data["nodes"]), len(data["edges"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Check that the local graph is current."
    )
    args = parser.parse_args()
    try:
        html, files, links = render()
        current = OUTPUT.exists() and OUTPUT.read_bytes() == html
        if args.check:
            if not current:
                print("Local code graph is stale. Run python scripts/update_code_graph.py.")
                return 1
        elif not current:
            # Replace the output only once a complete document has been written.
            with tempfile.NamedTemporaryFile(
                dir=OUTPUT.parent, suffix=".tmp", delete=False
            ) as handle:
                temp = Path(handle.name)
            try:
                temp.write_bytes(html)
                temp.replace(OUTPUT)
            finally:
                temp.unlink(missing_ok=True)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Could not update the code graph ({exc}).\n")

    print(f"Local code graph is current ({files} files, {links} links).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
