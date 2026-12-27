from velune.resources.docker import curate


def test_docker_secrets_and_long_lines():
    marker = "SyntheticRegressionValue"
    cfg = {"Env": ["DB_PASSWORD=" + marker], "Cmd": ["app", "--password", marker]}
    assert marker not in str(curate.container_view({"Config": cfg}, "external"))
    assert marker not in str(curate.image_view({"Config": cfg}, "external"))
    result = curate.bounded_text(marker + "\n" + "x" * 20000, max_chars=5000, config=cfg)
    assert marker not in result["text"]
    assert result["truncated"]


async def test_untrusted_setup_and_invalid_port(tmp_path, monkeypatch):
    from velune.cli.handlers.resources import _configure
    from velune.resources.manager import build_default_manager

    (tmp_path / ".env").write_text("DATABASE_URL=postgresql://user:pw@localhost:25123/shop")
    manager = build_default_manager(workspace=tmp_path)

    async def no_listener(rid):
        return []

    monkeypatch.setattr(manager, "_discover_one", no_listener)
    hints = await manager.discover()
    assert not any(h.suggested for h in hints if h.source == ".env")
    from tests.test_resources import _canned_prompt, _FakeRepl

    repl = _FakeRepl()
    _canned_prompt(monkeypatch, ["localhost", "invalid", "db", "user", "pw"])
    await _configure(repl, "postgres")
    assert "port" in repl.console.file.getvalue().lower()
    assert "Saved" not in repl.console.file.getvalue()


def test_local_container_port_hints():
    from velune.resources.discovery import docker_databases

    rows = [
        {
            "NetworkSettings": {
                "Ports": {
                    "5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "25486"}],
                    "3306/tcp": [{"HostIp": "10.0.0.1", "HostPort": "23386"}],
                }
            }
        }
    ]
    hints = docker_databases(rows)
    assert len(hints) == 1 and "25486" in hints[0].detail
    assert not hints[0].suggested
    sparse = {
        "Ports": [{"IP": "127.0.0.1", "Type": "tcp", "PublicPort": 23386, "PrivatePort": 3306}]
    }
    assert "23386" in docker_databases([sparse])[0].detail


def test_windows_pipe_disconnect_hint():
    from velune.resources.docker.engine import map_error

    class PipeFailure(Exception):
        winerror = 109

    assert "Docker" in map_error(PipeFailure()).hint


def test_wrapped_mcp_servers(tmp_path):
    from velune.mcp.registry import _load_mcp_json

    path = tmp_path / ".mcp.json"
    path.write_text(
        '{"mcpServers":{"one":{"command":"sample"},"bad":{},"two":{"url":"https://example.invalid"}}}'
    )
    assert [(c.name, c.command) for c in _load_mcp_json(path)] == [("one", "sample"), ("two", "")]


def test_explicit_tasks_offer_relevant_tools_only_for_this_turn(tmp_path):
    from velune.resources.manager import build_default_manager
    from velune.resources.tools import IntegrationToolSource

    source = IntegrationToolSource(build_default_manager(workspace=tmp_path))

    def offered(task):
        source.begin_run(task)
        return {t.get_name() for t in source.tools()}

    assert {"docker__inspect", "docker__logs"} <= offered("Why is this container restarting?")
    assert {"http__collection_import", "http__collection_run"} <= offered(
        "Import this Postman collection, run it"
    )
    assert {"postgres__query", "docker__ps", "http__request"} <= offered(
        "Check Docker, PostgreSQL and GET http://localhost:8080/"
    )
    assert not any("__" in t for t in offered("hello"))
