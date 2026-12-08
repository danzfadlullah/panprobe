#!/usr/bin/env python3
"""Verify PanProbe's DXVM APK contents against the native build inputs."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

try:
    from .android_elf_deps import validate_elf_files
except ImportError:
    from android_elf_deps import validate_elf_files


LIB_DIR = "lib/arm64-v8a"
WRAPPER_NAME = "libvulkan_wrapper.so"
PANVK_NAME = "libvulkan_panfrost.so"
PRELOAD_MANIFEST = "assets/dxvm-preload-libs.txt"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _readelf(path, *args):
    return subprocess.run(
        ["readelf", *args, str(path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _check_arm64(path, data=None):
    candidate = Path(path)
    temporary = None
    if data is not None:
        temporary = tempfile.NamedTemporaryFile()
        temporary.write(data)
        temporary.flush()
        candidate = Path(temporary.name)
    try:
        header = _readelf(candidate, "-h")
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError(f"invalid ELF shared library: {path}: {error}") from error
    finally:
        if temporary is not None:
            temporary.close()
    if "AArch64" not in header:
        raise ValueError(f"ELF is not AArch64: {path}")


def _expected_preload_names(helper_names):
    result = []
    for preferred in ("libXau_so6.so", "libxcb.so"):
        if preferred in helper_names:
            result.append(preferred)
    result.extend(sorted(helper_names - set(result)))
    return result


def verify_apk(
    apk_path,
    wrapper_path,
    deps_dir,
    panvk_sha256,
    zipalign,
    ndk_sysroot_libdir,
):
    apk_path = Path(apk_path)
    wrapper_path = Path(wrapper_path)
    deps_dir = Path(deps_dir)
    zipalign = Path(zipalign)
    if not apk_path.is_file():
        raise ValueError(f"APK not found: {apk_path}")
    if not wrapper_path.is_file() or wrapper_path.name != WRAPPER_NAME:
        raise ValueError(f"DXVM wrapper missing or incorrectly named: {wrapper_path}")
    if not deps_dir.is_dir():
        raise ValueError(f"DXVM helper directory missing: {deps_dir}")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", panvk_sha256):
        raise ValueError("expected PanVK SHA-256 must be 64 hexadecimal characters")

    helper_paths = sorted(
        path for path in deps_dir.iterdir()
        if path.is_file() and path.suffix == ".so"
    )
    helper_names = {path.name for path in helper_paths}
    if not helper_paths:
        raise ValueError("DXVM helper directory contains no shared libraries")
    if WRAPPER_NAME in helper_names:
        raise ValueError("DXVM helper directory must not contain the wrapper")

    expected_inputs = {
        WRAPPER_NAME: wrapper_path,
        **{path.name: path for path in helper_paths},
    }
    input_bytes = {name: path.read_bytes() for name, path in expected_inputs.items()}
    _check_arm64(wrapper_path)
    for path in helper_paths:
        _check_arm64(path)

    try:
        with zipfile.ZipFile(apk_path) as archive:
            names = set(archive.namelist())
            apk_native = {
                name[len(LIB_DIR) + 1:]: name
                for name in names
                if name.startswith(LIB_DIR + "/") and name.endswith(".so")
            }
            other_abi = [
                name for name in names
                if name.startswith("lib/") and name.endswith(".so")
                and not name.startswith(LIB_DIR + "/")
            ]
            required_names = {PANVK_NAME, *expected_inputs}
            missing = required_names - apk_native.keys()
            if missing:
                raise ValueError(f"APK missing arm64 native entries: {', '.join(sorted(missing))}")
            if other_abi:
                raise ValueError("APK contains native libraries outside arm64-v8a")
            if PRELOAD_MANIFEST not in names:
                raise ValueError(f"APK missing {PRELOAD_MANIFEST}")

            apk_data = {
                name: archive.read(apk_native[name])
                for name in required_names
            }
            _check_arm64(f"APK {PANVK_NAME}", apk_data[PANVK_NAME])
            panvk_digest = sha256(apk_data[PANVK_NAME])
            if panvk_digest.lower() != panvk_sha256.lower():
                raise ValueError(
                    f"PanVK APK SHA-256 mismatch: expected {panvk_sha256}, got {panvk_digest}"
                )
            for name, data in input_bytes.items():
                if sha256(apk_data[name]) != sha256(data):
                    raise ValueError(f"APK payload hash mismatch for {name}")

            manifest = archive.read(PRELOAD_MANIFEST).decode("utf-8").splitlines()
            expected_manifest = _expected_preload_names(helper_names)
            if manifest != expected_manifest:
                raise ValueError(
                    "DXVM preload manifest does not match staged helper set/order"
                )
    except zipfile.BadZipFile as error:
        raise ValueError(f"invalid APK ZIP: {error}") from error

    validate_elf_files(
        [wrapper_path, *helper_paths],
        Path(ndk_sysroot_libdir),
    )

    try:
        aligned = subprocess.run(
            [str(zipalign), "-c", "-P", "16", "-v", "4", str(apk_path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or str(error)
        raise ValueError(f"APK zipalign verification failed: {detail}") from error

    return {
        "apk_sha256": sha256(apk_path.read_bytes()),
        "panvk_sha256": panvk_digest,
        "wrapper_sha256": sha256(input_bytes[WRAPPER_NAME]),
        "helper_sha256": {
            name: sha256(input_bytes[name]) for name in sorted(helper_names)
        },
        "zipalign_ok": True,
        "zipalign_output": aligned.stdout.strip(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", required=True, type=Path)
    parser.add_argument("--wrapper", required=True, type=Path)
    parser.add_argument("--deps", required=True, type=Path)
    parser.add_argument("--panvk-sha256", required=True)
    parser.add_argument("--zipalign", required=True, type=Path)
    parser.add_argument("--ndk-sysroot", required=True, type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()

    result = verify_apk(
        args.apk,
        args.wrapper,
        args.deps,
        args.panvk_sha256,
        args.zipalign,
        args.ndk_sysroot,
    )
    lock = json.loads((Path(__file__).parent / "dxvm-sources.lock.json").read_text())
    result["source_revisions"] = {
        name: source["revision"] for name, source in lock["sources"].items()
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    if args.summary:
        lines = [
            "## PanProbe DXVM APK verification",
            "",
            f"- APK SHA-256: `{result['apk_sha256']}`",
            f"- PanVK SHA-256: `{result['panvk_sha256']}`",
            f"- DXVM wrapper SHA-256: `{result['wrapper_sha256']}`",
            "- APK alignment: verified with Android `zipalign`.",
            "- DXVM/helper inputs built from pinned source revisions:",
        ]
        lines.extend(
            f"  - `{name}`: `{revision}`"
            for name, revision in result["source_revisions"].items()
        )
        lines.extend(["", "### Helper SHA-256"])
        lines.extend(
            f"- `{name}`: `{digest}`"
            for name, digest in result["helper_sha256"].items()
        )
        with args.summary.open("a", encoding="utf-8") as summary:
            summary.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
