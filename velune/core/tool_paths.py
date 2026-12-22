"""Find Git and Docker when they are installed but not on ``PATH``.

A tool installed while the terminal was open, or one whose installer was told not to touch
``PATH``, is on the machine but no lookup finds it. The folder is appended to
this process's ``PATH``, so every existing call finds it and nothing already on ``PATH`` is
ever overridden. Only the fixed install folders below are looked at.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path


def program_on_path(name: str) -> str | None:
    """The full path of program *name* in an absolute ``PATH`` folder, or None.

    Unlike :func:`shutil.which`, never the current directory: before Python 3.12 that one looks
    there first on Windows, whatever ``NoDefaultCurrentDirectoryInExePath`` says, so a cloned
    repository could supply its own ``docker.bat``.
    """
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(entry.strip('"'))
        if _has_program(folder, name):
            return str(folder / _file_name(name))
    return None


def _file_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def _has_program(folder: Path, name: str) -> bool:
    path = folder / _file_name(name)
    return path.is_absolute() and path.is_file() and os.access(path, os.X_OK)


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
        if program_on_path(tool) is not None:
            continue
        for place in places:
            if _has_program(place, tool):
                current = os.environ.get("PATH", "")
                os.environ["PATH"] = os.pathsep.join(p for p in (current, str(place)) if p)
                found.append(tool)
                break
    return found
