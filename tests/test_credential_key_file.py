"""Saved API keys stay readable on a host with no keyring and no passphrase.

Each step runs in its own process. That matters: the defect was an encryption key that differed
between processes, and the process that saved always read its own value back correctly.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

pytestmark = pytest.mark.timeout(120)
WORKER = Path(__file__).with_name("_key_worker.py")
SECRET = "sk-test-key-file-0123456789"
BACKENDS = pytest.mark.parametrize("backend", ["fail", "null"])


def run(config, backend, node, *action, code=0, **env) -> str:
    full = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    full.pop("VELUNE_MASTER_PASSPHRASE", None)
    full["PYTHONPATH"] = str(WORKER.parent.parent)
    full["PYTHONUTF8"] = "1"
    full.update(env)
    proc = subprocess.run(
        [sys.executable, str(WORKER), str(config), backend, str(node), *action],
        capture_output=True, text=True, encoding="utf-8", timeout=60, env=full,
        stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert proc.returncode == code, proc.stdout + proc.stderr
    return proc.stdout


def old_store(config: Path, node: int) -> bytes:
    """A store as 0.9.12 wrote it with no keyring: encrypted with the machine-derived key."""
    import hashlib
    import json

    key = hashlib.sha256(str(node).encode() + b"velune_fallback_salt_v1").digest()
    table = {"providers": {"openai": {"key": SECRET, "status": "verified"}}}
    nonce = b"\x01" * 12
    blob = nonce + AESGCM(key).encrypt(nonce, json.dumps(table).encode(), None)
    config.mkdir(parents=True, exist_ok=True)
    (config / "credentials.json").write_bytes(blob)
    return blob


@BACKENDS
def test_a_saved_key_is_readable_in_the_next_process(tmp_path, backend):
    run(tmp_path, backend, 111, "save", "groq", SECRET)
    assert f"value={SECRET}" in run(tmp_path, backend, 222, "get", "groq")
    run(tmp_path, backend, 333, "save", "openai", "sk-second")
    out = run(tmp_path, backend, 444, "get", "groq")
    assert f"value={SECRET}" in out and "error=None" in out


def test_files_are_private_and_hold_no_plaintext(tmp_path):
    run(tmp_path, "fail", 1, "save", "groq", SECRET)
    for path in tmp_path.iterdir():
        assert SECRET.encode() not in path.read_bytes(), path
    if os.name != "nt":
        assert (tmp_path / "master.key").stat().st_mode & 0o077 == 0
    else:
        assert (tmp_path / "master.key").read_bytes().startswith(b"VLNK1D")


def test_reading_never_creates_a_key(tmp_path):
    run(tmp_path, "fail", 1, "get", "groq")
    assert not (tmp_path / "master.key").exists()


def test_an_old_store_opens_and_moves_to_the_key_file_on_the_next_save(tmp_path):
    before = old_store(tmp_path, 777)
    assert f"value={SECRET}" in run(tmp_path, "fail", 777, "get", "openai")
    assert (tmp_path / "credentials.json").read_bytes() == before, "reading must not rewrite it"
    run(tmp_path, "fail", 777, "save", "groq", "gsk-new")
    assert (tmp_path / "credentials.json.bak").read_bytes() == before
    # From here on the machine id no longer matters.
    assert f"value={SECRET}" in run(tmp_path, "fail", 888, "get", "openai")
    assert "value=gsk-new" in run(tmp_path, "fail", 999, "get", "groq")


@pytest.mark.parametrize("step", ["before-key-file", "after-key-file", "before-store-swap"])
def test_a_crash_during_migration_loses_nothing(tmp_path, step):
    old_store(tmp_path, 777)
    run(tmp_path, "fail", 777, "save", "groq", "gsk-new", code=9, VELUNE_TEST_DIE_AT=step)
    assert f"value={SECRET}" in run(tmp_path, "fail", 777, "get", "openai")
    run(tmp_path, "fail", 777, "save", "groq", "gsk-new")
    assert f"value={SECRET}" in run(tmp_path, "fail", 5, "get", "openai")


def test_a_damaged_key_file_is_never_replaced(tmp_path):
    run(tmp_path, "fail", 1, "save", "groq", SECRET)
    good, store = (tmp_path / "master.key").read_bytes(), tmp_path / "credentials.json"
    before = store.read_bytes()
    (tmp_path / "master.key").write_bytes(b"VLNK1Rshort")
    assert "refused" in run(tmp_path, "fail", 1, "save", "openai", "sk-x", code=4)
    assert (tmp_path / "master.key").read_bytes() == b"VLNK1Rshort"
    assert store.read_bytes() == before
    (tmp_path / "master.key").write_bytes(good)
    assert f"value={SECRET}" in run(tmp_path, "fail", 1, "get", "groq")


def test_a_damaged_key_file_with_no_store_refuses_the_save(tmp_path):
    (tmp_path / "master.key").write_bytes(b"garbage")
    out = run(tmp_path, "fail", 1, "save", "groq", SECRET, code=4)
    assert "damaged" in out
    assert not (tmp_path / "credentials.json").exists()


def test_a_key_that_cannot_be_stored_fails_the_save(tmp_path):
    (tmp_path / "master.key").mkdir()  # unreadable and unwritable on every platform
    run(tmp_path, "fail", 1, "save", "groq", SECRET, code=4)
    assert not (tmp_path / "credentials.json").exists()


def test_first_saves_at_the_same_moment_agree_on_one_key(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(WORKER.parent.parent)}
    env.pop("VELUNE_MASTER_PASSPHRASE", None)
    procs = [
        subprocess.Popen(
            [sys.executable, str(WORKER), str(tmp_path), "fail", str(i), "save", p, f"sk-{p}"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        for i, p in enumerate(("groq", "openai", "mistral"))
    ]  # fmt: skip
    for proc in procs:
        out, _ = proc.communicate(timeout=60)
        assert proc.returncode == 0, out
    for provider in ("groq", "openai", "mistral"):
        assert f"value=sk-{provider}" in run(tmp_path, "fail", 42, "get", provider)


# ── passphrase protection ────────────────────────────────────────────────────


def test_a_passphrase_store_is_never_downgraded_to_the_key_file(tmp_path):
    run(tmp_path, "fail", 1, "save", "groq", SECRET, VELUNE_MASTER_PASSPHRASE="right")
    assert not (tmp_path / "master.key").exists()
    before = (tmp_path / "credentials.json").read_bytes()
    out = run(tmp_path, "fail", 1, "save", "openai", "sk-x", code=4)
    assert "VELUNE_MASTER_PASSPHRASE" in out
    run(tmp_path, "fail", 1, "save", "openai", "x", code=4, VELUNE_MASTER_PASSPHRASE="wrong")
    assert (tmp_path / "credentials.json").read_bytes() == before
    assert "value=None" in run(tmp_path, "fail", 1, "get", "groq", VELUNE_MASTER_PASSPHRASE="wrong")
    assert SECRET in run(tmp_path, "fail", 2, "get", "groq", VELUNE_MASTER_PASSPHRASE="right")


def test_setting_a_passphrase_later_upgrades_the_store(tmp_path):
    run(tmp_path, "fail", 1, "save", "groq", SECRET)
    run(tmp_path, "fail", 1, "save", "openai", "sk-x", VELUNE_MASTER_PASSPHRASE="pw")
    assert "value=None" in run(tmp_path, "fail", 1, "get", "openai"), "the key file still opens it"
    assert SECRET in run(tmp_path, "fail", 9, "get", "groq", VELUNE_MASTER_PASSPHRASE="pw")


def test_a_stored_passphrase_survives_a_changing_machine_id(tmp_path, monkeypatch):
    from velune.providers import crypto

    monkeypatch.setattr(crypto, "user_config_dir", lambda _n: str(tmp_path))
    monkeypatch.setattr(crypto, "_dpapi_encrypt", lambda _b: None)  # the POSIX path
    nodes = iter(range(1, 50))
    monkeypatch.setattr(crypto.uuid, "getnode", lambda: next(nodes))
    assert crypto._persist_passphrase("correct horse") is True
    assert crypto._stored_passphrase() == "correct horse"
    assert b"correct horse" not in (tmp_path / "master.passphrase").read_bytes()


# ── a store whose key is already gone ────────────────────────────────────────


def test_a_lost_store_can_be_repaired_and_used_again(tmp_path):
    before = old_store(tmp_path, 777)
    out = run(tmp_path, "fail", 778, "get", "openai")
    assert "provider repair" in out and "locked" not in out
    run(tmp_path, "fail", 778, "save", "groq", "gsk-new", code=4)
    assert (tmp_path / "credentials.json").read_bytes() == before
    run(tmp_path, "fail", 778, "repair")
    aside = list(tmp_path.glob("credentials.json.unreadable-*"))
    assert [p.read_bytes() for p in aside] == [before]
    run(tmp_path, "fail", 778, "save", "groq", "gsk-new")
    assert "value=gsk-new" in run(tmp_path, "fail", 779, "get", "groq")


# ── backups ──────────────────────────────────────────────────────────────────


def test_a_backup_restores_on_another_machine(tmp_path, monkeypatch):
    import tarfile

    from velune.providers import crypto, keystore
    from velune.recovery import archive

    monkeypatch.delenv("VELUNE_MASTER_PASSPHRASE", raising=False)
    monkeypatch.setattr(crypto, "_keyring_lookup", lambda: (None, False))

    def machine(name: str, node: int) -> Path:
        config = tmp_path / name
        config.mkdir(exist_ok=True)
        for module in (crypto, keystore):
            monkeypatch.setattr(module, "user_config_dir", lambda _n, c=config: str(c))
        monkeypatch.setattr(crypto.uuid, "getnode", lambda: node)
        keystore._manager._init()
        return config

    try:
        one = machine("one", 1)
        keystore.save_key("groq", SECRET)
        path = tmp_path / "backup.tar.gz"
        archive.create_backup(
            path, include={"providers"}, with_secrets=True, secrets_passphrase="backup-pass"
        )
        key = (one / "master.key").read_bytes()
        with tarfile.open(path) as tar:
            files = {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}
        assert any(name.endswith("providers.json.enc") for name in files)
        assert not [n for n in files if "master" in n or "credentials" in n]
        for data in files.values():
            assert SECRET.encode() not in data
            assert key not in data and crypto._read_key_file() not in data

        two = machine("two", 2)
        archive.restore_backup(path, include={"providers"}, secrets_passphrase="wrong")
        assert keystore.get_key("groq") is None
        archive.restore_backup(path, include={"providers"}, secrets_passphrase="backup-pass")
        assert keystore.get_key("groq") == SECRET
        assert (two / "master.key").read_bytes() != key
    finally:
        monkeypatch.undo()
        keystore._manager._init()
