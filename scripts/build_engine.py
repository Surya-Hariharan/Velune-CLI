"""Build the Rust engine in `engine/` and stage a runnable installation. Windows x64 only.

    python scripts/build_engine.py [--jobs N] [--output DIR]

The output folder defaults to VELUNE_ENGINE_DIR, the folder Velune starts the engine from. Keep it
outside the repository: a build writes many gigabytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent / "engine"
VSWHERE = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")

# The CUDA runtime compiler, pinned by checksum.
NVRTC_ROOT = "cuda_nvrtc-windows-x86_64-12.9.86-archive"
NVRTC_URL = (
    "https://developer.download.nvidia.com/compute/cuda/redist/cuda_nvrtc/windows-x86_64/"
    f"{NVRTC_ROOT}.zip"
)
NVRTC_SHA256 = "1aa0644fa53c8ca34cdc73db17bcc73530557bdd3f582c7bfdbd7916c8b48f65"
NVRTC_FILES = {
    "bin/nvrtc64_120_0.dll": "nvrtc64_120_0.dll",
    "bin/nvrtc-builtins64_129.dll": "nvrtc-builtins64_129.dll",
    "LICENSE": "NVRTC-LICENSE.txt",
}


def cargo(args: list[str], target: Path, jobs: int) -> None:
    env = os.environ | {
        "CARGO_TARGET_DIR": str(target),
        "CL": "/D_DISABLE_CONSTEXPR_MUTEX_CONSTRUCTOR",
    }
    exe = Path.home() / ".cargo" / "bin" / "cargo.exe"
    subprocess.run([str(exe), *args, "-j", str(jobs)], cwd=ENGINE, env=env, check=True)


def stage_nvrtc(downloads: Path, destination: Path) -> None:
    archive = downloads / f"{NVRTC_ROOT}.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        partial = archive.with_suffix(".part")
        urllib.request.urlretrieve(NVRTC_URL, partial)
        partial.replace(archive)
    with archive.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != NVRTC_SHA256:
        raise SystemExit(f"NVRTC checksum mismatch: {digest}")
    with zipfile.ZipFile(archive) as bundle:
        for member, name in NVRTC_FILES.items():
            (destination / name).write_bytes(bundle.read(f"{NVRTC_ROOT}/{member}"))


def visual_studio() -> Path:
    query = ["-latest", "-products", "*", "-property", "installationPath"]
    found = subprocess.run(
        [str(VSWHERE), *query], capture_output=True, text=True, check=True
    ).stdout
    if not found.strip():
        raise SystemExit("Visual Studio C++ build tools were not found.")
    return Path(found.strip())


def stage_crt(binaries: list[Path], destination: Path) -> None:
    """Copy the Visual C++ runtime DLLs the binaries need, directly or through each other."""
    studio = visual_studio()
    dumpbin = max(studio.glob("VC/Tools/MSVC/*/bin/Hostx64/x64/dumpbin.exe"))
    crt = {
        dll.name.lower(): dll
        for dll in studio.glob("VC/Redist/MSVC/[0-9]*/x64/Microsoft.VC*.CRT/*.dll")
    }
    pending, done = list(binaries), set()
    while pending:
        report = subprocess.run(
            [str(dumpbin), "/dependents", str(pending.pop())],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for name in re.findall(r"^\s+([\w.-]+\.dll)\s*$", report, re.M | re.I):
            dll = crt.get(name.lower())
            if dll and dll.name not in done:
                done.add(dll.name)
                shutil.copy2(dll, destination)
                pending.append(dll)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--output", type=Path, default=os.environ.get("VELUNE_ENGINE_DIR"))
    args = parser.parse_args()
    if args.output is None:
        parser.error("set VELUNE_ENGINE_DIR or pass --output")
    out = Path(args.output).resolve()
    if out.is_relative_to(ENGINE.parent):
        parser.error("the output folder must be outside the repository")
    target = out / "target"

    bundle = out / "catalog" / "model-planner-inputs.bundle"
    release = ["--release", "--locked"]
    cargo(
        ["build", *release, "-p", "velune-service-server", "--bin", "velune-engine"],
        target,
        args.jobs,
    )
    cargo(["build", *release, "-p", "velune-service-catalog-tool"], target, args.jobs)
    tool = target / "release" / "velune-service-catalog-tool.exe"
    bundle.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [str(tool), "build-bundle", "--output", str(bundle)]
        + ["--model-store", str(out / "models"), "--cache-root", str(out / "cache")],
        cwd=ENGINE,
        check=True,
    )

    binary = target / "release" / "velune-engine.exe"
    identity = json.loads(
        subprocess.run(
            [str(binary), "version", "--json"], capture_output=True, text=True, check=True
        ).stdout
    )
    install = out / "installation"
    for name in ("bin", "runtime", "catalog"):
        (install / name).mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary, install / "bin" / "velune-engine.exe")
    shutil.copy2(bundle, install / "catalog")
    stage_nvrtc(out / "downloads", install / "runtime")
    stage_crt([binary, *(install / "runtime").glob("*.dll")], install / "bin")
    (install / "installation.json").write_text(
        json.dumps({"schemaVersion": 1, "nativeBuild": identity["native_build"]}) + "\n"
    )
    print("Ready:", install)


if __name__ == "__main__":
    main()
