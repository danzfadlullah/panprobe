#!/usr/bin/env python3
"""Tests for the DXVM APK and native-input provenance verifier."""

import hashlib
from pathlib import Path
import tempfile
import unittest
import zipfile

from ci.verify_dxvm_apk import verify_apk


ROOT = Path(__file__).resolve().parents[2]
LIB = "lib/arm64-v8a"


def elf64_aarch64(machine=183):
    header = bytearray(64)
    header[:4] = b"\x7fELF"
    header[4:7] = b"\x02\x01\x01"
    header[16:18] = (3).to_bytes(2, "little")
    header[18:20] = machine.to_bytes(2, "little")
    header[20:24] = (1).to_bytes(4, "little")
    header[52:54] = (64).to_bytes(2, "little")
    return bytes(header)


class DxvmApkVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.apk = self.root / "app.apk"
        self.wrapper = self.root / "libvulkan_wrapper.so"
        self.deps = self.root / "deps"
        self.deps.mkdir()
        self.panvk = self.root / "libvulkan_panfrost.so"
        self.ndk_sysroot = self.root / "ndk-sysroot"
        self.ndk_sysroot.mkdir()
        self.wrapper.write_bytes(elf64_aarch64())
        self.panvk.write_bytes(elf64_aarch64())
        self.helpers = {
            "libc++_shared.so": elf64_aarch64(),
            "libXau_so6.so": elf64_aarch64(),
        }
        for name, data in self.helpers.items():
            (self.deps / name).write_bytes(data)
        self.entries = {
            f"{LIB}/libvulkan_wrapper.so": self.wrapper.read_bytes(),
            f"{LIB}/libvulkan_panfrost.so": self.panvk.read_bytes(),
            **{f"{LIB}/{name}": data for name, data in self.helpers.items()},
            "assets/dxvm-preload-libs.txt": b"libXau_so6.so\nlibc++_shared.so\n",
        }
        self._write_apk()
        self.zipalign = self.root / "zipalign"
        self.zipalign.write_text("#!/bin/sh\nexit 0\n")
        self.zipalign.chmod(0o755)

    def tearDown(self):
        self.temp.cleanup()

    def _write_apk(self):
        with zipfile.ZipFile(self.apk, "w") as archive:
            for name, data in self.entries.items():
                archive.writestr(name, data)

    def _verify(self, panvk_sha=None):
        return verify_apk(
            self.apk,
            self.wrapper,
            self.deps,
            panvk_sha or hashlib.sha256(self.panvk.read_bytes()).hexdigest(),
            self.zipalign,
            self.ndk_sysroot,
        )

    def test_requires_dxvm_and_panvk_arm64_entries(self):
        del self.entries[f"{LIB}/libvulkan_wrapper.so"]
        self._write_apk()
        with self.assertRaisesRegex(ValueError, "libvulkan_wrapper.so"):
            self._verify()

    def test_checks_panvk_pinned_hash(self):
        with self.assertRaisesRegex(ValueError, "PanVK.*SHA-256"):
            self._verify("0" * 64)

    def test_rejects_non_arm64_panvk_entry(self):
        self.entries[f"{LIB}/libvulkan_panfrost.so"] = elf64_aarch64(machine=62)
        self.panvk.write_bytes(self.entries[f"{LIB}/libvulkan_panfrost.so"])
        self._write_apk()

        with self.assertRaisesRegex(ValueError, "AArch64.*libvulkan_panfrost"):
            self._verify(hashlib.sha256(self.panvk.read_bytes()).hexdigest())

    def test_rejects_missing_helper_or_wrapper(self):
        (self.deps / "libXau_so6.so").unlink()
        with self.assertRaisesRegex(ValueError, "helper"):
            self._verify()

    def test_checks_apk_alignment_and_dependency_manifest(self):
        self.entries["assets/dxvm-preload-libs.txt"] = b"missing.so\n"
        self._write_apk()
        with self.assertRaisesRegex(ValueError, "preload manifest"):
            self._verify()

        self.entries["assets/dxvm-preload-libs.txt"] = (
            b"libXau_so6.so\nlibc++_shared.so\n"
        )
        self._write_apk()
        result = self._verify()
        self.assertTrue(result["zipalign_ok"])

    def test_rejects_failed_zipalign_check(self):
        self.zipalign.write_text("#!/bin/sh\necho alignment-error >&2\nexit 1\n")
        self.zipalign.chmod(0o755)

        with self.assertRaisesRegex(ValueError, "zipalign verification failed"):
            self._verify()

    def test_prints_artifact_hashes(self):
        result = self._verify()

        self.assertEqual(
            result["apk_sha256"],
            hashlib.sha256(self.apk.read_bytes()).hexdigest(),
        )
        self.assertEqual(
            result["wrapper_sha256"],
            hashlib.sha256(self.wrapper.read_bytes()).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
