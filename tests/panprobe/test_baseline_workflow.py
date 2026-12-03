#!/usr/bin/env python3
"""Contract checks for the baseline-only GitHub Actions workflow."""

from pathlib import Path
import unittest

import yaml


WORKFLOW = Path(__file__).parents[2] / ".github/workflows/panprobe-baseline.yml"


class BaselineWorkflowTests(unittest.TestCase):
    def test_manual_and_feature_branch_triggers(self):
        self.assertTrue(WORKFLOW.is_file(), "baseline workflow is missing")
        config = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)

        self.assertIn("workflow_dispatch", config["on"])
        self.assertEqual(
            config["on"]["push"]["branches"],
            ["feature/dxvm-backend"],
        )

    def test_workflow_is_read_only_and_builds_baseline_apk(self):
        self.assertTrue(WORKFLOW.is_file(), "baseline workflow is missing")
        config = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(config["permissions"], {"contents": "read"})

        job = config["jobs"]["baseline"]
        self.assertEqual(job["runs-on"], "ubuntu-24.04")
        steps = job["steps"]
        rendered_steps = "\n".join(
            "\n".join(str(value) for value in step.values())
            for step in steps
        )

        self.assertIn("actions/setup-java@", rendered_steps)
        self.assertIn("17", rendered_steps)
        self.assertNotIn("android-actions/setup-android@", rendered_steps)
        self.assertEqual(job["env"]["ANDROID_HOME"], "${{ github.workspace }}/.android-sdk")
        self.assertEqual(job["env"]["ANDROID_SDK_ROOT"], "${{ github.workspace }}/.android-sdk")
        self.assertIn("commandlinetools-linux-15859902_latest.zip", rendered_steps)
        self.assertIn("4e4c464f145a7512b57d088ac6c278c03c9eea610886b35a5e0804e74eedf583", rendered_steps)
        self.assertIn('mkdir -p "$ANDROID_HOME/cmdline-tools/latest"', rendered_steps)
        self.assertIn('sdkmanager="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"', rendered_steps)
        self.assertIn('yes | "$sdkmanager" --licenses', rendered_steps)
        self.assertIn("platforms;android-36", rendered_steps)
        self.assertIn("build-tools;36.0.0", rendered_steps)
        self.assertIn("ndk;29.0.14206865", rendered_steps)
        self.assertIn("cmake;3.22.1", rendered_steps)
        self.assertIn(":app:assembleDebug", rendered_steps)
        self.assertIn("python3 -m venv", rendered_steps)
        self.assertIn("PyYAML==6.0.2", rendered_steps)
        self.assertIn("app/build/outputs/apk/debug/app-debug.apk", rendered_steps)
        self.assertIn("actions/upload-artifact@", rendered_steps)
        self.assertNotIn("dxvmSo", rendered_steps)
        self.assertNotIn("dxvmDepsDir", rendered_steps)
        self.assertNotIn("secrets.", rendered_steps)


if __name__ == "__main__":
    unittest.main()
