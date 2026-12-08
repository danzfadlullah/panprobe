#!/usr/bin/env python3
"""Contract checks for the manual DXVM APK workflow."""

from pathlib import Path
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/panprobe-dxvm.yml"
BASELINE = ROOT / ".github/workflows/panprobe-baseline.yml"


class DxvmWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
        cls.job = cls.config["jobs"]["dxvm"]
        cls.steps = cls.job["steps"]
        cls.rendered = "\n".join(
            "\n".join(str(value) for value in step.values())
            for step in cls.steps
        )

    def test_manual_workflow_is_read_only(self):
        self.assertTrue(WORKFLOW.is_file(), "DXVM workflow is missing")
        self.assertEqual(set(self.config["on"]), {"workflow_dispatch"})
        self.assertEqual(self.config["permissions"], {"contents": "read"})
        self.assertEqual(self.job["runs-on"], "ubuntu-24.04")
        self.assertIn("actions/checkout@v4", self.rendered)
        self.assertIn("actions/setup-java@v4", self.rendered)
        self.assertIn("actions/upload-artifact@v4", self.rendered)
        self.assertNotIn("secrets.", self.rendered)
        self.assertNotIn("releases/download", self.rendered)
        self.assertNotIn(".tzst", self.rendered)

    def test_build_uses_source_builder_and_dxvm_gradle_properties(self):
        self.assertIn("ci/build_dxvm_android.sh", self.rendered)
        self.assertIn("ndk;29.0.14206865", self.rendered)
        self.assertIn("patchelf", self.rendered)
        self.assertIn("-PdxvmSo=${{ steps.dxvm.outputs.dxvm_so }}", self.rendered)
        self.assertIn(
            "-PdxvmDepsDir=${{ steps.dxvm.outputs.dxvm_deps_dir }}",
            self.rendered,
        )
        self.assertIn("--ndk-sysroot", self.rendered)
        self.assertIn(":app:assembleDebug", self.rendered)

    def test_artifact_is_distinct_and_verification_precedes_upload(self):
        verify_index = self.rendered.index("verify_dxvm_apk.py")
        upload_index = self.rendered.index("actions/upload-artifact@v4")

        self.assertLess(verify_index, upload_index)
        self.assertIn("panprobe-dxvm-debug", self.rendered)
        self.assertIn("GITHUB_STEP_SUMMARY", self.rendered)
        self.assertIn("app-debug.apk", self.rendered)

    def test_baseline_workflow_remains_baseline_only(self):
        baseline = yaml.load(BASELINE.read_text(), Loader=yaml.BaseLoader)
        baseline_steps = "\n".join(
            str(value)
            for step in baseline["jobs"]["baseline"]["steps"]
            for value in step.values()
        )

        self.assertEqual(baseline["jobs"]["baseline"]["steps"][-1]["with"]["name"],
                         "panprobe-baseline-debug")
        self.assertNotIn("dxvmSo", baseline_steps)
        self.assertNotIn("dxvmDepsDir", baseline_steps)


if __name__ == "__main__":
    unittest.main()
