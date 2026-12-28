"""Optional checks against a real, disposable local Docker daemon (VAIR A4).

Skipped unless ``VELUNE_DOCKER_LIVE=1`` and a daemon is reachable; the main suite
never needs Docker. Everything it creates is labelled by Velune and removed again.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

pytestmark = pytest.mark.live

if os.environ.get("VELUNE_DOCKER_LIVE") != "1":
    pytest.skip(
        "set VELUNE_DOCKER_LIVE=1 to run against a real Docker daemon", allow_module_level=True
    )

from velune.resources.docker.connector import DockerConnector


async def test_real_daemon_lifecycle(tmp_path):
    conn = DockerConnector(workspace=tmp_path, workspace_trusted=True, session_id="live")
    connected = await conn.connect()
    if not connected.ok:
        pytest.skip(f"no reachable Docker daemon: {connected.error}")
    name = f"velune-live-{uuid4().hex}"
    made = None
    try:
        pull = await conn.execute("image_pull", {"image": "hello-world:latest"})
        assert pull.ok, pull.error
        made = await conn.execute("container_create", {"image": "hello-world:latest", "name": name})
        assert made.ok and made.data["ownership"] == "velune", made.error
        assert (await conn.execute("start", {"container": name})).ok
        rows = (await conn.execute("ps", {"all": True})).data
        assert any(r["name"] == name and r["ownership"] == "velune" for r in rows)
        logs = await conn.execute("logs", {"container": name})
        assert logs.ok and "Hello from Docker!" in logs.data["text"], logs.error
    finally:
        try:
            if made and made.ok:
                removed = await conn.execute("container_remove", {"container": name, "force": True})
                assert removed.ok, removed.error
                after = await conn.execute("ps", {"all": True})
                assert after.ok and all(row["name"] != name for row in after.data)
        finally:
            await conn.disconnect()
