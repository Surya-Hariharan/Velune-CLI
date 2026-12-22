"""Encryption layer for Velune's persistent credentials.

This module provides AES-GCM encryption for the credentials.json file.
It attempts to use the OS keyring (Credential Manager / Keychain) to store
a randomly generated 256-bit master key. If the keyring is unavailable, it
prefers a key derived from the ``VELUNE_MASTER_PASSPHRASE`` environment
variable (PBKDF2-HMAC-SHA256) — suitable for headless servers, Docker, and
CI — and only as a last resort uses a random key kept in a private file next to
the store (``master.key``), so credentials are never written in the clear.

That last key used to be derived from the network card's address. Where Python
cannot read one (containers, some VMs) ``uuid.getnode()`` returns a *new random
number in every process*, so a key was saved, read back correctly by the same
process, and could never be decrypted again. The old derivation is kept only to
open stores written with it; the next save moves them to the key file.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from platformdirs import user_config_dir

from velune.core import privatefile
from velune.core.filelock import locked
from velune.core.terminal_guard import screen_owned

logger = logging.getLogger("velune.providers.crypto")

_SERVICE = "velune"
_USERNAME = "master_key"

_PBKDF2_ITERATIONS = 390_000
_SALT_LEN = 16
_NONCE_LEN = 12

#: Format markers prefixed to the persisted passphrase file so reads can tell
#: encrypted-at-rest content apart from a pre-existing plaintext file left by
#: an older Velune version (which gets migrated in place, see
#: :func:`_stored_passphrase`).
_PASSPHRASE_MAGIC_DPAPI = b"VLNP1D"
_PASSPHRASE_MAGIC_AESGCM = b"VLNP1A"

#: The same for ``master.key``: DPAPI-wrapped, or the raw key in a private file.
_KEY_MAGIC_DPAPI = b"VLNK1D"
_KEY_MAGIC_RAW = b"VLNK1R"
_KEY_LEN = 32

#: CryptProtectData/CryptUnprotectData flag suppressing any OS UI prompt.
_DPAPI_CRYPTPROTECT_UI_FORBIDDEN = 0x1

#: Optional env var holding a user secret used to derive the master key when no
#: OS keyring is available (headless servers, Docker, CI). Vastly stronger than
#: the machine-derived fallback and portable across machines.
_ENV_PASSPHRASE = "VELUNE_MASTER_PASSPHRASE"

#: Versioned static salt for the passphrase-derived *master* key. Static (not
#: random) so the same passphrase yields the same key across runs without
#: persisting a salt beside the ciphertext — this keeps the on-disk
#: ``nonce + ciphertext`` format unchanged. PBKDF2 at the iteration count above
#: over a real user secret is still far stronger than the machine key.
_MASTER_PASSPHRASE_SALT = b"velune_master_passphrase_salt_v1"

#: Guard so the "weak at-rest protection" warning is emitted at most once.
_warned_no_protection = False


class DecryptionError(Exception):
    """Raised when passphrase-based decryption fails (wrong passphrase or corrupt data)."""


class MasterKeyUnavailable(RuntimeError):
    """The master key protecting the credential store cannot be reached or created right now."""


def _get_machine_id() -> str:
    """Generate a machine-specific ID as a fallback."""
    try:
        # Get stable hardware node ID
        node = uuid.getnode()
        return str(node)
    except Exception:
        return "fallback_machine_id"


def _get_fallback_key() -> bytes:
    """The retired machine-derived key. Only ever used to *open* old data.

    Not stable on every machine (see the module docstring), so nothing new may
    be encrypted with it. Retained unchanged so stores previously encrypted
    under this key remain decryptable.
    """
    machine_id = _get_machine_id().encode("utf-8")
    salt = b"velune_fallback_salt_v1"

    hasher = hashlib.sha256()
    hasher.update(machine_id)
    hasher.update(salt)
    return hasher.digest()


def _key_file_path() -> Path:
    return Path(user_config_dir("Velune")) / "master.key"


def _read_key_file() -> bytes | None:
    """The key in ``master.key``, or None when there is no such file. Never creates it.

    Raises :class:`MasterKeyUnavailable` for a file that exists but holds no
    usable key: replacing it would orphan whatever it encrypts.
    """
    path = _key_file_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise MasterKeyUnavailable(
            f"The encryption key at {path} could not be read: {exc}"
        ) from exc
    key: bytes | None = None
    if raw.startswith(_KEY_MAGIC_DPAPI):
        key = _dpapi_decrypt(raw[len(_KEY_MAGIC_DPAPI) :])
    elif raw.startswith(_KEY_MAGIC_RAW):
        key = raw[len(_KEY_MAGIC_RAW) :]
    if key is None or len(key) != _KEY_LEN:
        raise MasterKeyUnavailable(
            f"The encryption key at {path} is damaged or belongs to another user account. "
            "Nothing was changed. Restore that file from a backup, or move it aside and run "
            "`velune provider repair`, then add your keys again."
        )
    return key


def _key_file_key() -> bytes:
    """The key in ``master.key``, created on first use.

    The file is flushed to disk and read back before the key is returned, so
    nothing is ever encrypted with a key that a later process cannot load.
    """
    key = _read_key_file()
    if key is not None:
        return key
    path = _key_file_path()
    try:
        with locked(path):  # two first saves at once must agree on one key
            key = _read_key_file()
            if key is not None:
                return key
            new = os.urandom(_KEY_LEN)
            wrapped = _dpapi_encrypt(new) if os.name == "nt" else None
            blob = _KEY_MAGIC_DPAPI + wrapped if wrapped is not None else _KEY_MAGIC_RAW + new
            privatefile.write_private_bytes(path, blob)
            if _read_key_file() != new:
                raise MasterKeyUnavailable(f"The encryption key at {path} could not be read back.")
            return new
    except OSError as exc:  # includes a lock timeout
        raise MasterKeyUnavailable(
            f"No encryption key could be stored at {path} ({exc}), so nothing was saved. "
            "Make that folder writable, or set VELUNE_MASTER_PASSPHRASE."
        ) from exc


def _file_based_keys() -> Iterator[bytes]:
    """Keys that may have encrypted data on a host without a keyring: current, then retired."""
    try:
        key = _read_key_file()
    except MasterKeyUnavailable as exc:
        logger.debug("%s", exc)
        key = None
    if key is not None:
        yield key
    yield _get_fallback_key()


def _passphrase_file_path() -> Path:
    """Where a passphrase entered at the first-run prompt is persisted.

    The passphrase is written encrypted-at-rest (see :func:`_protect_passphrase`)
    so the user is asked exactly once rather than every process start, without
    ever putting the plaintext secret on disk. File permissions (0600 / a
    current-user-only Windows ACL) are applied on top as defense in depth, same
    tier as the credentials file itself.
    """
    return Path(user_config_dir("Velune")) / "master.passphrase"


def _windll():  # noqa: ANN202 - deliberately untyped; ctypes.windll only exists on win32
    """``ctypes.windll`` fetched via getattr so this module still type-checks on non-Windows CI."""
    import ctypes

    return getattr(ctypes, "windll", None)


def _dpapi_encrypt(plaintext: bytes) -> bytes | None:
    """Encrypt *plaintext* with Windows DPAPI, scoped to the current user.

    DPAPI derives and manages its own key from the user's Windows login
    credentials — nothing keeps it beside the ciphertext, and only the same
    user on the same machine can decrypt it. Returns None (never raises) if
    DPAPI is unavailable, so the caller can fall back to AES-GCM.
    """
    try:
        import ctypes
        import ctypes.wintypes as wintypes

        windll = _windll()
        if windll is None:
            return None

        class _DataBlob(ctypes.Structure):
            _fields_ = (("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char)))

        buf = ctypes.create_string_buffer(plaintext, len(plaintext))
        blob_in = _DataBlob(len(plaintext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DataBlob()
        ok = windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            _DPAPI_CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(blob_out),
        )
        if not ok:
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            windll.kernel32.LocalFree(blob_out.pbData)
    except Exception as e:
        logger.debug("DPAPI encrypt unavailable (non-fatal): %s", e)
        return None


def _dpapi_decrypt(blob: bytes) -> bytes | None:
    """Reverse of :func:`_dpapi_encrypt`. Returns None on any failure."""
    try:
        import ctypes
        import ctypes.wintypes as wintypes

        windll = _windll()
        if windll is None:
            return None

        class _DataBlob(ctypes.Structure):
            _fields_ = (("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char)))

        buf = ctypes.create_string_buffer(blob, len(blob))
        blob_in = _DataBlob(len(blob), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _DataBlob()
        ok = windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in),
            None,
            None,
            None,
            None,
            _DPAPI_CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(blob_out),
        )
        if not ok:
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            windll.kernel32.LocalFree(blob_out.pbData)
    except Exception as e:
        logger.debug("DPAPI decrypt failed (non-fatal): %s", e)
        return None


def _protect_passphrase(passphrase: str) -> bytes:
    """Encrypt *passphrase* for at-rest storage; never returns plaintext.

    Prefers Windows DPAPI (OS-managed key tied to the current user account).
    Everywhere else — and if DPAPI is unavailable — falls back to AES-GCM
    with the key from ``master.key``, so the passphrase itself is never on disk
    in the clear. Both files are private to the current user.
    """
    data = passphrase.encode("utf-8")
    if os.name == "nt":
        dpapi_blob = _dpapi_encrypt(data)
        if dpapi_blob is not None:
            return _PASSPHRASE_MAGIC_DPAPI + dpapi_blob

    nonce = os.urandom(_NONCE_LEN)
    ciphertext = AESGCM(_key_file_key()).encrypt(nonce, data, None)
    return _PASSPHRASE_MAGIC_AESGCM + nonce + ciphertext


def _unprotect_passphrase(raw: bytes) -> str | None:
    """Decrypt bytes produced by :func:`_protect_passphrase`.

    Returns None (never raises) on a corrupt or unrecognized blob so callers
    treat it the same as "no passphrase stored" rather than crashing.
    """
    if raw.startswith(_PASSPHRASE_MAGIC_DPAPI):
        plaintext = _dpapi_decrypt(raw[len(_PASSPHRASE_MAGIC_DPAPI) :])
        return plaintext.decode("utf-8") if plaintext is not None else None

    if raw.startswith(_PASSPHRASE_MAGIC_AESGCM):
        payload = raw[len(_PASSPHRASE_MAGIC_AESGCM) :]
        if len(payload) < _NONCE_LEN:
            return None
        nonce, ciphertext = payload[:_NONCE_LEN], payload[_NONCE_LEN:]
        for key in _file_based_keys():
            try:
                return AESGCM(key).decrypt(nonce, ciphertext, None).decode("utf-8")
            except InvalidTag:
                continue
        return None

    return None


def _stored_passphrase() -> str | None:
    """Passphrase persisted by a previous first-run prompt, if any.

    Transparently migrates a legacy plaintext ``master.passphrase`` file (as
    written by Velune versions predating encrypted-at-rest storage) by
    re-persisting it through :func:`_persist_passphrase`, which overwrites the
    file with an encrypted blob — the plaintext never remains on disk once
    this returns.
    """
    try:
        raw = _passphrase_file_path().read_bytes()
    except OSError:
        return None
    if not raw:
        return None

    if raw.startswith(_PASSPHRASE_MAGIC_DPAPI) or raw.startswith(_PASSPHRASE_MAGIC_AESGCM):
        return _unprotect_passphrase(raw)

    # Legacy plaintext file from before this file was encrypted at rest.
    try:
        legacy = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    if not legacy:
        return None
    logger.info("Migrating legacy plaintext master-passphrase file to encrypted storage.")
    _persist_passphrase(legacy)
    return legacy


def _persist_passphrase(passphrase: str) -> bool:
    """Save *passphrase*, encrypted at rest; False if a later process could not read it.

    Written through :func:`velune.core.privatefile.write_private_bytes`: the file is created
    mode 0600 / ACL-restricted *before* any data is written and then renamed into place, so the
    (machine-key-encrypted, on POSIX) blob is never readable by another user, even briefly.
    """
    path = _passphrase_file_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        privatefile.write_private_bytes(path, _protect_passphrase(passphrase))
        return _unprotect_passphrase(path.read_bytes()) == passphrase
    except (OSError, MasterKeyUnavailable) as e:
        logger.debug("Could not persist master passphrase: %s", e)
        return False


def _credentials_file_exists() -> bool:
    return (Path(user_config_dir("Velune")) / "credentials.json").exists()


def _stdin_is_null_device() -> bool:
    """True on Windows when stdin is ``NUL``, which ``isatty()`` calls a terminal.

    ``getpass`` then reads the console rather than stdin, so a script, service or
    CI job saving a key waited for ever for someone to type a passphrase.
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        import msvcrt

        windll = _windll()
        handle = getattr(msvcrt, "get_osfhandle")(sys.stdin.fileno())  # noqa: B009
        mode = ctypes.c_ulong()
        ok = windll.kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode))
        return not ok
    except Exception:  # no real file behind stdin: leave the decision to isatty()
        return False


_unattended: ContextVar[bool] = ContextVar("velune_unattended", default=False)


@contextmanager
def unattended() -> Iterator[None]:
    """Work nobody asked for (and every thread it starts) must not ask for a passphrase."""
    token = _unattended.set(True)
    try:
        yield
    finally:
        _unattended.reset(token)


def _prompt_for_passphrase() -> str | None:
    """Ask the user, once, to set a master passphrase.

    Only runs when stdin is a real terminal — never in tests, CI, or a
    piped/one-shot invocation, where blocking on input would hang the
    process. Any failure (no tty despite the check, Ctrl-C, EOF) is treated
    as "skip" rather than propagated, since declining just means falling
    back to the key file.
    """
    # The full-screen UI owns the keyboard: a prompt here would hang unseen.
    if _unattended.get() or screen_owned() or not sys.stdin.isatty() or _stdin_is_null_device():
        return None
    try:
        import getpass

        print(
            "\nNo OS keyring is available on this system, so Velune cannot "
            "auto-generate a secure encryption key for your stored API keys.\n"
            "Set a passphrase now for stronger at-rest protection than the "
            "key file Velune would otherwise create (press Enter to skip).",
            file=sys.stderr,
        )
        passphrase = getpass.getpass("Master passphrase (blank to skip): ")
        return passphrase.strip() or None
    except (EOFError, KeyboardInterrupt):
        return None
    except Exception as e:
        logger.debug("Passphrase prompt failed (non-fatal): %s", e)
        return None


def _passphrase_master_key() -> bytes | None:
    """Master key derived from a configured passphrase, or None if unset.

    Checks ``VELUNE_MASTER_PASSPHRASE`` first (explicit, session-scoped),
    then a passphrase persisted by a previous first-run prompt.
    """
    passphrase = os.environ.get(_ENV_PASSPHRASE) or _stored_passphrase()
    if not passphrase:
        return None
    return _derive_key_from_passphrase(passphrase, _MASTER_PASSPHRASE_SALT)


def _keyring_lookup() -> tuple[bytes | None, bool]:
    """Read the stored master key from the OS keyring without creating one.

    Returns ``(key, answered)``. ``answered`` is True only when the keyring
    actually responded — with a key, or with "no entry". A missing backend or a
    read that raised (locked keychain, D-Bus hiccup, Credential Manager busy)
    is ``(None, False)``: that says nothing about whether a master key exists,
    so it must never be taken as permission to generate a new one.
    """
    try:
        import keyring
    except Exception:
        return None, False
    try:
        key_b64 = keyring.get_password(_SERVICE, _USERNAME)
    except Exception as e:
        logger.debug("Keyring read failed (transient or unavailable): %s", e)
        return None, False
    if key_b64:
        try:
            return base64.b64decode(key_b64.encode("ascii")), True
        except Exception as e:
            # A damaged entry is not "no entry": overwriting it would orphan
            # whatever it used to encrypt.
            logger.debug("Keyring master key is unreadable: %s", e)
            return None, False
    return None, True


def keyring_missing() -> bool:
    """True when this system has no keyring at all, as opposed to one that is locked or busy."""
    try:
        import keyring
        from keyring.errors import NoKeyringError
    except Exception:
        return True
    try:
        keyring.get_password(_SERVICE, _USERNAME)
    except NoKeyringError:
        return True
    except Exception:
        return False
    return False


def keyring_answered() -> bool:
    """True when the OS keyring responded (with a key or "no entry") just now."""
    return _keyring_lookup()[1]


def _keyring_read_key() -> bytes | None:
    """The stored keyring master key, or None (absent *or* unreadable)."""
    return _keyring_lookup()[0]


def _keyring_create_key() -> bytes | None:
    """Generate and store a new random master key in the keyring; None if it can't.

    The entry is read back: keyring's ``null`` backend (the documented way to
    switch keyring off) accepts a write and keeps nothing, which would make
    everything encrypted with this key unreadable in the next process.
    """
    try:
        import keyring

        new_key = AESGCM.generate_key(bit_length=256)
        encoded = base64.b64encode(new_key).decode("ascii")
        keyring.set_password(_SERVICE, _USERNAME, encoded)
        if keyring.get_password(_SERVICE, _USERNAME) != encoded:
            logger.debug("The keyring did not keep the new master key; not using it.")
            return None
        return new_key
    except Exception as e:
        logger.debug("Keyring write failed: %s", e)
        return None


def _strong_master_key(*, create: bool) -> bytes | None:
    """The key from the keyring or a passphrase, or None.

    With *create*, a missing keyring key is made and a first-time user is asked
    for a passphrase.
    """
    key, answered = _keyring_lookup()
    if key is not None:
        return key
    # Only mint a new keyring key when the keyring positively said it has none.
    # Creating one after a *failed* read used to overwrite the real master key
    # whenever the read hiccupped, leaving credentials.json permanently
    # undecryptable — every stored API key lost across a restart.
    if answered and create:
        key = _keyring_create_key()
        if key is not None:
            return key

    pk = _passphrase_master_key()
    if pk is not None:
        return pk

    # First run (no credentials store yet), no keyring, no passphrase
    # configured anywhere: give the user one interactive chance to opt into
    # passphrase-based encryption before quietly using the key file for the
    # rest of this store's lifetime. Silently skipped outside a real terminal
    # (tests, CI, scripted/one-shot runs).
    if create and not _credentials_file_exists():
        chosen = _prompt_for_passphrase()
        if chosen:
            if not _persist_passphrase(chosen):
                raise MasterKeyUnavailable(
                    f"The passphrase could not be stored at {_passphrase_file_path()}, so nothing "
                    "was saved: the next start could not have read it. Make that folder writable, "
                    "or set VELUNE_MASTER_PASSPHRASE to the passphrase yourself."
                )
            return _derive_key_from_passphrase(chosen, _MASTER_PASSPHRASE_SALT)
    return None


def get_or_create_master_key(*, create: bool = True) -> bytes | None:
    """Return the master key, preferring the strongest source available.

    Order: existing keyring key → newly created keyring key → passphrase-derived
    key (``VELUNE_MASTER_PASSPHRASE``) → random key in ``master.key``. A one-time
    warning is emitted when only the key file remains. Raises
    :class:`MasterKeyUnavailable` when no lasting key can be had.

    ``create=False`` (reading) only looks: it returns None instead of creating,
    asking for or warning about anything.
    """
    key = _strong_master_key(create=create)
    if key is not None:
        return key
    if not create:
        return next(_file_based_keys())

    global _warned_no_protection
    if not _warned_no_protection:
        # The env var *name* is inlined as a literal (not passed as a %s arg)
        # so this log statement carries no reference to `_ENV_PASSPHRASE` —
        # CodeQL's clear-text-logging heuristic flags any variable named
        # like a secret regardless of what it actually holds (here, a
        # constant env-var name, never the passphrase value itself, which
        # lives only in the local `passphrase` var in _passphrase_master_key
        # and is never logged). Keep this literal in sync with
        # `_ENV_PASSPHRASE` above if that constant ever changes.
        logger.warning(
            "OS keyring unavailable and VELUNE_MASTER_PASSPHRASE not set — "
            "credentials are encrypted with a key kept in a private file next to "
            "them, which offers only weak at-rest protection. Set "
            "VELUNE_MASTER_PASSPHRASE to a strong secret for real encryption on "
            "this host."
        )
        _warned_no_protection = True
    return _key_file_key()


def _candidate_master_keys() -> Iterator[bytes]:
    """Yield keys to try when decrypting, most-likely first, de-duplicated.

    Ordering keyring -> passphrase -> key file -> retired machine key lets a
    store survive a transient keyring failure or a host that gained a
    passphrase later, instead of failing closed. Nothing is created here:
    reading must never mint a key. Each candidate is computed lazily, one at a
    time: the caller's loop tries a candidate and stops as soon as one decrypts
    successfully, so the (deliberately slow, 390k-iteration) passphrase KDF is
    only ever paid for when the keyring candidate actually fails.
    """
    seen: list[bytes] = []

    def _emit(candidate: bytes | None) -> Iterator[bytes]:
        if candidate is not None and candidate not in seen:
            seen.append(candidate)
            yield candidate

    yield from _emit(get_or_create_master_key(create=False))  # the strongest one that exists
    yield from _emit(_passphrase_master_key())  # store written before a keyring became available
    for key in _file_based_keys():
        yield from _emit(key)


_MIN_STORE_BYTES = _NONCE_LEN + 16  # nonce + GCM tag: anything shorter is not a store


def _opens_with_file_based_key(path: Path) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if len(data) < _MIN_STORE_BYTES:
        return False
    for key in _file_based_keys():
        try:
            AESGCM(key).decrypt(data[:_NONCE_LEN], data[_NONCE_LEN:], None)
            return True
        except InvalidTag:
            continue
    return False


def _weak_key_write_is_safe() -> bool:
    """May the key file encrypt the credential store right now?

    Yes when there is no store yet (first run on a host with no keyring) or the
    store already uses it, or the machine-derived key it replaced. No when a
    store exists that neither can open: it is protected by a keyring or
    passphrase key that is unreachable at this moment, and re-encrypting under
    the weaker key would silently downgrade it (the old key stays valid, so
    nothing is lost, but the protection is).
    """
    config = Path(user_config_dir("Velune"))
    existing = [
        p
        for p in (config / "credentials.json", config / "credentials.json.bak")
        if p.exists() and p.stat().st_size >= _MIN_STORE_BYTES
    ]
    return not existing or any(_opens_with_file_based_key(p) for p in existing)


def encrypt_credentials(plaintext: str, *, protect_store: bool = False) -> bytes:
    """Encrypt credentials JSON string to bytes using AES-GCM.

    With ``protect_store=True`` (the credential store's own writes) this raises
    :class:`MasterKeyUnavailable` instead of falling back to the key file
    over a store that a stronger key protects.
    """
    key = get_or_create_master_key()
    assert key is not None  # only create=False can answer None
    if protect_store and key in _file_based_keys() and not _weak_key_write_is_safe():
        raise MasterKeyUnavailable(
            "The OS keyring did not answer, so your saved keys were left as they are "
            "rather than re-encrypted with a weaker key. Unlock or restore the keyring "
            "(or set the same VELUNE_MASTER_PASSPHRASE as before) and try again."
        )
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
    # The ciphertext is stored with the 12-byte nonce prepended
    return nonce + ciphertext


def decrypt_credentials(data: bytes) -> str:
    """Decrypt credentials bytes to JSON string."""
    if len(data) < 12:
        raise ValueError("Encrypted data is too short to contain a nonce.")

    nonce = data[:12]
    ciphertext = data[12:]

    # Try every candidate key rather than a single one so a store written under
    # the key file still opens after a passphrase is configured (and
    # vice versa), and a transient keyring hiccup does not brick decryption.
    last_exc: InvalidTag | None = None
    for key in _candidate_master_keys():
        try:
            return AESGCM(key).decrypt(nonce, ciphertext, None).decode("utf-8")
        except InvalidTag as exc:
            last_exc = exc
            continue

    # AES-GCM raises InvalidTag with an empty message, which surfaces downstream
    # as a blank "Failed to load credentials" log. Translate it into an
    # actionable error: the key genuinely changed (new machine, reset OS
    # keyring, changed passphrase) or the file is corrupt.
    raise DecryptionError(
        "Stored credentials could not be decrypted — the encryption key changed "
        "(new machine, reset OS keyring, or changed VELUNE_MASTER_PASSPHRASE) or "
        "the file is corrupt. Re-add your keys with `velune setup`."
    ) from last_exc


def _derive_key_from_passphrase(passphrase: str, salt: bytes) -> bytes:
    """Derive a 256-bit AES key from *passphrase* using PBKDF2-HMAC-SHA256."""
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_PBKDF2_ITERATIONS,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_with_passphrase(plaintext: str, passphrase: str) -> bytes:
    """Encrypt *plaintext* with a key derived from *passphrase* (AES-GCM).

    Unlike :func:`encrypt_credentials`, the key here is derived solely from the
    passphrase — not the OS keyring or machine identity — so the result can be
    decrypted on a different machine given the same passphrase. Used for
    portable exports (e.g. backup archives) that must never carry secrets in
    the clear but still need to survive a move to a new install.
    """
    salt = os.urandom(_SALT_LEN)
    nonce = os.urandom(_NONCE_LEN)
    key = _derive_key_from_passphrase(passphrase, salt)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return salt + nonce + ciphertext


def decrypt_with_passphrase(data: bytes, passphrase: str) -> str:
    """Decrypt data produced by :func:`encrypt_with_passphrase`.

    Raises :class:`DecryptionError` on a wrong passphrase or corrupt data.
    """
    if len(data) < _SALT_LEN + _NONCE_LEN:
        raise DecryptionError("Encrypted data is too short to contain a salt and nonce.")

    salt = data[:_SALT_LEN]
    nonce = data[_SALT_LEN : _SALT_LEN + _NONCE_LEN]
    ciphertext = data[_SALT_LEN + _NONCE_LEN :]
    key = _derive_key_from_passphrase(passphrase, salt)

    try:
        plaintext_bytes = AESGCM(key).decrypt(nonce, ciphertext, None)
    except InvalidTag as exc:
        raise DecryptionError("Wrong passphrase or corrupted archive.") from exc
    return plaintext_bytes.decode("utf-8")
