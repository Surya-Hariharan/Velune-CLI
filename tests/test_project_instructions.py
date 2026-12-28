"""Project instruction files (VELUNE.md / AGENTS.md / CLAUDE.md), /init and # notes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from velune.context import instructions as ins


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(ins, "user_instructions_path", lambda: home / ".velune" / "VELUNE.md")
    ins._cache.clear()
    return home


def test_no_files_gives_empty(tmp_path):
    result = ins.load_project_instructions(tmp_path)
    assert not result
    assert result.sources == ()


def test_missing_or_none_workspace_never_raises(tmp_path):
    assert not ins.load_project_instructions(tmp_path / "does-not-exist")
    assert not ins.load_project_instructions(None)


def test_reads_all_three_in_order(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("claude rules", encoding="utf-8")
    (tmp_path / "VELUNE.md").write_text("velune rules", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("agent rules", encoding="utf-8")
    result = ins.load_project_instructions(tmp_path)
    names = [p.name for p in result.sources]
    assert names == ["VELUNE.md", "AGENTS.md", "CLAUDE.md"]
    assert result.text.index("velune rules") < result.text.index("agent rules")
    assert result.text.startswith("[PROJECT INSTRUCTIONS]")


def test_user_global_file_comes_first(tmp_path, _isolated_home):
    global_file = _isolated_home / ".velune" / "VELUNE.md"
    global_file.parent.mkdir(parents=True)
    global_file.write_text("always use tabs", encoding="utf-8")
    (tmp_path / "VELUNE.md").write_text("project rule", encoding="utf-8")
    result = ins.load_project_instructions(tmp_path)
    assert result.text.index("always use tabs") < result.text.index("project rule")
    assert "~/.velune/VELUNE.md" in result.text


def test_identical_files_are_deduplicated(tmp_path):
    (tmp_path / "AGENTS.md").write_text("same text\n", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("same text", encoding="utf-8")
    result = ins.load_project_instructions(tmp_path)
    assert [p.name for p in result.sources] == ["AGENTS.md"]
    assert result.text.count("same text") == 1


def test_huge_file_is_capped(tmp_path):
    (tmp_path / "VELUNE.md").write_text("x" * 100_000, encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("y" * 100_000, encoding="utf-8")
    result = ins.load_project_instructions(tmp_path)
    assert len(result.text) < ins.MAX_TOTAL_CHARS + 1000
    assert "truncated" in result.text


def test_binary_and_garbled_files(tmp_path):
    (tmp_path / "VELUNE.md").write_bytes(b"\x00\x01binary")
    (tmp_path / "AGENTS.md").write_bytes(b"caf\xe9 rules")  # not valid UTF-8
    result = ins.load_project_instructions(tmp_path)
    assert [p.name for p in result.sources] == ["AGENTS.md"]
    assert "rules" in result.text


def test_directory_named_like_file_is_skipped(tmp_path):
    (tmp_path / "VELUNE.md").mkdir()
    assert not ins.load_project_instructions(tmp_path)


def test_cache_picks_up_edits(tmp_path):
    path = tmp_path / "VELUNE.md"
    path.write_text("first", encoding="utf-8")
    assert "first" in ins.load_project_instructions(tmp_path).text
    path.write_text("second version", encoding="utf-8")
    assert "second version" in ins.load_project_instructions(tmp_path).text


def test_append_note_creates_and_extends(tmp_path):
    ins.append_note(tmp_path, "use   uv  for deps")
    text = (tmp_path / "VELUNE.md").read_text(encoding="utf-8")
    assert "## Notes" in text and "- use uv for deps" in text
    ins.append_note(tmp_path, "second")
    text = (tmp_path / "VELUNE.md").read_text(encoding="utf-8")
    assert text.index("- use uv for deps") < text.index("- second")


def test_append_note_inserts_inside_existing_section(tmp_path):
    (tmp_path / "VELUNE.md").write_text(
        "# P\n\n## Notes\n\n- old\n\n## Later\n\nkeep\n", encoding="utf-8"
    )
    ins.append_note(tmp_path, "new")
    text = (tmp_path / "VELUNE.md").read_text(encoding="utf-8")
    assert text.index("- new") < text.index("## Later")
    assert text.index("- old") < text.index("- new")


def test_append_note_rejects_empty(tmp_path):
    with pytest.raises(ValueError):
        ins.append_note(tmp_path, "   ")


def test_draft_mentions_commands(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    draft = ins.draft_instructions(tmp_path)
    assert draft.startswith(f"# {tmp_path.name}")
    assert "python -m pytest" in draft
    assert "ruff check" in draft
    assert "`src/`" in draft
    assert "## Notes" in draft


# ── REPL glue ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("# always run make test", True),
        ("#123 is broken", False),
        ("#", False),
        ("# ", False),
        ("# Title\nbody text", False),
        ("fix issue # 4", False),
    ],
)
def test_note_routing(text, expected):
    from velune.cli.handlers.instructions import is_note_input

    assert is_note_input(text) is expected


@pytest.mark.parametrize(
    ("declared", "lock", "manager"),
    [
        ("pnpm@10.1.0", "yarn.lock", "pnpm"),
        ("", "bun.lock", "bun"),
        ("other && command", "package-lock.json", "npm"),
    ],
)
def test_init_uses_the_project_package_manager(tmp_path, declared, lock, manager):
    import json

    manifest = {"packageManager": declared, "scripts": {"build": "vite build"}}
    (tmp_path / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / lock).touch()
    assert ("Build", f"{manager} run build") in ins._commands_for(tmp_path)


class _Console:
    def __init__(self):
        self.lines: list[str] = []

    def print(self, *args, **_kw):
        self.lines.append(" ".join(str(a) for a in args))


def _repl(workspace: Path):
    container = SimpleNamespace(get=lambda key: str(workspace))
    return SimpleNamespace(container=container, console=_Console())


def test_init_creates_then_refuses_overwrite(tmp_path):
    from velune.cli.handlers.instructions import cmd_init

    repl = _repl(tmp_path)
    asyncio.run(cmd_init(repl, ""))
    target = tmp_path / "VELUNE.md"
    assert target.exists()
    target.write_text("my edits", encoding="utf-8")
    asyncio.run(cmd_init(repl, ""))
    assert target.read_text(encoding="utf-8") == "my edits"
    assert any("already exists" in line for line in repl.console.lines)
    asyncio.run(cmd_init(repl, "--force"))
    assert target.read_text(encoding="utf-8") != "my edits"


def test_add_note_via_repl(tmp_path):
    from velune.cli.handlers.instructions import add_note

    repl = _repl(tmp_path)
    asyncio.run(add_note(repl, "# prefer pathlib"))
    assert "- prefer pathlib" in (tmp_path / "VELUNE.md").read_text(encoding="utf-8")


def test_instructions_reach_the_system_prompt(tmp_path):
    """The assembled turn context carries VELUNE.md in the system message."""
    from velune.cli.handlers import prompt_context

    (tmp_path / "VELUNE.md").write_text("ALWAYS-SAY-BANANA", encoding="utf-8")

    class _Container:
        def get(self, key):
            return str(tmp_path) if key == "runtime.workspace" else None

        def has(self, key):
            return False

        def is_ready(self, key):
            return True

    from velune.cli.modes import ModeManager

    repl = SimpleNamespace(
        container=_Container(),
        _mode_manager=ModeManager(),
        _conversation=[{"role": "user", "content": "hello"}],
    )
    model = SimpleNamespace(model_id="m", context_length=32_000)
    messages, _report, _intent, _conf = asyncio.run(
        prompt_context.build_turn_context(repl, "hello", model)
    )
    assert messages[0]["role"] == "system"
    assert "ALWAYS-SAY-BANANA" in messages[0]["content"]
