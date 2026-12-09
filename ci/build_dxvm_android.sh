#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCK="$ROOT/ci/dxvm-sources.lock.json"
WORK="${DXVM_WORK:-${RUNNER_TEMP:-${TMPDIR:-/tmp}}/panprobe-dxvm-source}"
BUILD="$WORK/build"
DEPS_SYSROOT="$WORK/sysroot"
DEPS="$WORK/dxvm-deps"
PAYLOAD="$WORK/dxvm-payload"
OUT="$BUILD-dxvm-android/src/vulkan/dxvm/libvulkan_wrapper.so"
NDK="${ANDROID_NDK_HOME:-${ANDROID_HOME:-}/ndk/27.0.12077973}"

for tool in git python3 meson ninja readelf patchelf cmake; do
  command -v "$tool" >/dev/null || { echo "Missing required tool: $tool" >&2; exit 1; }
done
test -x "$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang" || {
  echo "Android NDK toolchain not found at $NDK" >&2
  exit 1
}
for source_key in dxvm mesa spirv_tools spirv_headers libdrm xcb xau xcb_proto; do
  python3 - "$LOCK" "$source_key" <<'PY'
import json, re, sys
source = json.load(open(sys.argv[1]))["sources"][sys.argv[2]]
if not re.fullmatch(r"[0-9a-f]{40}", source["revision"]):
    raise SystemExit(f"source {sys.argv[2]} is not pinned to a commit")
PY
done

# Keep $WORK/build and $WORK/sysroot across runs: the workflow caches
# them between invocations, and meson rewires changed inputs itself.
# Sources are refreshed in place by checkout_source below.
rm -rf "$WORK/dxvm-payload" "$WORK/dxvm-deps"
mkdir -p "$WORK/src" "$BUILD" "$DEPS_SYSROOT" "$DEPS" "$PAYLOAD"

checkout_source() {
  local key="$1" destination="$2" url revision
  readarray -t source_fields < <(python3 - "$LOCK" "$key" <<'PY'
import json, sys
source = json.load(open(sys.argv[1]))["sources"][sys.argv[2]]
print(source["url"])
print(source["revision"])
PY
)
  url="${source_fields[0]}"
  revision="${source_fields[1]}"
  # Warm-cache fast path: a restored tree already at the pinned
  # commit needs no fetch/checkout. Fetching and checking out the
  # same revision anyway refreshes file mtimes after cache
  # restore, which makes ninja/cmake rebuild nearly everything
  # (measured ~165s of the warm run) despite the workdir cache.
  if [ -d "$WORK/src/$destination/.git" ]; then
    cached="$(git -C "$WORK/src/$destination" rev-parse 'HEAD^{commit}' 2>/dev/null || true)"
    cached_expected="$(git -C "$WORK/src/$destination" rev-parse "$revision^{commit}" 2>/dev/null || true)"
    if [ -n "$cached" ] && [ "$cached" = "$cached_expected" ]; then
      echo "cached $key @ $cached, skipping fetch"
      return 0
    fi
  fi
  echo "checkout $key <- $url @ $revision"
  git -C "$WORK/src" init -q "$destination"
  git -C "$WORK/src/$destination" remote set-url origin "$url" 2>/dev/null || \
    git -C "$WORK/src/$destination" remote add origin "$url"
  git -C "$WORK/src/$destination" fetch --depth=1 origin "$revision" || true
  git -C "$WORK/src/$destination" checkout --detach "$revision" || true
  actual="$(git -C "$WORK/src/$destination" rev-parse HEAD 2>/dev/null || echo none)"
  # The pin may name an annotated tag object rather than its commit
  # (libdrm's pin does); compare against the peeled commit.
  expected="$(git -C "$WORK/src/$destination" rev-parse "$revision^{commit}" 2>/dev/null || echo "$revision")"
  if [ "$actual" != "$expected" ]; then
    # Some hosts (e.g. gitlab.freedesktop.org) refuse arbitrary-SHA
    # fetches and hand back a branch tip instead. Fall back to a full
    # fetch and check the pinned revision out of history.
    echo "SHA fetch for $key landed on $actual, expected $expected; fetching full history"
    git -C "$WORK/src/$destination" fetch origin
    git -C "$WORK/src/$destination" checkout --detach "$revision"
    actual="$(git -C "$WORK/src/$destination" rev-parse HEAD)"
    expected="$(git -C "$WORK/src/$destination" rev-parse "$revision^{commit}")"
  fi
  echo "checked out $key @ $actual"
  test "$actual" = "$expected"
}

checkout_source dxvm DXVM
checkout_source mesa mesa
checkout_source spirv_tools SPIRV-Tools
checkout_source spirv_headers SPIRV-Headers
checkout_source libdrm libdrm
checkout_source xcb libxcb
checkout_source xau libXau
checkout_source xcb_proto xcb-proto

export ANDROID_NDK_HOME="$NDK"
export NDK="$NDK"
export PATH="$NDK:$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin:$PATH"
export CC="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang"
export CXX="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/clang++"
export AR="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-ar"
export STRIP="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip"
export TARGET=aarch64-linux-android33
export ANDROID_SYSROOT="$NDK/toolchains/llvm/prebuilt/linux-x86_64/sysroot"
export PKG_CONFIG_ALLOW_CROSS=1
export PKG_CONFIG_LIBDIR="$DEPS_SYSROOT/usr/lib/aarch64-linux-android/pkgconfig:$DEPS_SYSROOT/usr/share/pkgconfig:$ANDROID_SYSROOT/usr/lib/aarch64-linux-android/33/pkgconfig:$ANDROID_SYSROOT/usr/share/pkgconfig"
# The wrapper is placed first in PATH for the libxcb stage, so it must
# call the real pkg-config by absolute path; a bare "pkg-config" inside
# it re-enters the wrapper forever (the 3-hour CI hang).
REAL_PKG_CONFIG="$(command -v pkg-config)"
# Rewrite generated config files only when their content changed:
# bumping their mtime every run makes meson/cmake regenerate and
# rebuild everything despite a warm cache.
write_if_changed() {
  local file="$1"
  if [ -f "$file" ] && cmp -s "$file.tmp" "$file"; then
    rm -f "$file.tmp"
  else
    mv "$file.tmp" "$file"
  fi
}
cat > "$WORK/pkg-config.tmp" <<EOF
#!/usr/bin/env bash
exec env PKG_CONFIG_SYSROOT_DIR="$DEPS_SYSROOT" \
  PKG_CONFIG_LIBDIR="$PKG_CONFIG_LIBDIR" \
  "$REAL_PKG_CONFIG" "\$@"
EOF
chmod +x "$WORK/pkg-config.tmp"
write_if_changed "$WORK/pkg-config"
chmod +x "$WORK/pkg-config"

cat > "$WORK/android-cross.ini.tmp" <<EOF
[binaries]
c = ['ccache', '$CC', '--target=$TARGET', '--sysroot=$ANDROID_SYSROOT']
cpp = ['ccache', '$CXX', '--target=$TARGET', '--sysroot=$ANDROID_SYSROOT', '-stdlib=libc++']
ar = '$AR'
strip = '$STRIP'
pkg-config = '$WORK/pkg-config'

[built-in options]
c_args = ['-fPIC']
cpp_args = ['-fPIC', '-stdlib=libc++']
c_link_args = ['-fuse-ld=lld', '-rtlib=compiler-rt', '-unwindlib=none']
cpp_link_args = ['-fuse-ld=lld', '-rtlib=compiler-rt', '-unwindlib=none', '-stdlib=libc++']

[properties]
needs_exe_wrapper = true
pkg_config_libdir = ['$DEPS_SYSROOT/usr/lib/aarch64-linux-android/pkgconfig', '$DEPS_SYSROOT/usr/share/pkgconfig', '$ANDROID_SYSROOT/usr/lib/aarch64-linux-android/33/pkgconfig', '$ANDROID_SYSROOT/usr/share/pkgconfig']

[host_machine]
system = 'android'
cpu_family = 'aarch64'
cpu = 'aarch64'
endian = 'little'
EOF
write_if_changed "$WORK/android-cross.ini"

echo "=== stage: xcb-proto (elapsed ${SECONDS}s) ==="
if [ ! -f "$DEPS_SYSROOT/usr/share/xcb/xproto.xml" ]; then
(
  cd "$WORK/src/xcb-proto"
  ./autogen.sh --prefix=/usr
  make -j"$(nproc)" DESTDIR="$DEPS_SYSROOT" install
)
fi
# libXau needs X11/Xfuncproto.h and the xproto pkg-config entry,
# which modern xcb-proto no longer installs. They come from the
# host's x11proto-dev package (installed by the workflow); stage
# them into the cross sysroot.
test -f /usr/share/pkgconfig/xproto.pc || { echo "x11proto-dev not installed on this host"; exit 1; }
mkdir -p "$DEPS_SYSROOT/usr/include" "$DEPS_SYSROOT/usr/share/pkgconfig"
cp -a /usr/include/X11 "$DEPS_SYSROOT/usr/include/"
cp /usr/share/pkgconfig/xproto.pc "$DEPS_SYSROOT/usr/share/pkgconfig/xproto.pc"
echo "=== stage: libXau ==="
if [ ! -f "$BUILD/libXau/build.ninja" ]; then
meson setup "$BUILD/libXau" "$WORK/src/libXau" \
  --cross-file "$WORK/android-cross.ini" --prefix=/usr \
  --libdir=lib/aarch64-linux-android --buildtype=release
fi
DESTDIR="$DEPS_SYSROOT" ninja -C "$BUILD/libXau" install
export PKG_CONFIG_PATH="$DEPS_SYSROOT/usr/lib/aarch64-linux-android/pkgconfig:$DEPS_SYSROOT/usr/share/pkgconfig"
# libxcb's autogen needs xorg-macros (XORG_MACROS_VERSION). The runner
# apt mirrors do not carry it, so build the pinned util-macros release
# into the work dir and point aclocal at its m4 files.
if [ ! -f "$WORK/m4prefix/share/aclocal/xorg-macros.m4" ]; then
curl -fsSL --max-time 120 "https://xorg.freedesktop.org/releases/individual/util/util-macros-1.20.2.tar.xz" -o "$WORK/util-macros.tar.xz"
tar -xf "$WORK/util-macros.tar.xz" -C "$WORK"
(
  cd "$WORK/util-macros-1.20.2"
  ./configure --prefix="$WORK/m4prefix"
  make install
)
fi
export ACLOCAL_PATH="$WORK/m4prefix/share/aclocal:${ACLOCAL_PATH:-}"
(
  cd "$WORK/src/libxcb"
  # libxcb generates its protocol sources from $prefix/share/xcb on the
  # host; point that path at the staged xcb-proto install.
  if [ ! -e /usr/share/xcb/xproto.xml ]; then
    ln -sfn "$DEPS_SYSROOT/usr/share/xcb" /usr/share/xcb 2>/dev/null || \
      sudo ln -sfn "$DEPS_SYSROOT/usr/share/xcb" /usr/share/xcb
  fi
  export PYTHONPATH="$(find "$DEPS_SYSROOT/usr/lib" -maxdepth 2 -name site-packages | head -n 1):${PYTHONPATH:-}"
  # Route pkg-config through the sysroot wrapper so -I/-L paths from
  # staged .pc files (libXau headers above all) resolve into the
  # staging sysroot instead of the host filesystem.
  export PATH="$WORK:$PATH"
  # libtool strips --target from CFLAGS/LDFLAGS in link mode
  # (verified locally by logging compiler argv), so embed
  # target/sysroot in CC/CXX themselves: every compile and link
  # invocation then carries them.
  export CC="$CC --target=$TARGET --sysroot=$ANDROID_SYSROOT"
  export CXX="$CXX --target=$TARGET --sysroot=$ANDROID_SYSROOT"
  export AR STRIP
  export CFLAGS="--target=$TARGET --sysroot=$ANDROID_SYSROOT -fPIC"
  export CXXFLAGS="$CFLAGS -stdlib=libc++"
  # libtool's CCLD step only sees LDFLAGS, not CFLAGS: the cross
  # target/sysroot must be repeated here or clang links for the host
  # and ld.lld cannot find the Android crt objects.
  export LDFLAGS="--target=$TARGET --sysroot=$ANDROID_SYSROOT -fuse-ld=lld"
  echo "=== stage: libxcb autogen (elapsed ${SECONDS}s) ==="
  if [ ! -f Makefile ]; then
  ./autogen.sh --host=aarch64-linux-android \
    --prefix=/usr --libdir=/usr/lib/aarch64-linux-android \
    --disable-static --enable-shared --disable-devel-docs
  fi
  make -j"$(nproc)" DESTDIR="$DEPS_SYSROOT" install
)

# Build the minimal libdrm runtime needed by the DXVM wrapper.
echo "=== stage: libdrm (elapsed ${SECONDS}s) ==="
if [ ! -f "$BUILD/libdrm/build.ninja" ]; then
meson setup "$BUILD/libdrm" "$WORK/src/libdrm" \
  --cross-file "$WORK/android-cross.ini" --prefix=/usr \
  --libdir=lib/aarch64-linux-android --buildtype=release \
  -Dintel=disabled -Dradeon=disabled -Damdgpu=disabled -Dnouveau=disabled \
  -Dvmwgfx=disabled -Dfreedreno=disabled -Detnaviv=disabled -Dtests=false \
  -Dman-pages=disabled -Dudev=false
fi
DESTDIR="$DEPS_SYSROOT" ninja -C "$BUILD/libdrm" install

echo "=== stage: SPIRV-Tools (cmake) (elapsed ${SECONDS}s) ==="
# Build only the static libraries DXVM links (SPIRV-Tools, -opt,
# -link, -diff). SPIRV-Tools has no meson build upstream (the pin
# ships CMake only; a meson setup here can never work), so
# cross-compile with the NDK CMake toolchain and build just those
# four targets in parallel.
SPV="$WORK/src/SPIRV-Tools"
if [ "$(readlink "$SPV/external/spirv-headers" || true)" != "$WORK/src/SPIRV-Headers" ]; then
  rm -rf "$SPV/external/spirv-headers"
  ln -s "$WORK/src/SPIRV-Headers" "$SPV/external/spirv-headers"
fi
if [ ! -f "$BUILD/spirv-tools/CMakeCache.txt" ]; then
cmake -S "$SPV" -B "$BUILD/spirv-tools" -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-33 \
  -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
  -DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache \
  -DSPIRV_SKIP_EXECUTABLES=ON -DSPIRV_SKIP_TESTS=ON -DSPIRV_WERROR=OFF
fi
# SPIRV-Tools is only an alias (not buildable); the static target
# behind it is SPIRV-Tools-static, output libSPIRV-Tools.a.
cmake --build "$BUILD/spirv-tools" -j"$(nproc)" --target \
  SPIRV-Tools-static SPIRV-Tools-opt SPIRV-Tools-link SPIRV-Tools-diff
mkdir -p "$WORK/src/DXVM/src/vulkan/dxvm/lib"
cp "$BUILD/spirv-tools/source/libSPIRV-Tools.a" \
   "$BUILD/spirv-tools/source/opt/libSPIRV-Tools-opt.a" \
   "$BUILD/spirv-tools/source/link/libSPIRV-Tools-link.a" \
   "$BUILD/spirv-tools/source/diff/libSPIRV-Tools-diff.a" \
   "$WORK/src/DXVM/src/vulkan/dxvm/lib/"
mkdir -p "$WORK/src/DXVM/src/vulkan/dxvm/include/spirv-tools"
cp -a "$WORK/src/SPIRV-Tools/include/." \
  "$WORK/src/DXVM/src/vulkan/dxvm/include/spirv-tools/"

# Apply the pinned compatibility deltas observed in the verified local source build.
if git -C "$WORK/src/mesa" apply --check \
     "$ROOT/ci/patches/bionic-vulkan-wrapper-dxvm.patch" 2>/dev/null; then
  git -C "$WORK/src/mesa" apply \
    "$ROOT/ci/patches/bionic-vulkan-wrapper-dxvm.patch"
elif git -C "$WORK/src/mesa" apply --check -R \
     "$ROOT/ci/patches/bionic-vulkan-wrapper-dxvm.patch" 2>/dev/null; then
  echo "mesa bionic patch already applied (cached tree), skipping"
else
  echo "mesa bionic patch neither applies cleanly nor is already applied; failing"
  exit 1
fi
if patch --dry-run -p1 -d "$WORK/src/DXVM/src/vulkan/dxvm" \
     < "$ROOT/ci/patches/dxvm-android-build-compat.patch" >/dev/null 2>&1; then
  patch -p1 -d "$WORK/src/DXVM/src/vulkan/dxvm" \
    < "$ROOT/ci/patches/dxvm-android-build-compat.patch"
elif patch --dry-run -R -p1 -d "$WORK/src/DXVM/src/vulkan/dxvm" \
     < "$ROOT/ci/patches/dxvm-android-build-compat.patch" >/dev/null 2>&1; then
  echo "DXVM compat patch already applied (cached tree), skipping"
else
  echo "DXVM compat patch neither applies cleanly nor is already applied; failing"
  exit 1
fi
rm -rf "$WORK/src/mesa/src/vulkan/dxvm"
cp -a "$WORK/src/DXVM/src/vulkan/dxvm" "$WORK/src/mesa/src/vulkan/dxvm"

cat > "$WORK/mesa-cross.ini.tmp" <<EOF
[binaries]
c = ['ccache', '$CC', '--target=$TARGET', '--sysroot=$ANDROID_SYSROOT']
cpp = ['ccache', '$CXX', '--target=$TARGET', '--sysroot=$ANDROID_SYSROOT', '-stdlib=libc++']
ar = '$AR'
strip = '$STRIP'
pkg-config = '$WORK/pkg-config'

[built-in options]
c_args = ['-fPIC']
cpp_args = ['-fPIC', '-stdlib=libc++']
c_link_args = ['-fuse-ld=lld', '-rtlib=compiler-rt', '-unwindlib=none', '-Wl,--unresolved-symbols=ignore-all']
cpp_link_args = ['-fuse-ld=lld', '-rtlib=compiler-rt', '-unwindlib=none', '-stdlib=libc++', '-Wl,--unresolved-symbols=ignore-all']

[properties]
needs_exe_wrapper = true
pkg_config_libdir = ['$DEPS_SYSROOT/usr/lib/aarch64-linux-android/pkgconfig', '$DEPS_SYSROOT/usr/share/pkgconfig', '$ANDROID_SYSROOT/usr/lib/aarch64-linux-android/33/pkgconfig', '$ANDROID_SYSROOT/usr/share/pkgconfig']

[host_machine]
system = 'android'
cpu_family = 'aarch64'
cpu = 'aarch64'
endian = 'little'
EOF
write_if_changed "$WORK/mesa-cross.ini"

echo "=== stage: mesa configure (elapsed ${SECONDS}s) ==="
cd "$WORK/src/mesa"
if [ ! -f "$BUILD-dxvm-android/build.ninja" ]; then
meson setup "$BUILD-dxvm-android" --cross-file "$WORK/mesa-cross.ini" --wrap-mode=nodownload \
  -Dvulkan-drivers=wrapper -Dgallium-drivers= -Dopengl=false \
  -Dgles1=false -Dgles2=false -Dvulkan-layers= -Dtools= \
  -Dplatforms=android -Dandroid-stub=true \
  -Dandroid-libbacktrace=disabled -Dplatform-sdk-version=33 \
  -Dllvm=false -Dgallium-rusticl=false \
  -Dshader-cache=false -Db_lundef=false -Ddxvm-patched-spirv-tools=true
fi
echo "=== stage: mesa ninja wrapper (elapsed ${SECONDS}s) ==="
ninja -C "$BUILD-dxvm-android" src/vulkan/dxvm/libvulkan_wrapper.so

test -f "$OUT" || { echo "DXVM wrapper build did not produce $OUT" >&2; exit 1; }
readelf -h "$OUT" | grep -q 'AArch64' || {
  echo "DXVM wrapper is not an AArch64 ELF" >&2
  exit 1
}

install -m 0644 "$OUT" "$PAYLOAD/libvulkan_wrapper.so"
install -m 0644 "$DEPS_SYSROOT/usr/lib/aarch64-linux-android/libxcb.so" "$DEPS/"
# Meson installs the versioned name plus symlinks; some installs
# only land libXau.so. Its SONAME is libXau.so.6 either way, and
# plain install dereferences the symlink to the real contents.
XAU_LIB="$DEPS_SYSROOT/usr/lib/aarch64-linux-android/libXau.so.6"
if [ ! -e "$XAU_LIB" ]; then
  XAU_LIB="$DEPS_SYSROOT/usr/lib/aarch64-linux-android/libXau.so"
fi
ls -l "$DEPS_SYSROOT/usr/lib/aarch64-linux-android/" | grep -i xau || true
install -m 0644 "$XAU_LIB" "$DEPS/libXau_so6.so"
install -m 0644 "$DEPS_SYSROOT/usr/lib/aarch64-linux-android/libdrm.so" "$DEPS/"
install -m 0644 "$NDK/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/libc++_shared.so" "$DEPS/"
# The pinned mesa links libcutils/libhardware through its
# android_stub no-op implementations (property/trace and
# hw_get_module). They are private platform libraries absent
# from the NDK public sysroot, so stage the stubs as preload
# helpers: the loader then resolves the wrapper's DT_NEEDED to
# the already-loaded objects by SONAME, mirroring the fork's
# Termux runtime (which keeps android_stub on RUNPATH). The
# remaining stub names (log/nativewindow/sync) are NDK-public
# and resolve to the real system libraries on device.
install -m 0644 "$BUILD-dxvm-android/src/android_stub/libcutils.so" "$DEPS/"
install -m 0644 "$BUILD-dxvm-android/src/android_stub/libhardware.so" "$DEPS/"

# Remove any build-host RUNPATH before the wrapper is staged in the APK.
patchelf --remove-rpath "$PAYLOAD/libvulkan_wrapper.so"
test ! -e "$DEPS/libvulkan_wrapper.so" || {
  echo "DXVM wrapper must be supplied separately from helper libraries" >&2
  exit 1
}

# Fail closed on ELF architecture and unresolved non-platform DT_NEEDED entries.
for library in "$PAYLOAD/libvulkan_wrapper.so" "$DEPS"/*.so; do
  readelf -h "$library" | grep -q 'AArch64' || {
    echo "Non-AArch64 helper: $library" >&2
    exit 1
  }
done
LIBRARIES=("$PAYLOAD/libvulkan_wrapper.so" "$DEPS"/*.so)
PYTHONPATH="$ROOT/ci" python3 - "$ANDROID_SYSROOT/usr/lib/aarch64-linux-android/33" \
  "${LIBRARIES[@]}" <<'PY'
from pathlib import Path
import sys
from android_elf_deps import validate_elf_files

validate_elf_files(
    [Path(value) for value in sys.argv[2:]],
    Path(sys.argv[1]),
)
PY

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "dxvm_build_dir=$BUILD-dxvm-android"
    echo "dxvm_so=$PAYLOAD/libvulkan_wrapper.so"
    echo "dxvm_deps_dir=$DEPS"
  } >> "$GITHUB_OUTPUT"
fi
echo "DXVM_BUILD_DIR=$BUILD-dxvm-android"
echo "DXVM_SO=$PAYLOAD/libvulkan_wrapper.so"
echo "DXVM_DEPS_DIR=$DEPS"
