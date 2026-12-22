"""Find Git and Docker when they are installed but not on ``PATH``.

A tool installed while the terminal was open, or one whose installer was told not to touch
``PATH``, is on the machine but invisible to :func:`shutil.which`. The folder is appended to
this process's ``PATH``, so every existing call finds it and nothing already on ``PATH`` is
ever overridden. Only the fixed install folders below are looked at.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path


def install_folders(platform: str, environ: Mapping[str, str]) -> dict[str, list[Path]]:
    """Where the installers of each tool put it, most common first."""
    if platform == "win32":
        programs = Path(environ.get("ProgramFiles") or r"C:\Program Files")
        folders = {
            "git": [programs / "Git" / "cmd"],
            "docker": [programs / "Docker" / "Docker" / "resources" / "bin"],
        }
        if local := environ.get("LOCALAPPDATA"):
            per_user = Path(local) / "Programs"
            folders["git"].append(per_user / "Git" / "cmd")
            folders["docker"].append(per_user / "DockerDesktop" / "resources" / "bin")
        return folders
    common = [Path("/usr/local/bin"), Path("/usr/bin")]
    if platform == "darwin":
        common.insert(0, Path("/opt/homebrew/bin"))
        docker_app = Path("/Applications/Docker.app/Contents/Resources/bin")
        return {"git": common, "docker": [*common, docker_app]}
    return {"git": common, "docker": common}


def find_installed_tools(folders: Mapping[str, list[Path]] | None = None) -> list[str]:
    """Append the folder of each tool missing from ``PATH``; return the tools found."""
    found: list[str] = []
    for tool, places in (folders or install_folders(sys.platform, os.environ)).items():
        if shutil.which(tool) is not None:
            continue
        for place in places:
            if place.is_absolute() and shutil.which(tool, path=str(place)):
                current = os.environ.get("PATH", "")
                os.environ["PATH"] = os.pathsep.join(p for p in (current, str(place)) if p)
                found.append(tool)
                break
    return found
