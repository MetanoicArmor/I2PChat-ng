#!/usr/bin/env python3
"""Build pinned libopus into vendor/codecs/<platform> for desktop bundles.

PyInstaller copies that directory into the app. The runtime loader
(i2pchat.core.call_media.preload_bundled_opus) opens the file by absolute
path, so end users do not install libopus themselves.

Android voice notes use the platform MediaRecorder Opus encoder and do not
need this library.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

OPUS_VERSION = "1.5.2"
OPUS_URLS = (
    f"https://downloads.xiph.org/releases/opus/opus-{OPUS_VERSION}.tar.gz",
    f"https://github.com/xiph/opus/releases/download/v{OPUS_VERSION}/opus-{OPUS_VERSION}.tar.gz",
)
OPUS_SHA256 = "65c1d2f78b9f2fb20082c38cbe47c951ad5839345876e46941612ee87f9a7ce1"
MIN_BYTES = 50_000


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def plat_subdir() -> str:
    if sys.platform == "darwin":
        return "darwin-x64" if platform.machine() == "x86_64" else "darwin-arm64"
    if sys.platform == "win32":
        return "win-x64"
    mach = platform.machine()
    if mach in ("aarch64", "arm64"):
        return "linux-aarch64"
    return "linux-x86_64"


def expected_names() -> tuple[str, ...]:
    if sys.platform == "darwin":
        return ("libopus.0.dylib", "libopus.dylib")
    if sys.platform == "win32":
        return ("opus.dll", "libopus-0.dll")
    return ("libopus.so.0", "libopus.so")


def primary_name() -> str:
    return expected_names()[0]


def is_shared_binary(path: Path) -> bool:
    try:
        magic = path.read_bytes()[:4]
    except OSError:
        return False
    if magic.startswith(b"\x7fELF") or magic.startswith(b"MZ"):
        return True
    return magic in (
        b"\xcf\xfa\xed\xfe",
        b"\xfe\xed\xfa\xcf",
        b"\xca\xfe\xba\xbe",
        b"\xbe\xba\xfe\xca",
    )


def _run(cmd: list[str], cwd: Path) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=cwd)


def relocatable(path: Path) -> bool:
    """Reject a library that still points at a build-machine prefix."""
    if not is_shared_binary(path) or path.stat().st_size < MIN_BYTES:
        return False
    if sys.platform == "darwin":
        out = subprocess.check_output(["otool", "-L", str(path)], text=True)
        for line in out.splitlines()[1:]:
            dep = line.strip().split(" ", 1)[0]
            if dep.startswith("/usr/lib/") or dep.startswith("@") or dep.startswith("/System/"):
                continue
            # The library's own id may be its absolute staged path.
            if Path(dep).name.startswith("libopus"):
                if dep.startswith("/opt/") or dep.startswith("/usr/local/"):
                    return False
                continue
            return False
        return True
    if sys.platform.startswith("linux"):
        out = subprocess.check_output(["ldd", str(path)], text=True)
        if "not found" in out:
            return False
        for line in out.splitlines():
            if "=>" not in line:
                continue
            target = line.split("=>", 1)[1].strip().split(" ", 1)[0]
            if target.startswith("/lib") or target.startswith("/usr/lib"):
                continue
            name = line.strip().split(" ", 1)[0]
            if name.startswith("libopus"):
                continue
            return False
        return True
    return True


def library_loads(path: Path) -> bool:
    import ctypes

    try:
        lib = ctypes.CDLL(str(path))
        lib.opus_get_version_string.restype = ctypes.c_char_p
        ver = lib.opus_get_version_string()
    except OSError:
        return False
    return bool(ver) and ver.startswith(b"libopus")


def already_staged(dest: Path) -> bool:
    path = dest / primary_name()
    if not path.is_file():
        return False
    return relocatable(path) and library_loads(path)


def download(dest_tar: Path) -> None:
    last_error = ""
    for url in OPUS_URLS:
        try:
            print(f"downloading {url}", flush=True)
            urllib.request.urlretrieve(url, dest_tar)
        except Exception as exc:  # noqa: BLE001 — try the mirror
            last_error = str(exc)
            continue
        digest = hashlib.sha256(dest_tar.read_bytes()).hexdigest()
        if digest != OPUS_SHA256:
            last_error = f"sha256 mismatch for {url}: {digest}"
            dest_tar.unlink(missing_ok=True)
            continue
        return
    raise SystemExit(f"could not download opus {OPUS_VERSION}: {last_error}")


def find_built_library(tree: Path) -> Path:
    want = ("libopus", "opus.dll", "libopus-0.dll")
    found: list[Path] = []
    for dirpath, _, files in os.walk(tree):
        for name in files:
            lower = name.lower()
            if not any(lower.startswith(w) or lower == w for w in want):
                continue
            path = Path(dirpath) / name
            if path.is_symlink():
                path = path.resolve()
            if is_shared_binary(path):
                found.append(path)
    if not found:
        raise SystemExit(f"libopus shared library not found under {tree}")
    # Prefer the versioned real file (.libs/libopus.0.dylib, libopus.so.0.*).
    found.sort(key=lambda p: (".libs" not in p.parts, -p.stat().st_size))
    return found[0]


def build_unix(src: Path) -> Path:
    if shutil.which("make") is None:
        raise SystemExit("make is required to build bundled libopus (apt install build-essential)")
    prefix = src.parent / "opus-prefix"
    _run(
        [
            "./configure",
            "--disable-static",
            "--enable-shared",
            "--disable-doc",
            "--disable-extra-programs",
            f"--prefix={prefix}",
        ],
        src,
    )
    jobs = str(os.cpu_count() or 2)
    _run(["make", "-j", jobs], src)
    return find_built_library(src)


def build_windows(src: Path) -> Path:
    cmake = shutil.which("cmake")
    if cmake is None:
        raise SystemExit("cmake is required to build bundled libopus on Windows")
    build = src.parent / "opus-build"
    _run(
        [
            cmake,
            "-S",
            str(src),
            "-B",
            str(build),
            "-DCMAKE_BUILD_TYPE=Release",
            "-DOPUS_BUILD_SHARED_LIBRARY=ON",
            "-DOPUS_BUILD_TESTING=OFF",
            "-DOPUS_BUILD_PROGRAMS=OFF",
        ],
        src.parent,
    )
    _run([cmake, "--build", str(build), "--config", "Release"], src.parent)
    return find_built_library(build)


def _replace(src: Path, dest: Path) -> None:
    if dest.exists() or dest.is_symlink():
        dest.chmod(dest.stat().st_mode | stat.S_IWUSR)
        dest.unlink()
    shutil.copy2(src, dest)


def publish(built: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    primary = dest / primary_name()
    _replace(built, primary)
    primary.chmod(primary.stat().st_mode | stat.S_IRUSR | stat.S_IWUSR)
    if sys.platform == "darwin":
        subprocess.check_call(["install_name_tool", "-id", f"@rpath/{primary_name()}", str(primary)])
        _replace(primary, dest / "libopus.dylib")
    elif sys.platform.startswith("linux"):
        _replace(primary, dest / "libopus.so")
    if not already_staged(dest):
        raise SystemExit(f"staged {primary} does not load as libopus")
    print(f"staged {primary}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="rebuild even if a library is already staged")
    args = parser.parse_args()
    dest = repo_root() / "vendor" / "codecs" / plat_subdir()
    if not args.force and already_staged(dest):
        print(f"bundled opus already staged: {dest / primary_name()}", flush=True)
        return
    with tempfile.TemporaryDirectory(prefix="i2pchat-opus-") as tmp:
        root = Path(tmp)
        tarball = root / f"opus-{OPUS_VERSION}.tar.gz"
        download(tarball)
        with tarfile.open(tarball) as tar:
            tar.extractall(root, filter="data")
        src = root / f"opus-{OPUS_VERSION}"
        if not src.is_dir():
            raise SystemExit(f"opus source dir missing: {src}")
        built = build_windows(src) if sys.platform == "win32" else build_unix(src)
        publish(built, dest)


if __name__ == "__main__":
    main()
