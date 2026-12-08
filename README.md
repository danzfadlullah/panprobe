<p align="center"><img src="docs/panprobe-logo-512.png" width="128" alt="PanProbe logo"></p>

# PanProbe

Vulkan feature/extension info and on-device driver tests for the
[PanVK Kbase driver](https://github.com/zenithblue-oss/panvk-kbase-android) on Mali CSF GPUs
(tested: Mali-G615). Runs the native test programs against the bundled driver, shows the results,
and can upload a log zip for bug reports.

Package `dev.zenithblue.panvktest`, minSdk 29. Sibling app: [PanPlay](https://github.com/zenithblue-oss/panplay).

## Install

Download the APK from [Releases](https://github.com/zenithblue-oss/panprobe/releases).

## Build

```sh
export ANDROID_HOME=/path/to/android-sdk     # NDK 29.0.14206865, CMake 3.22.1
./gradlew :app:assembleDebug
```

- The driver `.so` is not committed. `bundled-driver.json` pins a driver release in the driver repo;
  the build downloads it, verifies sha256, and caches it in `~/.cache/panprobe/`.
  Use `-PpanvkSo=/path/to/libvulkan_panfrost.so` to bundle your own build.
- To opt in to packaging DXVM, provide a matching ARM64 wrapper and a directory containing its
  verified helper `.so` dependencies:

  ```sh
  ./gradlew :app:assembleDebug \
    -PdxvmSo=/path/to/libvulkan_wrapper.so \
    -PdxvmDepsDir=/path/to/dxvm-android-deps
  ```

  The wrapper is staged as `libvulkan_wrapper.so` under `arm64-v8a`; helper filenames are preserved.
  Neither DXVM nor helper binaries are committed. Determine the complete dependency closure from
  the exact wrapper and helpers with `readelf -d`, record each `DT_NEEDED`, `SONAME`, and SHA-256,
  and include required aliases explicitly in the supplied directory. Android-provided libraries
  should not be copied into the app. A DXVM build fails if either input is missing or invalid;
  the default PanVK build remains unchanged.
- Native test programs live in `tests/dxvk/vulkan/` and `device/`; shared Vulkan headers are vendored in
  `third_party/vulkan-headers/` (Khronos, Apache-2.0 OR MIT).
- The separate **PanProbe DXVM debug** GitHub Actions workflow is manual-only:
  open Actions → “PanProbe DXVM debug” → “Run workflow”. It builds DXVM and
  its helper libraries from pinned source, then publishes the
  `panprobe-dxvm-debug` APK artifact after verification. A successful build or
  APK verification is not evidence that DXVM runs correctly on a device or
  that DXVK 3.1.1 is compatible with Mali; runtime testing and logs from the
  target GPU are still required. The PanVK baseline workflow and default
  backend remain unchanged.
- `tools/gen_vkinfo.py --registry vk.xml --header vulkan_core.h` regenerates
  `app/src/main/cpp/vkinfo_gen.h` (needs a Mesa checkout's `vk.xml` and `vulkan_core.h`).

## History

Split from `apps/panvk-test` of
[zenithblue-oss/panvk-kbase-android](https://github.com/zenithblue-oss/panvk-kbase-android) with full
history (releases up to 1.2.2). Old release links in that repo point here.

## License

MIT (`LICENSE`); vendored Vulkan headers keep their Khronos license. See `NOTICE.md`.
