#!/usr/bin/env python3
"""Tests for fail-closed Android ELF dependency closure checks."""

import unittest

from ci.android_elf_deps import validate_dependency_closure


class AndroidElfDependencyTests(unittest.TestCase):
    def test_accepts_packaged_helper_by_soname(self):
        validate_dependency_closure(
            {"libxcb.so": {"libXau.so.6"}},
            {"libXau_so6.so", "libXau.so.6"},
            set(),
        )

    def test_accepts_ndk_public_library(self):
        validate_dependency_closure(
            {"libvulkan_wrapper.so": {"libc.so", "libdl.so"}},
            set(),
            {"libc.so", "libdl.so"},
        )

    def test_rejects_private_libcutils(self):
        with self.assertRaisesRegex(ValueError, "libcutils.so.*libvulkan_wrapper.so"):
            validate_dependency_closure(
                {"libvulkan_wrapper.so": {"libcutils.so"}},
                set(),
                {"libc.so", "libdl.so"},
            )

    def test_rejects_private_libhardware(self):
        with self.assertRaisesRegex(ValueError, "libhardware.so.*libvulkan_wrapper.so"):
            validate_dependency_closure(
                {"libvulkan_wrapper.so": {"libhardware.so"}},
                set(),
                {"libc.so", "libdl.so"},
            )

    def test_reports_requesting_library_for_unresolved_dependency(self):
        with self.assertRaisesRegex(ValueError, "libmissing.so.*libxcb.so"):
            validate_dependency_closure(
                {"libxcb.so": {"libmissing.so"}},
                set(),
                set(),
            )


if __name__ == "__main__":
    unittest.main()
