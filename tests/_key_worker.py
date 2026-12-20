"""One Velune process on a host without a keyring, for ``test_credential_key_file.py``.

usage: _key_worker.py <config_dir> <keyring backend> <node id | -> <save|get|repair> [provider key]

The node id stands in for ``uuid.getnode()``: on a host whose network address Python cannot read
it is a new random number in every process, which is what the caller simulates by changing it.
VELUNE_TEST_DIE_AT=<step> ends the process abruptly at that point of a save.
"""

from __future__ import annotations

import os
import sys
import uuid


def main() -> int:
    config_dir, backend, node, action, *rest = sys.argv[1:]
    os.environ["PYTHON_KEYRING_BACKEND"] = f"keyring.backends.{backend}.Keyring"
    if node != "-":
        uuid.getnode = lambda: int(node)

    import platformdirs

    platformdirs.user_config_dir = lambda *_a, **_k: config_dir

    from velune.core import privatefile
    from velune.providers import crypto, keystore

    def die(*_a, **_k):
        os._exit(9)

    step = os.environ.get("VELUNE_TEST_DIE_AT")
    if step == "before-key-file":
        privatefile.write_private_bytes = die
    elif step == "after-key-file":
        crypto._warned_no_protection = True
        real = crypto._key_file_key
        crypto._key_file_key = lambda: (real(), die())
    elif step == "before-store-swap":
        from pathlib import Path

        Path.replace = die

    if action == "save":
        try:
            keystore.save_key(rest[0], rest[1], verified=True)
        except keystore.CredentialStoreError as exc:
            print(f"refused: {exc}")
            return 4
    elif action == "get":
        print(f"value={keystore.get_key(rest[0])}")
        print(f"error={keystore._manager.load_error}")
    elif action == "repair":
        print(keystore.repair_keystore())
    return 0


if __name__ == "__main__":
    sys.exit(main())
