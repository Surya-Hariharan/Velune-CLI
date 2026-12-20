"""Clean-install audit: model selection, exit codes, SOCKS proxies and ``.gitignore``."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from tests.openai_servers import OpenAIServer
from velune.cli import model_prefs
from velune.cli.context import CLIContext
from velune.core.types.model import ModelCapabilityProfile, ModelDescriptor
from velune.providers import default_provider

pytestmark = pytest.mark.timeout(90)


def model(provider: str, name: str = "shared", **kw) -> ModelDescriptor:
    local = provider in ("ollama", "lmstudio", "openai-compat", "gguf")
    return ModelDescriptor(
        model_id=name, provider_id=provider, display_name=name, context_length=8192,
        capabilities=ModelCapabilityProfile(), is_local=local, **kw,
    )  # fmt: skip


class Registry:
    def __init__(self, *models):
        self.models = list(models)

    def list_all(self):
        return self.models

    def get(self, name, provider_id=None, endpoint=None):
        return next(
            (m for m in self.models if m.model_id == name and provider_id in (None, m.provider_id)),
            None,
        )


# ── ambiguous names ──────────────────────────────────────────────────────────


@pytest.fixture
def use(tmp_path, monkeypatch, capsys):
    from velune.cli.commands import models as cmd

    monkeypatch.setattr(model_prefs, "DEFAULT_PREFS_PATH", tmp_path / "active.json")
    monkeypatch.setattr(cmd.console, "_width", 300)

    def run(name: str, *models, json_mode: bool = False):
        services = {"runtime.model_registry": Registry(*models)}
        context = CLIContext(
            workspace=tmp_path, config_path=None, verbose=False, json_mode=json_mode,
            runtime=SimpleNamespace(container=SimpleNamespace(get=services.get), config=None),
        )  # fmt: skip
        code = 0
        try:
            cmd.models_use(SimpleNamespace(obj=context), model_id=name)
        except typer.Exit as exc:
            code = exc.exit_code
        return code, capsys.readouterr().out

    return run


def test_an_ambiguous_name_is_refused_and_saves_nothing(use, tmp_path):
    code, out = use("shared", model("lmstudio"), model("ollama"))
    assert code == 1
    assert "lmstudio/shared" in out and "ollama/shared" in out
    assert model_prefs.load_active_model() is None
    assert not (tmp_path / "velune.toml").exists()

    code, out = use("shared", model("lmstudio"), model("ollama"), json_mode=True)
    assert code == 1
    assert json.loads(out)["candidates"] == ["lmstudio/shared", "ollama/shared"]


def test_a_full_name_selects_exactly_that_model(use, tmp_path):
    code, _ = use("ollama/shared", model("lmstudio"), model("ollama"))
    assert code == 0
    assert model_prefs.load_active_model().provider_id == "ollama"
    assert default_provider.get_default_provider(tmp_path) == "ollama"


def test_the_only_usable_one_is_chosen(use):
    down = model("lmstudio", metadata={"availability": "unavailable"})
    assert use("shared", down, model("ollama"))[0] == 0
    assert model_prefs.load_active_model().provider_id == "ollama"


def test_the_server_is_saved_with_the_model(use):
    a, b = (model("openai-compat", location=f"http://localhost:{p}/v1") for p in (8000, 8080))
    assert use("shared", a, b)[0] == 1
    assert use("openai-compat/shared@http://localhost:8080/v1", a, b)[0] == 0
    assert model_prefs.load_active_model().endpoint == "http://localhost:8080/v1"


def test_a_model_without_an_adapter_is_not_saved(use, tmp_path):
    code, _ = use("file.gguf", model("gguf", "file.gguf"))
    assert code == 1
    assert model_prefs.load_active_model() is None
    assert not (tmp_path / "velune.toml").exists()


def test_ids_with_a_slash_do_not_hide_the_provider_s_own_model():
    from velune.models.identity import matching

    own, routed = model("openai", "gpt-x"), model("openrouter", "openai/gpt-x")
    assert matching([routed, own], "openai/gpt-x") == [own]
    assert matching([routed, own], "openrouter/openai/gpt-x") == [routed]
    assert matching([routed], "openai/gpt-x") == [routed]


def test_a_saved_choice_never_moves_to_another_provider(tmp_path, monkeypatch):
    from velune.cli.handlers.model import restore_active_model

    monkeypatch.setattr(model_prefs, "DEFAULT_PREFS_PATH", tmp_path / "active.json")
    model_prefs.save_active_model("ollama", "shared")
    repl = SimpleNamespace(
        active_model=None,
        container=SimpleNamespace(get=lambda _k: Registry(model("openrouter"))),
    )
    restore_active_model(repl)
    assert repl.active_model is None


@pytest.mark.parametrize("bad", ["gguf", "nonsense"])
def test_an_unsupported_default_provider_is_never_written(tmp_path, bad):
    path = tmp_path / "velune.toml"
    assert default_provider.set_default_provider(bad, config_path=path) is None
    assert not path.exists()


def test_a_default_saved_by_an_older_version_reads_as_the_real_provider(tmp_path):
    (tmp_path / "velune.toml").write_text('[providers]\ndefault_provider = "vllm"\n')
    assert default_provider.get_default_provider(tmp_path) == "openai-compat"


# ── exit codes ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("pid", ["ollama", "lmstudio", "openai-compat"])
def test_adding_an_unreachable_local_provider_fails(tmp_path, monkeypatch, pid):
    from velune.cli.commands.providers import provider_cmd
    from velune.providers import endpoints
    from velune.providers.discovery import openai_compat

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:9")
    monkeypatch.setattr(openai_compat, "_CANDIDATE_PORTS", ())
    endpoints.configure_base_url("lmstudio", "http://127.0.0.1:9/v1")
    result = CliRunner().invoke(provider_cmd, ["add", pid])
    assert result.exit_code == 1, result.output
    assert not (tmp_path / "velune.toml").exists()


def test_adding_a_reachable_local_provider_succeeds(tmp_path, monkeypatch):
    from velune.cli.commands.providers import provider_cmd
    from velune.providers import endpoints

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(default_provider, "find_config_path", lambda _s=None: None)
    with OpenAIServer(["m"]) as server:
        endpoints.configure_base_url("lmstudio", server.url)
        result = CliRunner().invoke(provider_cmd, ["add", "lmstudio"])
    assert result.exit_code == 0, result.output
    assert "lmstudio" in (tmp_path / "velune.toml").read_text()


def test_init_rejects_an_unknown_provider(tmp_path):
    from velune.cli.commands.init import init_command

    app = typer.Typer()
    app.command()(init_command)
    result = CliRunner().invoke(app, [str(tmp_path), "--provider", "vlm", "--no-index"])
    assert result.exit_code == 1
    assert not (tmp_path / ".velune").exists()


# ── SOCKS ────────────────────────────────────────────────────────────────────


class _Socks(socketserver.BaseRequestHandler):
    """Enough of SOCKS5 (no auth, CONNECT) to relay to ``server.target``."""

    def handle(self):
        def read(n):
            data = b""
            while len(data) < n:
                chunk = self.request.recv(n - len(data))
                if not chunk:
                    raise ConnectionError
                data += chunk
            return data

        _version, methods = read(2)
        read(methods)
        self.request.sendall(b"\x05\x00")
        _v, _cmd, _r, kind = read(4)
        host = read(read(1)[0]).decode() if kind == 3 else socket.inet_ntoa(read(4))
        read(2)
        self.server.seen.append(host)
        self.request.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
        with socket.create_connection(self.server.target, timeout=10) as upstream:

            def back():
                try:
                    while chunk := upstream.recv(65536):
                        self.request.sendall(chunk)
                except OSError:
                    pass

            thread = threading.Thread(target=back, daemon=True)
            thread.start()
            try:
                while chunk := self.request.recv(65536):
                    upstream.sendall(chunk)
            except OSError:
                pass


@pytest.fixture
def socks():
    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True
        block_on_close = False

    with Server(("127.0.0.1", 0), _Socks) as server:
        server.seen, server.target = [], None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


def test_the_default_install_declares_the_socks_extra():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    core = text.split("dependencies = [", 1)[1].split("\n]", 1)[0]
    assert re.search(r'"httpx\[socks\]', core)
    lock = (Path(__file__).parent.parent / "uv.lock").read_text(encoding="utf-8")
    assert 'name = "socksio"' in lock


async def test_a_request_goes_through_a_socks_proxy(socks, monkeypatch):
    import httpx

    with OpenAIServer(["m"]) as server:
        socks.target = ("127.0.0.1", server.port)
        monkeypatch.setenv("ALL_PROXY", f"socks5h://127.0.0.1:{socks.server_address[1]}")
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get("http://api.provider.invalid/v1/models")
    assert response.json()["data"][0]["id"] == "m"
    assert socks.seen == ["api.provider.invalid"]


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, None),
        ({"ALL_PROXY": "socks5://p:1"}, "localhost,127.0.0.1,::1"),
        ({"HTTPS_PROXY": "http://p:1", "NO_PROXY": "corp, localhost"}, "corp,localhost,127.0.0.1,::1"),
        ({"ALL_PROXY": "http://p:1", "NO_PROXY": "*"}, "*"),
    ],
)  # fmt: skip
def test_loopback_requests_skip_the_proxy(monkeypatch, env, expected):
    from velune.main import _keep_loopback_off_the_proxy

    for name in [n for n in os.environ if n.lower().endswith("_proxy")]:
        monkeypatch.delenv(name, raising=False)
    for name in ("NO_PROXY", "no_proxy"):  # so the originals are restored afterwards
        monkeypatch.setenv(name, "x")
        monkeypatch.delenv(name)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    _keep_loopback_off_the_proxy()
    assert os.environ.get("NO_PROXY") == expected


def test_a_local_server_is_found_while_a_proxy_is_set(socks, tmp_path):
    """The whole CLI, because the proxy rule is applied at its entry point."""
    with OpenAIServer(["m"]) as server:
        env = {
            **os.environ,
            "PYTHONPATH": str(Path(__file__).parent.parent),
            "ALL_PROXY": f"socks5://127.0.0.1:{socks.server_address[1]}",
            "VELUNE_EXTRA_ENDPOINTS": server.url,
            "PYTHONUTF8": "1",
        }
        for name in ("NO_PROXY", "no_proxy"):
            env.pop(name, None)
        result = subprocess.run(
            [sys.executable, "-m", "velune.main", "provider", "add", "openai-compat"],
            cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr
    assert socks.seen == []


# ── .gitignore ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, "# Velune\n.velune/\n"),
        ("", "# Velune\n.velune/\n"),
        ("dist", "dist\n\n# Velune\n.velune/\n"),
        ("# keep .velune/ out?\n", "# keep .velune/ out?\n\n# Velune\n.velune/\n"),
        (".velune/cache/\n", ".velune/cache/\n\n# Velune\n.velune/\n"),
        (".velune\n", ".velune\n"),
        ("/.velune/\n", "/.velune/\n"),
        (".velune/*\n!.velune/commands/\n", ".velune/*\n!.velune/commands/\n"),
    ],
)
def test_gitignore_contents(tmp_path, before, after):
    from velune.cli.commands.workspace import keep_out_of_git

    path = tmp_path / ".gitignore"
    if before is not None:
        path.write_text(before, encoding="utf-8")
    for _ in range(2):  # running it again changes nothing
        keep_out_of_git(tmp_path, quiet=True)
        assert path.read_text(encoding="utf-8") == after


def test_an_unwritable_gitignore_is_a_warning(tmp_path, capsys):
    from velune.cli.commands.workspace import keep_out_of_git

    (tmp_path / ".gitignore").mkdir()
    keep_out_of_git(tmp_path)
    assert "Add .velune/" in " ".join(capsys.readouterr().out.split())


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.parametrize(
    "argv",
    [["init", "--no-index", "--skip-hardware-check"], ["workspace", "init", "."]],
    ids=["init", "workspace-init"],
)
def test_git_does_not_see_velune_files(tmp_path, argv):
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True, timeout=30)
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parent.parent), "PYTHONUTF8": "1"}
    result = subprocess.run(
        [sys.executable, "-m", "velune.main", *argv], cwd=tmp_path, env=env, timeout=80,
        capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / ".velune").is_dir()
    status = subprocess.run(
        [*git, "status", "--porcelain", "--untracked-files=all"],
        capture_output=True, text=True, check=True, timeout=30,
    ).stdout  # fmt: skip
    assert ".velune/" not in status
    ignored = subprocess.run([*git, "check-ignore", "-q", ".velune/config.toml"], timeout=30)
    assert ignored.returncode == 0
