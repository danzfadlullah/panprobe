#!/usr/bin/env python3
"""Shared fail-closed Android ELF DT_NEEDED closure checks."""

from pathlib import Path
import re
import subprocess


def validate_dependency_closure(
    needed_by_file: dict[str, set[str]],
    packaged_names: set[str],
    ndk_names: set[str],
) -> None:
    available = set(packaged_names) | set(ndk_names)
    unresolved = [
        (dependency, requesting_file)
        for requesting_file, dependencies in needed_by_file.items()
        for dependency in dependencies
        if dependency not in available
    ]
    if unresolved:
        details = ", ".join(
            f"{dependency} (needed by {requesting_file})"
            for dependency, requesting_file in sorted(unresolved)
        )
        raise ValueError(f"unresolved Android DT_NEEDED dependencies: {details}")


def read_elf_dynamic(path: Path) -> tuple[set[str], str | None]:
    result = subprocess.run(
        ["readelf", "-d", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    needed = set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", result.stdout))
    soname_match = re.search(r"\(SONAME\).*?\[(.*?)\]", result.stdout)
    return needed, soname_match.group(1) if soname_match else None


def ndk_public_library_names(sysroot_libdir: Path) -> set[str]:
    if not sysroot_libdir.is_dir():
        raise ValueError(f"Android NDK public library directory missing: {sysroot_libdir}")
    return {
        path.name
        for path in sysroot_libdir.glob("*.so")
        if path.is_file()
    }


def validate_elf_files(libraries: list[Path], sysroot_libdir: Path) -> None:
    packaged_names = {path.name for path in libraries}
    needed_by_file = {}
    for path in libraries:
        needed, soname = read_elf_dynamic(path)
        needed_by_file[path.name] = needed
        if soname:
            packaged_names.add(soname)

    validate_dependency_closure(
        needed_by_file,
        packaged_names,
        ndk_public_library_names(sysroot_libdir),
    )
