"""Exercise installation swaps without compiling Rust or loading a GPU driver."""

from pathlib import Path

import pytest

from scripts.build_engine import cargo, check_budget, publish


def test_build_guard_reserves_full_budget_only_at_startup():
    check_budget(7150, 0, 2900, 4250, startup=True)
    check_budget(4250, 2900, 2900, 4250, startup=False)
    for available, used in [(4249, 100), (6000, 2901)]:
        with pytest.raises(SystemExit, match="memory guard"):
            check_budget(available, used, 2900, 4250, startup=False)


def test_preflight_blocks_cargo_before_launch(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import psutil

    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=7149 << 20))
    monkeypatch.setattr(psutil, "Popen", lambda *a, **kw: pytest.fail("started Cargo"))
    with pytest.raises(SystemExit, match="need 7150 MiB"):
        cargo(["build"], tmp_path, 1, (2900, 4250))


def test_guard_stops_compiler_children_on_combined_limit(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    import psutil

    parent, compiler = Mock(), Mock()
    parent.poll.return_value = None
    parent.children.return_value = [compiler]
    parent.memory_info.return_value = SimpleNamespace(rss=100 << 20)
    compiler.memory_info.return_value = SimpleNamespace(rss=(2800 << 20) + 1)
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=8000 << 20))
    monkeypatch.setattr(psutil, "Popen", lambda *a, **kw: parent)
    monkeypatch.setattr(psutil, "wait_procs", Mock())
    with pytest.raises(SystemExit, match="2901 MiB"):
        cargo(["build"], tmp_path, 1, (2900, 4250))
    parent.kill.assert_called_once()
    compiler.kill.assert_called_once()


def test_publish_rolls_back_on_locked_directory(tmp_path, monkeypatch):
    install = tmp_path / "installation"
    staged = tmp_path / "staged"
    for path in (install, staged):
        path.mkdir()
        (path / "installation.json").write_text(path.name)
    rename = Path.rename

    def locked(path, destination):
        if path == staged:
            raise PermissionError("locked")
        return rename(path, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", locked)
        with pytest.raises(PermissionError):
            publish(staged, install)
    assert (install / "installation.json").read_text() == "installation"
    publish(staged, install)
    assert (install / "installation.json").read_text() == "staged"
    assert not (tmp_path / "installation.previous").exists()


def test_publish_preserves_unrelated_files(tmp_path):
    install = tmp_path / "installation"
    install.mkdir()
    mine = install / "mine"
    mine.write_text("keep")
    with pytest.raises(RuntimeError, match="unrecognized"):
        publish(tmp_path / "staged", install)
    assert mine.read_text() == "keep"
