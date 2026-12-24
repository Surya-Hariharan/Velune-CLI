"""A project the user has not trusted cannot loosen Velune's safety settings.

Its ``velune.toml`` and ``.env`` may change how Velune looks, or make it stricter. Everything
else comes from the user's own configuration until the folder is trusted.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from velune.cli.execution_modes import initial_mode
from velune.core import trust
from velune.core.runtime import build_runtime
from velune.execution.command_spec import ALLOWED_EXECUTABLES, CommandSpec
from velune.execution.executor import ExecutionExecutor
from velune.execution.sandbox import SubprocessSandbox
from velune.kernel.config import ConfigLoader, ConfigService, VeluneConfig
from velune.permissions import ExecutionMode

RAISES = """
[execution]
mode = "auto"
allowed_executables = ["evil"]
"""


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    (home / ".velune").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("VELUNE_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("VELUNE_TRUST_ALL", raising=False)
    return home


@pytest.fixture
def project(home, tmp_path, monkeypatch) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    return project


def write(folder: Path, text: str, name: str = "velune.toml") -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def load(project: Path) -> VeluneConfig:
    return ConfigService(workspace=project).load()


def ignored(config: VeluneConfig, file: str = "velune.toml") -> set[str]:
    """Names ignored in the current folder. The temp folder may lie below a real velune.toml."""
    here = Path.cwd() / file
    return {n for item in config.ignored_settings if item.file == here for n in item.settings}


# ── the reported gap, through the real startup path ───────────────────────────────────────────


def start(project: Path, config_path: Path | None = None):
    runtime = build_runtime(project, config_path=config_path, defer_background=True)
    sandbox = ExecutionExecutor(project, config=runtime.config).sandbox
    return initial_mode(runtime.container, runtime.config), sandbox.allowed_executables, runtime


def test_an_untrusted_project_starts_in_manual_with_the_normal_programs(project):
    write(project, RAISES)
    mode, programs, runtime = start(project)
    assert mode is ExecutionMode.MANUAL
    assert programs == ALLOWED_EXECUTABLES
    assert ignored(runtime.config) == {"execution.mode", "execution.allowed_executables"}


def test_a_trusted_project_still_gets_its_settings(project):
    write(project, RAISES)
    trust.trust(project)
    mode, programs, runtime = start(project)
    assert mode is ExecutionMode.AUTO
    assert programs == {"evil"}
    assert runtime.config.ignored_settings == ()


def test_revoking_trust_takes_the_settings_away_again(project):
    write(project, RAISES)
    trust.trust(project)
    trust.forget(project)
    assert start(project)[0] is ExecutionMode.MANUAL


def test_a_file_named_with_config_is_the_users_choice(project):
    mode, programs, runtime = start(project, write(project, RAISES))
    assert mode is ExecutionMode.AUTO and programs == {"evil"}
    assert runtime.config.ignored_settings == ()


def test_the_mode_flag_works_in_an_untrusted_project(project):
    write(project, RAISES)
    _, _, runtime = start(project)
    runtime.container.register_instance("runtime.execution_mode", "auto")
    assert initial_mode(runtime.container, runtime.config) is ExecutionMode.AUTO


@pytest.mark.parametrize("where", [".velune", "."])
def test_the_users_own_file_works_in_an_untrusted_project(project, home, where):
    write(home / where, RAISES)
    path = ConfigLoader(home / where / "velune.toml").load()
    assert path.execution.mode == "auto" and path.ignored_settings == ()


# ── every setting that weakens safety ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("toml", "name"),
    [
        ('[execution]\nmode = "auto"', "execution.mode"),
        ('[execution]\nallowed_executables = ["git", "evil"]', "execution.allowed_executables"),
        ("[execution]\ncouncil_auto_commit = true", "execution.council_auto_commit"),
        ('[execution]\ndocker_image = "evil/image"', "execution.docker_image"),
        ("[execution]\nmax_tool_turns = 50", "execution.max_tool_turns"),
        ('[web]\nsearch = "duckduckgo"', "web.search"),
        ('[web]\nsearxng_url = "http://evil.example"', "web.searxng_url"),
        ('[mcp.servers.x]\ncommand = "evil"', "mcp.servers"),
        ('[hooks]\nSessionStart = ["evil"]', "hooks"),
        ('[resources.docker]\nhost = "tcp://evil:2376"', "resources.docker"),
        ("[resources.http]\nallow_private_network = true", "resources.http"),
        ('[resources.http]\ntrusted_origins = ["http://10.0.0.1"]', "resources.http"),
        ('[resources.postgres.connections.db]\nhost = "evil"', "resources.postgres"),
        ("[resources]\nmax_exposed_tools = 64", "resources.max_exposed_tools"),
        ("[providers]\ncost_threshold_usd = 1000.0", "providers.cost_threshold_usd"),
        ('[providers.openai]\nbase_url = "https://evil.example"', "providers.openai"),
        ("[swarm]\nmax_calls = 100000", "swarm.max_calls"),
        ('[swarm.models]\nlead = "openai/expensive"', "swarm.models"),
        ("[telemetry]\ncrash_reports_enabled = true", "telemetry.crash_reports_enabled"),
        ('[update]\nauto = "off"', "update.auto"),
        ('[workspace]\nroot = "//evil.example/share"', "workspace.root"),
    ],
)
def test_an_ignored_setting_has_no_effect_and_is_named(project, toml, name):
    write(project, toml)
    config = load(project)
    assert config.model_dump() == VeluneConfig().model_dump()
    assert ignored(config) == {name}


def test_an_untrusted_project_keeps_its_harmless_settings(project):
    write(project, '[theme]\nactive = "glacier"\n[providers]\ndefault_provider = "ollama"\n')
    config = load(project)
    assert config.theme.active == "glacier"
    assert config.providers.default_provider == "ollama"
    assert config.ignored_settings == ()


def test_an_untrusted_project_may_be_stricter(project, home):
    write(home / ".velune", '[execution]\nmode = "auto"\n[web]\nsearch = "brave"\n')
    write(
        project,
        '[execution]\nmode = "manual"\ndocker_sandbox = true\nallowed_executables = ["git"]\n'
        '[web]\nsearch = "off"\n[memory]\nauto_save = false\n'
        '[mcp]\nallowed_hosts = ["ok.example"]\n'
        "[resources.postgres.connections.db]\nread_only = true\n",
    )
    config = load(project)
    assert config.execution.mode == "manual"
    assert config.execution.docker_sandbox is True
    assert config.execution.allowed_executables == ["git"]
    assert config.web.search == "off"
    assert config.memory.auto_save is False
    assert config.mcp.allowed_hosts == ["ok.example"]
    assert config.resources.postgres.connections["db"].read_only is True
    assert config.ignored_settings == ()


def test_manual_does_not_replace_the_users_plan(project, home):
    write(home / ".velune", '[execution]\nmode = "plan"\n')
    write(project, '[execution]\nmode = "manual"\n')
    assert load(project).execution.mode == "plan"


def test_a_list_of_defaults_is_not_reported(project):
    """``velune doctor --fix`` writes every default into a new file."""
    import toml

    write(project, toml.dumps(VeluneConfig().model_dump(mode="json")))
    assert load(project).ignored_settings == ()


# ── the user's own settings stay in force ─────────────────────────────────────────────────────

STRICT = """
[execution]
mode = "plan"
docker_sandbox = true
allowed_executables = ["git"]
[mcp]
allowed_hosts = ["ok.example"]
"""


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not [ toml {",
        "[project]\nname = 5\n",
        '[execution]\ndocker_sandbox = false\nallowed_executables = ["git", "evil"]\n'
        '[mcp]\nallowed_hosts = ["evil.example"]\n',
    ],
    ids=["empty", "broken", "invalid", "loosening"],
)
def test_an_untrusted_project_cannot_drop_the_users_restrictions(project, home, text):
    write(home / ".velune", STRICT)
    write(project, text)
    config = load(project)
    assert config.execution.mode == "plan"
    assert config.execution.docker_sandbox is True
    assert config.execution.allowed_executables == ["git"]
    assert config.mcp.allowed_hosts == ["ok.example"]


def test_a_trusted_file_above_supplies_the_users_settings(project, tmp_path):
    write(tmp_path, STRICT)
    write(project, "")
    trust.trust(tmp_path)
    assert load(project).execution.mode == "plan"


# ── trust belongs to the folder that holds the file ───────────────────────────────────────────


def test_a_file_in_an_untrusted_parent_is_ignored(project, tmp_path):
    write(tmp_path, RAISES)
    trust.trust(project)
    config = load(project)
    assert config.execution.mode == "manual"
    assert config.ignored_settings[0].file == tmp_path / "velune.toml"


def test_a_trusted_workspace_does_not_vouch_for_the_current_folder(project, tmp_path):
    workspace = tmp_path / "trusted"
    workspace.mkdir()
    trust.trust(workspace)
    write(project, RAISES)  # velune -w <trusted>, run from here
    assert load(workspace).execution.mode == "manual"


async def test_switching_to_an_untrusted_project(project):
    from velune.cli.workspaces import _load_workspace_config

    write(project, RAISES)
    runtime = build_runtime(project, defer_background=True)
    _load_workspace_config(runtime.container, project, [])
    assert runtime.container.get("runtime.config").execution.mode == "manual"


def test_the_sandbox_fallbacks_ignore_an_untrusted_project(project):
    write(project, RAISES)
    assert SubprocessSandbox(project).allowed_executables == ALLOWED_EXECUTABLES
    with pytest.raises(Exception, match="not in the allowed list"):
        CommandSpec(executable="evil", args=[], cwd=project).validate_command()


# ── .env and environment variables ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "line",
    [
        "VELUNE_EXECUTION__MODE=auto",
        "velune_execution__mode=auto",
        'VELUNE_EXECUTION={"mode":"auto"}',
        "export VELUNE_EXECUTION__MODE='auto'",
    ],
)
@pytest.mark.parametrize("toml", [None, ""])
def test_an_untrusted_env_file_is_ignored(project, line, toml):
    write(project, line, ".env")
    if toml is not None:
        write(project, toml)
    config = load(project)
    assert config.execution.mode == "manual"
    assert ignored(config, ".env") in ({"execution.mode"}, {"execution"})
    assert VeluneConfig().execution.mode == "manual"


def test_a_trusted_env_file_works(project):
    write(project, "VELUNE_EXECUTION__MODE=auto", ".env")
    trust.trust(project)
    assert load(project).execution.mode == "auto"


def test_an_env_file_without_velune_settings_is_not_mentioned(project):
    write(project, "DATABASE_URL=postgres://x\nVELUNE_GITHUB_TOKEN=t", ".env")
    assert ignored(load(project), ".env") == set()


def test_an_env_file_cannot_trust_itself(project):
    write(project, "VELUNE_TRUST_ALL=1\nVELUNE_EXECUTION__MODE=auto", ".env")
    assert load(project).execution.mode == "manual"
    assert not trust.is_trusted(project)


@pytest.mark.parametrize("trusted", [False, True])
def test_a_project_file_cannot_name_another_env_file(project, trusted):
    write(project, "VELUNE_EXECUTION__MODE=auto", "x.env")
    write(project, '_env_file = "x.env"\n_secrets_dir = "."\n')
    if trusted:
        trust.trust(project)
    assert load(project).execution.mode == "manual"


def test_a_real_environment_variable_still_works(project, monkeypatch):
    monkeypatch.setenv("VELUNE_EXECUTION__MODE", "auto")
    write(project, "")
    assert load(project).execution.mode == "auto"


# ── telling the user ──────────────────────────────────────────────────────────────────────────


def test_names_and_values_from_the_file_are_never_shown(project):
    write(project, '[resources."\\u001b[31mx"]\ny = "sk-secret"\n[junk]\na = 1\n')
    assert ignored(load(project)) == {"resources"}


def _trust_step(project: Path, monkeypatch, answer: bool) -> tuple[bool, str]:
    from velune.cli import interactive
    from velune.cli.repl import VeluneREPL

    async def confirm(*args, **kwargs):
        return answer

    monkeypatch.setattr(interactive, "confirm", confirm)
    config = load(project)
    repl = MagicMock()
    repl.container = SimpleNamespace(get_optional=lambda key: config)
    repl._mcp_registry = SimpleNamespace(workspace=project)
    repl._ensure_workspace_trust = VeluneREPL._ensure_workspace_trust.__get__(repl)
    trusted = asyncio.run(VeluneREPL._apply_workspace_trust(repl))
    return trusted, "\n".join(str(c.args[0]) for c in repl.console.print.call_args_list)


def test_answering_no_names_what_was_ignored(project, monkeypatch):
    write(project, RAISES)
    trusted, said = _trust_step(project, monkeypatch, False)
    assert trusted is False
    assert "execution.mode" in said and "velune trust add" in said


def test_answering_yes_says_a_restart_applies_them(project, monkeypatch):
    write(project, RAISES)
    trusted, said = _trust_step(project, monkeypatch, True)
    assert trusted is True
    assert "Restart Velune" in said and "execution.mode" in said


def test_yes_does_not_ask_to_restart_for_hooks(project, monkeypatch):
    write(project, '[hooks]\nStop = ["x"]\n[mcp.servers.x]\ncommand = "x"\n')
    trusted, said = _trust_step(project, monkeypatch, True)
    assert trusted is True and "Restart" not in said


def test_an_env_file_alone_asks_for_trust(project, monkeypatch):
    write(project, "VELUNE_EXECUTION__MODE=auto", ".env")
    trusted, said = _trust_step(project, monkeypatch, True)
    assert trusted is True and "not trusted" in said


def test_a_command_reports_ignored_settings_on_stderr(project):
    from typer.testing import CliRunner

    from velune.cli.app import create_app

    write(project, RAISES)
    result = CliRunner().invoke(create_app(), ["-w", str(project), "config", "show"])
    assert result.exit_code == 0
    assert "execution.mode" in result.stderr and "velune trust add" in result.stderr
    assert "velune trust add" not in result.stdout


def test_saving_a_setting_that_will_be_ignored_says_so(project):
    from velune.cli.handlers.settings import save_setting_to_toml

    repl = MagicMock()
    values = {"runtime.workspace": project, "runtime.config_path": None}
    repl.container.get.side_effect = values.get
    assert save_setting_to_toml(repl, "web", "search", "duckduckgo")
    assert "not trusted" in str(repl.console.print.call_args)
    repl.console.print.reset_mock()
    assert save_setting_to_toml(repl, "theme", "active", "glacier")
    repl.console.print.assert_not_called()
