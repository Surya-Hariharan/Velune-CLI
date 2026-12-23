"""``/skills create | view | delete | use`` (cli/handlers/skills.py, swarm/user_skills.py)."""

from __future__ import annotations

import io
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from rich.console import Console

from velune.cli.handlers import skills
from velune.swarm.library import LibraryError, parse_skill_text

PLAIN = "---\nname: House Style\ndescription: How we write\n---\nUse short sentences.\n"
TEAM = """---
name: Docs
description: Write docs
team: [reader, author]
flow: "reader > author"
---
Shared.

## reader
Read.

## author
Write.
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    return tmp_path / "home" / ".velune" / "skills"


@pytest.fixture
def repl(tmp_path, home):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    return SimpleNamespace(
        console=Console(file=io.StringIO(), width=300),
        container=SimpleNamespace(get=lambda key: str(workspace)),
        _plugin_manager=None,
        workspace=workspace,
    )


@pytest.fixture
def tty(monkeypatch):
    monkeypatch.setattr(skills, "is_interactive_tty", lambda: True)


@pytest.fixture
def confirm(monkeypatch):
    mock = AsyncMock(return_value=True)
    monkeypatch.setattr("velune.cli.handlers.confirm.confirm_destructive", mock)
    return mock


async def run(repl, args: str) -> str:
    repl.console.file.seek(0)
    repl.console.file.truncate()
    await skills.cmd_skills(repl, args)
    return repl.console.file.getvalue()


def put(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)
    return path


# ── create ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("gap", [" ", "\n"])
async def test_create_from_pasted_contents(repl, home, newline, gap):
    out = await run(repl, "create" + gap + PLAIN.replace("\n", newline))
    assert "Created skill 'house-style'" in out and "/skills use house-style" in out
    assert (home / "house-style" / "SKILL.md").read_text(encoding="utf-8") == PLAIN
    skill = skills.load_library(repl).skill("house-style")
    assert (skill.team, skill.default_permission, skill.source) == (
        ("worker",),
        "read-only",
        "user",
    )


async def test_create_keeps_a_team(repl, home):
    assert "reader → author" in await run(repl, f"create {TEAM}")


async def test_create_from_a_quoted_path_with_spaces(repl, home, tmp_path):
    source = put(tmp_path / "my notes" / "Team Rules.md", PLAIN)
    assert "Created skill 'team-rules'" in await run(repl, f'create "{source}"')
    assert source.exists()


async def test_create_from_a_folder_relative_to_the_workspace(repl, home):
    put(repl.workspace / "drafts" / "lint" / "SKILL.md", PLAIN)
    put(repl.workspace / "drafts" / "lint" / "extra.txt", "x")
    out = await run(repl, "create drafts/lint")
    assert "Created skill 'lint'" in out and "not: extra.txt" in out
    assert [p.name for p in (home / "lint").iterdir()] == ["SKILL.md"]


async def test_create_from_a_file_with_a_byte_order_mark(repl, home, tmp_path):
    source = put(tmp_path / "bom.md", PLAIN, "utf-8-sig")
    assert "Created skill 'bom'" in await run(repl, f"create {source}")


async def test_plain_instructions_get_frontmatter(repl, home, tmp_path):
    source = put(tmp_path / "tone.md", '# Be "kind": always\n\nSay please.\n')
    await run(repl, f"create {source}")
    skill = skills.load_library(repl).skill("tone")
    assert skill.description == 'Be "kind": always' and "Say please." in skill.body


async def test_pasted_text_without_a_name_asks_for_one(repl, home, tty, monkeypatch):
    monkeypatch.setattr(skills, "ask", AsyncMock(return_value="My Tone!"))
    assert "Created skill 'my-tone'" in await run(repl, "create Be kind.\nSay please.")
    monkeypatch.setattr(skills, "ask", AsyncMock(return_value=None))
    assert "Cancelled" in await run(repl, "create Be kind.\nSay please.")


@pytest.mark.parametrize(
    ("given", "reason"),
    [
        (PLAIN.replace("House Style", "coding"), "already exists (builtin)"),
        (TEAM.replace("> author", "> ghost"), "not in the team"),
        ("---\nname: empty\n---\n", "no instructions"),
        ("---\nname: x\nflow: a > b\n---\nbody", "lists no roles"),
        ("---\nname: '!!'\n---\nbody", "needs a 'name:'"),
        ("nowhere.md", "no skill file at"),
        (PLAIN + "x" * 200_000, "at most 100 KB"),
    ],
    ids=["builtin-name", "bad-flow", "empty", "flow-no-team", "no-name", "no-file", "too-big"],
)
async def test_a_bad_skill_writes_nothing(repl, home, given, reason):
    assert reason in await run(repl, f"create {given}")
    assert not home.exists()


async def test_create_never_overwrites(repl, home):
    await run(repl, f"create {PLAIN}")
    out = await run(repl, f"create {PLAIN.replace('short', 'long')}")
    assert "already exists (user)" in out
    assert "short" in (home / "house-style" / "SKILL.md").read_text(encoding="utf-8")
    (home / "half-made").mkdir()
    out = await run(repl, f"create {PLAIN.replace('House Style', 'half made')}")
    assert "delete it first" in out


async def test_the_box_reopens_with_the_text_and_the_reason(repl, home, tty, monkeypatch):
    box = AsyncMock(side_effect=["nowhere.md", PLAIN])
    monkeypatch.setattr(skills, "text_input", box)
    assert "Created skill 'house-style'" in await run(repl, "create")
    second = box.await_args_list[1].kwargs
    assert second["default"] == "nowhere.md" and "no skill file at" in second["hint"]


async def test_leaving_the_box_creates_nothing(repl, home, tty, monkeypatch):
    monkeypatch.setattr(skills, "text_input", AsyncMock(return_value=skills.BACK))
    assert "Cancelled" in await run(repl, "create")
    assert not home.exists()


def test_an_empty_team_is_still_an_error():
    with pytest.raises(LibraryError, match="lists no roles"):
        parse_skill_text(TEAM.replace("[reader, author]", "[]"), "docs", "user")


# ── view ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("word", ["view", "show"])
async def test_view_prints_a_skill(repl, word):
    assert "Writers: implementer, tester" in await run(repl, f"{word} coding")


async def test_view_without_a_name_picks_one(repl, tty, monkeypatch):
    monkeypatch.setattr(skills, "single_select", AsyncMock(return_value="read-only"))
    assert "Max tool calls" in await run(repl, "view")
    monkeypatch.setattr(skills, "single_select", AsyncMock(return_value=skills.CANCEL))
    assert await run(repl, "view") == ""


async def test_without_a_terminal_the_usage_is_printed(repl, home, monkeypatch):
    monkeypatch.setattr(skills, "is_interactive_tty", lambda: False)
    await run(repl, f"create {PLAIN}")
    for word in ("create", "view", "delete"):
        assert f"/skills {word} <" in await run(repl, word)


async def test_brackets_in_a_skill_do_not_break_the_output(repl, home, tmp_path):
    text = "---\nname: '[/x] odd'\ndescription: '[/bold] text'\n---\nBody.\n"
    await run(repl, f"create {put(tmp_path / 'odd.md', text)}")
    out = await run(repl, "view odd")
    assert "[/x] odd" in out and "[/bold] text" in out


# ── delete ──────────────────────────────────────────────────────────────────


async def test_delete_asks_and_removes_the_folder(repl, home, confirm):
    await run(repl, f"create {PLAIN}")
    put(home / "house-style" / "notes.txt", "x")
    out = await run(repl, "delete House-Style")
    assert "notes.txt" in out and "Deleted skill 'house-style'" in out
    assert not (home / "house-style").exists()
    confirm.assert_awaited_once()


async def test_delete_declined_keeps_the_skill(repl, home, confirm):
    confirm.return_value = False
    await run(repl, f"create {PLAIN}")
    assert "Nothing was deleted" in await run(repl, "delete house-style")
    assert (home / "house-style" / "SKILL.md").exists()


async def test_a_broken_skill_can_be_deleted(repl, home, confirm):
    put(home / "broken" / "SKILL.md", "no frontmatter")
    assert "Deleted" in await run(repl, "delete broken")
    assert not (home / "broken").exists()


async def test_delete_without_a_name_picks_one(repl, home, tty, confirm, monkeypatch):
    assert "no skills of your own" in await run(repl, "delete")
    await run(repl, f"create {PLAIN}")
    pick = AsyncMock(return_value="house-style")
    monkeypatch.setattr(skills, "single_select", pick)
    await run(repl, "delete")
    assert [o.id for o in pick.await_args.args[1]] == ["house-style"]
    assert not (home / "house-style").exists()


@pytest.mark.parametrize(
    ("name", "reason"),
    [("coding", "built into Velune"), ("nope", "no skill named"), ("../..", "no skill named")],
)
async def test_delete_refuses_what_is_not_yours(repl, home, confirm, name, reason):
    assert reason in await run(repl, f"delete {name}")
    confirm.assert_not_awaited()


async def test_delete_refuses_a_link_out_of_the_folder(repl, home, confirm, tmp_path):
    outside = put(tmp_path / "precious" / "SKILL.md", PLAIN).parent
    home.mkdir(parents=True)
    try:
        os.symlink(outside, home / "linked", target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(outside), str(home / "linked"))
    assert "link to somewhere else" in await run(repl, "delete linked")
    assert (outside / "SKILL.md").exists()
    confirm.assert_not_awaited()


# ── use ─────────────────────────────────────────────────────────────────────


async def test_use_runs_the_skill_on_the_task(repl, monkeypatch):
    council = AsyncMock()
    monkeypatch.setattr("velune.cli.handlers.council.execute_council_task", council)
    await run(repl, "use coding fix it:\n  keep  this")
    council.assert_awaited_once_with(repl, "fix it:\n  keep  this", skill="coding")
    assert "Usage" in await run(repl, "use coding")
    assert "no skill named 'nope'" in await run(repl, "use nope do it")
    assert council.await_count == 1


async def test_an_unknown_option_is_named(repl):
    assert "Unknown option: frob" in await run(repl, "frob")
