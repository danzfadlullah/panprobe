import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
GRADLE = (ROOT / "app/build.gradle.kts").read_text()
README = (ROOT / "README.md").read_text()


class DxvmStagingContractTest(unittest.TestCase):
    def test_dxvm_inputs_are_optional_and_staged_separately_from_panvk(self):
        self.assertIn('gradleProperty("dxvmSo")', GRADLE)
        self.assertIn('gradleProperty("dxvmDepsDir")', GRADLE)
        self.assertIn("build/generated/dxvmJni/arm64-v8a", GRADLE)
        self.assertIn('"libvulkan_wrapper.so"', GRADLE)
        self.assertIn("build/generated/panvkJni", GRADLE)

    def test_dxvm_build_documents_required_inputs(self):
        self.assertIn("-PdxvmSo=", README)
        self.assertIn("-PdxvmDepsDir=", README)

    def test_dxvm_staging_writes_ordered_helper_manifest(self):
        self.assertIn("dxvm-preload-libs.txt", GRADLE)
        self.assertIn("libXau_so6.so", GRADLE)


if __name__ == "__main__":
    unittest.main()
