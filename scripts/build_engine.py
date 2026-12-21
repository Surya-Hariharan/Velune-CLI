"""Build the Rust engine in `engine/` and stage a runnable installation. Windows x64 only.

    python scripts/build_engine.py [--jobs N] [--output DIR] [--work-dir DIR]

The output folder defaults to the folder Velune starts the engine from. Keep it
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
import sys
import tempfile
import time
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


def check_budget(available: int, used: int, limit: int, reserve: int, *, startup: bool) -> None:
    required = reserve + (limit if startup else 0)
    if available < required or used > limit:
        raise SystemExit(
            f"Build memory guard stopped compilation. Available {available} MiB "
            f"(need {required} MiB), build RSS {used} MiB (limit {limit} MiB)."
        )


def cargo(args: list[str], target: Path, jobs: int, budget: tuple[int, int] | None = None) -> None:
    env = os.environ | {
        "CARGO_TARGET_DIR": str(target),
        "CL": "/D_DISABLE_CONSTEXPR_MUTEX_CONSTRUCTOR",
    }
    exe = Path.home() / ".cargo" / "bin" / "cargo.exe"
    command = [str(exe), *args, "-j", str(jobs)]
    if budget is None:
        subprocess.run(command, cwd=ENGINE, env=env, check=True)
        return

    import psutil

    mib = 1024**2
    check_budget(psutil.virtual_memory().available // mib, 0, *budget, startup=True)
    process = psutil.Popen(
        command,
        cwd=ENGINE,
        env=env,
        creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    family = [process]
    try:
        while process.poll() is None:
            try:
                family = [process, *process.children(recursive=True)]
            except psutil.NoSuchProcess:
                process.wait()
                break
            used = 0
            for member in family:
                try:
                    used += member.memory_info().rss
                except psutil.NoSuchProcess:
                    continue
            check_budget(
                psutil.virtual_memory().available // mib,
                (used + mib - 1) // mib,
                *budget,
                startup=False,
            )
            time.sleep(0.1)
    except BaseException:
        for member in family:
            try:
                member.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(family, timeout=4)
        raise
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)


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


def smoke(home: Path) -> None:
    """Exercise the actual launcher, token and API without requesting inference."""
    import asyncio

    import httpx

    from velune.providers import engine_manager

    previous = os.environ.get(engine_manager.ENGINE_DIR_ENV)
    os.environ[engine_manager.ENGINE_DIR_ENV] = str(home)
    try:
        connection = asyncio.run(engine_manager.ensure_running())
        with httpx.Client(base_url=connection.origin, trust_env=False, timeout=15) as client:
            if client.get("/api/v1/hardware").status_code != 401:
                raise RuntimeError("The engine did not reject anonymous hardware access")
            for route in ("/health", "/api/v1/hardware"):
                response = client.get(route, headers=connection.headers)
                response.raise_for_status()
                if not isinstance(response.json(), dict):
                    raise RuntimeError(f"Invalid engine response from {route}")
    finally:
        engine_manager.stop()
        if previous is None:
            os.environ.pop(engine_manager.ENGINE_DIR_ENV, None)
        else:
            os.environ[engine_manager.ENGINE_DIR_ENV] = previous


def publish(staged: Path, install: Path) -> None:
    """Keep the last installation recoverable if Windows locks a file during the swap."""
    backup = install.with_name("installation.previous")
    if not install.exists():
        staged.rename(install)
        return
    if install.is_symlink() or not (install / "installation.json").is_file():
        raise RuntimeError(f"Refusing to replace an unrecognized folder at {install}")
    if backup.exists():
        raise RuntimeError(f"Move the previous installation aside before rebuilding: {backup}")
    install.rename(backup)
    try:
        staged.rename(install)
    except BaseException:
        backup.rename(install)
        raise
    shutil.rmtree(backup)


def main() -> None:
    from velune.providers.engine_manager import engine_home

    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument(
        "--build-limit-mib", type=int, help="Stop Cargo above this process-tree RSS"
    )
    parser.add_argument("--build-reserve-mib", type=int, help="Keep this much system RAM available")
    parser.add_argument("--output", type=Path, default=engine_home())
    parser.add_argument("--work-dir", type=Path, help="Reuse build and download caches here")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("jobs must be positive")
    budget = None
    if args.build_limit_mib is not None or args.build_reserve_mib is not None:
        if (args.build_limit_mib or 0) < 1 or (args.build_reserve_mib or 0) < 1:
            parser.error("provide both build memory limits as positive MiB values")
        budget = (args.build_limit_mib, args.build_reserve_mib)
    out = Path(args.output).resolve()
    work = (args.work_dir or out).resolve()
    if any(path.is_relative_to(ENGINE.parent) for path in (out, work)):
        parser.error("the output and work folders must be outside the repository")
    if work.is_relative_to(out / "installation"):
        parser.error("keep the build cache outside the installation")
    target = work / "target"

    bundle = work / "catalog" / "model-planner-inputs.bundle"
    release = ["--release", "--locked"]
    cargo(
        ["build", *release, "-p", "velune-service-server", "--bin", "velune-engine"],
        target,
        args.jobs,
        budget,
    )
    cargo(["build", *release, "-p", "velune-service-catalog-tool"], target, args.jobs, budget)
    tool = target / "release" / "velune-service-catalog-tool.exe"
    bundle.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [str(tool), "build-bundle", "--output", str(bundle)]
        + ["--model-store", str(out / "models"), "--cache-root", str(out / "cache")],
        cwd=ENGINE,
        check=True,
    )

    binary = target / "release" / "velune-engine.exe"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix="stage-") as scratch:
        home = Path(scratch)
        install = home / "installation"
        for name in ("bin", "runtime", "catalog"):
            (install / name).mkdir(parents=True)
        staged = Path(shutil.copy2(binary, install / "bin"))
        shutil.copy2(bundle, install / "catalog")
        stage_nvrtc(work / "downloads", install / "runtime")
        stage_crt([staged, *(install / "runtime").glob("*.dll")], install / "bin")
        identity = json.loads(
            subprocess.run(
                [str(staged), "version", "--json"], capture_output=True, text=True, check=True
            ).stdout
        )
        if identity["profile"] != "release" or identity["target"] != "x86_64-pc-windows-msvc":
            raise RuntimeError(f"Unexpected engine build: {identity}")
        (install / "installation.json").write_text(
            json.dumps({"schemaVersion": 1, "nativeBuild": identity["native_build"]}) + "\n"
        )
        try:
            smoke(home)
        except BaseException:
            if (home / "engine.log").exists():
                shutil.copy2(home / "engine.log", out / "build-smoke.log")
                print("Startup log:", out / "build-smoke.log", file=sys.stderr)
            raise
        publish(install, out / "installation")
    print("Ready:", out / "installation")


if __name__ == "__main__":
    sys.path.insert(0, str(ENGINE.parent))
    main()
