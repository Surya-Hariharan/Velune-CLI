"""Opt-in responsive UI check through the managed Playwright server."""

import asyncio
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from velune.mcp import catalog
from velune.mcp.registry import MCPServerRegistry


class _Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"""<!doctype html><title>Velune preview</title>
        <style>nav{display:none}@media(min-width:768px){nav{display:block}button{display:none}}</style>
        <nav>Desktop links</nav><button onclick="this.textContent='Opened'">Menu</button>
        <script>console.log("Preview loaded"); fetch("/probe")</script>""")


def test_responsive_guidance_matches_available_tools(tmp_path):
    registry = MCPServerRegistry(tmp_path)
    tools = {"playwright_browser_snapshot", "playwright_browser_resize"}
    guide = registry.task_guidance("Test responsive navigation", tools)
    assert "playwright_browser_resize" in guide and "playwright_browser_snapshot" in guide
    assert "console_messages" not in guide and "network_requests" not in guide
    assert "playwright_browser" not in registry.task_guidance("Run database tests", tools)
    assert "playwright_browser" not in registry.task_guidance("Test responsive navigation", set())


@pytest.mark.live
@pytest.mark.skipif(os.getenv("VELUNE_BROWSER_LIVE") != "1", reason="requires npm and browser")
async def test_responsive_browser(tmp_path, monkeypatch):
    # Install in a disposable home and keep the user's MCP settings untouched.
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    await catalog.install_browser()
    workspace = tmp_path / "site"
    workspace.mkdir()
    directory = catalog.directory(workspace)
    directory.mkdir(parents=True)
    (directory / "playwright").touch()
    registry = MCPServerRegistry(workspace)
    registry.load_config()
    with ThreadingHTTPServer(("127.0.0.1", 0), _Page) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert await registry.connect("playwright")

            async def browser(name, **args):
                return await registry.call_tool("playwright_browser_" + name, args)

            await browser("resize", width=1280, height=800)
            await browser("navigate", url=f"http://127.0.0.1:{server.server_port}/")
            wide = await browser("snapshot")
            assert "Desktop links" in wide and "Menu" not in wide, wide
            await browser("resize", width=390, height=844)
            narrow = await browser("snapshot")
            assert "Menu" in narrow and "Desktop links" not in narrow, narrow
            await browser("press_key", key="Tab")
            await browser("press_key", key="Enter")
            assert "Opened" in await browser("snapshot")
            logs = await browser("console_messages", level="info")
            assert "Preview loaded" in logs, logs
            requests = await browser("network_requests", includeStatic=False)
            assert "/probe" in requests and "200" in requests, requests
        finally:
            await registry.disconnect_all()
            await asyncio.to_thread(server.shutdown)
            thread.join()
