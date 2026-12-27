"""Opt-in, workspace-specific MCP presets. Only IDs live in the settings directory."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from velune.mcp.transports.base import ServerConfig, TransportType


@dataclass(frozen=True)
class Preset:
    description: str
    url: str
    auth: str = "public"
    reads: tuple[str, ...] = ()


PLAYWRIGHT = "@playwright/mcp@0.0.88"
CATALOG = {
    "microsoft-learn": Preset(
        "Microsoft documentation and code samples",
        "https://learn.microsoft.com/api/mcp",
        reads=("microsoft_docs_search", "microsoft_docs_fetch", "microsoft_code_sample_search"),
    ),
    "context7": Preset(
        "Versioned library documentation",
        "https://mcp.context7.com/mcp",
        reads=("resolve-library-id", "query-docs", "get-library-docs"),
    ),
    "github": Preset(
        "Issues, pull requests and Actions (read-only)",
        "https://api.githubcopilot.com/mcp/",
        "token",
    ),
    "playwright": Preset("Isolated, headless browser", "", "local"),
    "figma": Preset("Inspect design files", "https://mcp.figma.com/mcp", "oauth"),
    "gitlab": Preset(
        "Issues, repositories and merge requests", "https://gitlab.com/api/v4/mcp", "oauth"
    ),
    "supabase": Preset(
        "Database inspection (read-only)", "https://mcp.supabase.com/mcp?read_only=true", "oauth"
    ),
    "vercel": Preset("Projects and deployments", "https://mcp.vercel.com", "oauth"),
    "sentry": Preset("Issues and error analysis", "https://mcp.sentry.dev/mcp", "oauth"),
}


def documentation_links(name: str, operation: str, text: str) -> list[str]:
    """Give users direct evidence independent of model-generated citations."""
    import json
    import re

    if name == "context7" and operation == "query-docs":
        links = [line[8:].strip() for line in text.splitlines() if line.startswith("Source: ")]
    elif name == "microsoft-learn" and operation == "microsoft_docs_search":
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return []
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            return []
        links = [row.get("contentUrl") for row in data["results"] if isinstance(row, dict)]
    else:
        return []
    return [
        link
        for link in links
        if isinstance(link, str)
        and len(link) <= 512
        and re.fullmatch(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9./_~#%-]*", link)
    ]


class SetupError(Exception):
    """A safe message for the terminal."""


def directory(workspace: Path) -> Path:
    key = hashlib.sha256(os.path.normcase(str(workspace.resolve())).encode()).hexdigest()
    return Path.home() / ".velune" / "mcp" / key


def installed(workspace: Path) -> list[str]:
    return [name for name in CATALOG if (directory(workspace) / name).is_file()]


def config_for(name: str) -> ServerConfig:
    if name == "playwright":
        script = (
            Path.home()
            / ".velune"
            / "mcp"
            / PLAYWRIGHT.split("@")[-1]
            / "node_modules"
            / "@playwright"
            / "mcp"
            / "cli.js"
        )
        return ServerConfig(
            name,
            TransportType.STDIO,
            command=shutil.which("node") or "node",
            args=[
                str(script),
                "--isolated",
                "--headless",
                "--browser",
                "msedge" if os.name == "nt" else "chrome",
            ],
            scrub_env=True,
            temporary_cwd=True,
        )
    headers = {"X-MCP-Readonly": "true"} if name == "github" else {}
    return ServerConfig(name, TransportType.HTTP, url=CATALOG[name].url, headers=headers)


async def install_browser() -> None:
    from velune.core.child_env import plugin_child_env

    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm or not shutil.which("node"):
        raise SetupError("Install Node.js and npm, then add Playwright again.")
    script = Path(config_for("playwright").args[0])
    if script.is_file():
        return
    folder = script.parents[3]
    folder.mkdir(parents=True, exist_ok=True)
    try:
        await asyncio.to_thread(
            subprocess.run,
            [
                npm,
                "install",
                "--prefix",
                str(folder),
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
                "--save-exact",
                PLAYWRIGHT,
            ],
            cwd=folder,
            env=plugin_child_env({}),
            capture_output=True,
            check=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        raise SetupError(
            "Playwright installation failed. Check Node.js, npm and network access."
        ) from None
    if not script.is_file():
        raise SetupError("Playwright was not installed in Velune's package directory.")


def secret_id(workspace: Path, name: str) -> str:
    return f"{directory(workspace).name}-{name}"


def saved(workspace: Path, name: str) -> dict[str, Any]:
    from velune.resources.secrets import load_resource_secret

    return load_resource_secret("mcp", secret_id(workspace, name)) or {}


def persist(workspace: Path, name: str, values: dict[str, Any]) -> None:
    from velune.resources.secrets import save_resource_secret

    save_resource_secret("mcp", secret_id(workspace, name), values)


def forget(workspace: Path, name: str) -> None:
    from velune.providers.keystore import delete_key

    if CATALOG[name].auth in ("oauth", "token"):
        delete_key("resource:mcp:" + secret_id(workspace, name))
    (directory(workspace) / name).unlink(missing_ok=True)
