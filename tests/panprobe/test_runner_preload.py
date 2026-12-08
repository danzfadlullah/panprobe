import os
import pathlib
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]


class RunnerPreloadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="panprobe-runner-", dir="/tmp/opencode")
        cls.work = pathlib.Path(cls.temp.name)
        cls.runner = cls.work / "runner"
        subprocess.run(
            ["cc", "-D_GNU_SOURCE", str(ROOT / "app/src/main/cpp/runner.c"), "-ldl", "-o", str(cls.runner)],
            check=True,
        )
        cls.test_lib = cls.work / "test.so"
        src = cls.work / "test.c"
        src.write_text('#include <stdio.h>\nint main(int argc,char **argv){(void)argc;(void)argv;puts("TEST_MAIN_CALLED");return 0;}\n')
        subprocess.run(["cc", "-shared", "-fPIC", str(src), "-o", str(cls.test_lib)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_runner(self, preload=None):
        env = os.environ.copy()
        if preload is None:
            env.pop("PANPROBE_PRELOAD_LIBS", None)
        else:
            env["PANPROBE_PRELOAD_LIBS"] = preload
        return subprocess.run([str(self.runner), str(self.test_lib)], env=env, capture_output=True, text=True)

    def test_empty_preload_preserves_existing_runner_behavior(self):
        result = self.run_runner("")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TEST_MAIN_CALLED", result.stdout)

    def test_missing_preload_fails_before_test_main(self):
        missing = str(self.work / "missing.so")
        result = self.run_runner(missing)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"PANPROBE_PRELOAD_FAIL path={missing}", result.stderr)
        self.assertNotIn("TEST_MAIN_CALLED", result.stdout)


if __name__ == "__main__":
    unittest.main()
