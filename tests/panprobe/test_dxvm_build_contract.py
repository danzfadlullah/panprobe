#!/usr/bin/env python3
"""Contract checks for the source-built DXVM Android payload."""

import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
LOCK_PATH = ROOT / "ci/dxvm-sources.lock.json"
BUILDER_PATH = ROOT / "ci/build_dxvm_android.sh"


class DxvmBuildContractTests(unittest.TestCase):
    def test_source_lock_pins_all_non_platform_inputs(self):
        self.assertTrue(LOCK_PATH.is_file(), "DXVM source lock is missing")
        lock = json.loads(LOCK_PATH.read_text())

        for name in ("dxvm", "mesa", "spirv_tools", "spirv_headers", "libdrm", "xcb", "xau"):
            with self.subTest(source=name):
                source = lock["sources"][name]
                self.assertTrue(source["url"])
                self.assertRegex(source["revision"], r"^[0-9a-f]{40}$")

    def test_builder_uses_locked_revisions_and_android_cross_toolchain(self):
        self.assertTrue(BUILDER_PATH.is_file(), "DXVM source builder is missing")
        builder = BUILDER_PATH.read_text()

        self.assertIn("dxvm-sources.lock.json", builder)
        self.assertIn("checkout --detach", builder)
        self.assertIn("aarch64-linux-android", builder)
        self.assertIn("ANDROID_NDK_HOME", builder)
        self.assertIn("meson setup", builder)
        self.assertIn("ninja", builder)

    def test_builder_exposes_ndk_build_from_ndk_root(self):
        builder = BUILDER_PATH.read_text()

        self.assertIn('PATH="$NDK:$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin:$PATH"', builder)
        self.assertIn("SPIRV_SKIP_EXECUTABLES=ON", builder)

    def test_builder_keeps_ndk_sysroot_separate_from_dependency_staging(self):
        builder = BUILDER_PATH.read_text()

        self.assertIn("ANDROID_SYSROOT=", builder)
        self.assertIn('DEPS_SYSROOT="$WORK/sysroot"', builder)
        self.assertIn('DESTDIR="$DEPS_SYSROOT"', builder)
        self.assertNotIn('export SYSROOT="$NDK/', builder)

    def test_builder_does_not_stage_an_unverified_xcb_sync_stub(self):
        builder = BUILDER_PATH.read_text()

        self.assertNotIn("libxcb-sync.so", builder)
        self.assertNotIn("x11-stubs", builder)

    def test_builder_packages_only_cutils_and_hardware_android_stubs(self):
        # The wrapper's DT_NEEDED includes libcutils/libhardware,
        # which are absent from the NDK public sysroot. Stage only
        # those two android_stub libraries as preload helpers (the
        # bionic patch makes their hw_get_module/property_get
        # stubs fail safely); log/nativewindow/sync stubs must
        # never shadow the real system libraries.
        builder = BUILDER_PATH.read_text()

        self.assertIn('src/android_stub/libcutils.so" "$DEPS/', builder)
        self.assertIn('src/android_stub/libhardware.so" "$DEPS/', builder)
        self.assertNotIn('src/android_stub/liblog.so" "$DEPS/', builder)
        self.assertNotIn('src/android_stub/libnativewindow.so" "$DEPS/', builder)
        self.assertNotIn('src/android_stub/libsync.so" "$DEPS/', builder)
        self.assertNotIn('src/android_stub/libbacktrace.so" "$DEPS/', builder)

    def test_builder_does_not_assume_private_android_libraries_are_accessible(self):
        builder = BUILDER_PATH.read_text()

        self.assertNotIn('"libcutils.so"', builder)
        self.assertNotIn('"libhardware.so"', builder)

    def test_source_compatibility_patches_are_versioned_and_applied(self):
        builder = BUILDER_PATH.read_text()
        patch_dir = ROOT / "ci/patches"

        self.assertIn("bionic-vulkan-wrapper-dxvm.patch", builder)
        self.assertIn("dxvm-android-build-compat.patch", builder)
        for patch_name in ("bionic-vulkan-wrapper-dxvm.patch", "dxvm-android-build-compat.patch"):
            patch = patch_dir / patch_name
            self.assertTrue(patch.is_file())
            added_lines = (
                line for line in patch.read_text().splitlines()
                if line.startswith("+") and not line.startswith("+++")
            )
            self.assertFalse(any("/tmp/opencode/" in line for line in added_lines))

    def test_builder_emits_wrapper_and_helper_directory(self):
        builder = BUILDER_PATH.read_text()

        self.assertIn("libvulkan_wrapper.so", builder)
        self.assertIn("dxvm_so=", builder)
        self.assertIn("dxvm_deps_dir=", builder)
        self.assertIn("dxvm_build_dir=", builder)
        self.assertIn("GITHUB_OUTPUT", builder)

    def test_builder_rejects_missing_or_non_arm64_outputs(self):
        builder = BUILDER_PATH.read_text()

        self.assertIn('OUT="$BUILD-dxvm-android/src/vulkan/dxvm/libvulkan_wrapper.so"', builder)
        self.assertIn('test -f "$OUT"', builder)
        self.assertIn("readelf -h", builder)
        self.assertIn("AArch64", builder)
        self.assertIn("DT_NEEDED", builder)
        self.assertIn("exit 1", builder)

    def test_builder_resolves_dependency_sonames_before_dt_needed_checks(self):
        builder = BUILDER_PATH.read_text()

        self.assertIn("android_elf_deps", builder)
        self.assertIn("validate_elf_files(", builder)

    def test_builder_does_not_use_release_or_private_binary_inputs(self):
        builder = BUILDER_PATH.read_text()
        forbidden = (
            "DXVM_GH_TAG",
            "DXVM_GH_REPO",
            "secrets.",
            "panprobe-dxvm-inputs",
            "releases/download",
            ".tzst",
        )
        for token in forbidden:
            with self.subTest(token=token):
                self.assertNotIn(token, builder)



if __name__ == "__main__":
    unittest.main()
