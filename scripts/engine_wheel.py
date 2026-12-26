"""Attach the release job's native executable to a platform-specific Hatch wheel."""

import os
import platform
import sys
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class EngineWheel(BuildHookInterface):
    def initialize(self, version, build_data):
        tag = os.environ.get("VELUNE_WHEEL_PLATFORM")
        if not tag:
            return  # Editable installs, source builds and portable fallback wheels.
        targets = {
            ("win32", "amd64"): "win_amd64",
            ("linux", "x86_64"): "manylinux_2_35_x86_64",
            ("darwin", "arm64"): "macosx_11_0_arm64",
        }
        if targets.get((sys.platform, platform.machine().lower())) != tag:
            raise ValueError(f"Unexpected native wheel target {tag}")
        name = "velune-engine.exe" if sys.platform == "win32" else "velune-engine"
        binary = Path(self.root) / "engine" / "target" / "release" / name
        if binary.is_symlink() or not binary.is_file() or not os.access(binary, os.X_OK):
            raise ValueError(f"Missing executable {binary}")
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{tag}"
        build_data["force_include"][str(binary)] = f"velune/bin/{name}"
