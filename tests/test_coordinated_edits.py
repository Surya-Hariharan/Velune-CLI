"""Ordered edits use the production preview, conflict tracker and rewind journal."""

import codecs

import pytest

from tests._fs_registry import production_registry
from velune.tools.filesystem import mutation as mut
from velune.tools.filesystem.edit import EditError
from velune.tools.terminal.diagnostics import source_locations


async def test_ordered_edits_preview_and_rewind(tmp_path):
    path = tmp_path / "page.ts"
    original = codecs.BOM_UTF8 + b"one\r\ntwo\r\ntwo\r\n"
    path.write_bytes(original)
    tool = production_registry(tmp_path).get("edit_file")
    args = {
        "file_path": path.name,
        "old_string": "one",
        "new_string": "first",
        "additional_edits": [
            {"old_string": "first\ntwo", "new_string": "start\ntwo"},
            {"old_string": "two", "new_string": "other", "replace_all": True},
        ],
    }
    expected = "start\r\nother\r\nother\r\n"
    assert tool.preview(args) == (path, expected)
    assert path.read_bytes() == original
    journal = mut.TurnJournal()
    token = mut.set_active_journal(journal)
    try:
        await tool.execute(**args)
    finally:
        mut.reset_active_journal(token)
    assert path.read_bytes() == codecs.BOM_UTF8 + expected.encode()
    assert len(journal.entries) == 1
    assert not journal.rewind().skipped
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "extra",
    [
        [{"old_string": "missing", "new_string": "c"}],
        [{"old_string": "b", "new_string": "c"}],
        [{"old_string": "b", "new_string": "c", "replace_all": "false"}],
        [{"file_path": "elsewhere", "old_string": "a", "new_string": "c"}],
        [{"old_string": "x", "new_string": "a"}],
        [{}] * 16,
        "bad",
    ],
)
async def test_invalid_batch_never_writes(tmp_path, extra):
    path = tmp_path / "test.txt"
    path.write_text("abb")
    tool = production_registry(tmp_path).get("edit_file")
    args = {"file_path": path.name, "old_string": "a", "new_string": "x", "additional_edits": extra}
    assert tool.preview(args) is None
    with pytest.raises(EditError):
        await tool.execute(**args)
    assert path.read_text() == "abb"


async def test_batch_respects_stale_read_and_size_limit(tmp_path, monkeypatch):
    path = tmp_path / "app.py"
    path.write_text("aaa")
    registry = production_registry(tmp_path)
    await registry.get("read_file").execute(file_path=path.name)
    tool = registry.get("edit_file")
    args = {
        "file_path": path.name,
        "old_string": "aaa",
        "new_string": "bb",
        "additional_edits": [{"old_string": "b", "new_string": "12345", "replace_all": True}],
    }
    path.write_text("aaa!")
    with pytest.raises(mut.FileConflictError):
        await tool.execute(**args)
    await registry.get("read_file").execute(file_path=path.name)
    monkeypatch.setattr(mut, "MAX_MUTATION_BYTES", 8)
    with pytest.raises(EditError, match="limit"):
        await tool.execute(**args)
    assert path.read_text() == "aaa!"


def test_command_locations_are_relative_bounded_and_unique(tmp_path):
    cwd = tmp_path / "frontend"
    stderr = (
        'File "../../outside.py", line 4\n'
        'File "<stdin>", line 8\n'
        "at https://example.org/app.js:6:1\n"
        "src/Button.tsx(12,8): error TS1005\n"
        "src/Button.tsx(12,8): error TS1005\n"
        f"    at main ({cwd / 'start.js'}:9:3)\n"
    )
    stdout = "\x1b[31m../lib.py:4:2: E999\x1b[0m"
    assert source_locations(tmp_path, cwd, stderr, stdout) == [
        {"file_path": "frontend/start.js", "line": 9, "column": 3},
        {"file_path": "frontend/src/Button.tsx", "line": 12, "column": 8},
        {"file_path": "lib.py", "line": 4, "column": 2},
    ]
    assert len(source_locations(tmp_path, cwd, "", "\n".join(f"f.py:{n}" for n in range(50)))) == 8
