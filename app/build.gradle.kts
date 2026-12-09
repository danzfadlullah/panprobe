import java.net.URI
import java.security.MessageDigest

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Bundled driver: pinned released binary (../bundled-driver.json), downloaded at build time and
// sha256-checked; never committed. Override with -PpanvkSo=<path> (skips the pin check).
val bundledDriverJsonFile = File(rootDir, "bundled-driver.json")
@Suppress("UNCHECKED_CAST")
val bundledDriver = groovy.json.JsonSlurper().parse(bundledDriverJsonFile) as Map<String, Any?>
@Suppress("UNCHECKED_CAST")
val bundledRelease = bundledDriver["release"] as Map<String, Any?>
val pinnedSha = bundledRelease["sha256"] as String
val pinnedUrl = "https://github.com/${bundledRelease["repo"]}/releases/download/${bundledRelease["tag"]}/${bundledRelease["asset"]}"
val pinnedCache = File(System.getProperty("user.home"), ".cache/panprobe/${pinnedSha}.so")

fun sha256Of(f: File): String {
    val md = MessageDigest.getInstance("SHA-256")
    f.inputStream().use { ins ->
        val buf = ByteArray(1 shl 16)
        while (true) { val n = ins.read(buf); if (n < 0) break; md.update(buf, 0, n) }
    }
    return md.digest().joinToString("") { "%02x".format(it) }
}

val panvkSoProp = providers.gradleProperty("panvkSo").orNull
val panvkSoFile = if (panvkSoProp != null) file(panvkSoProp) else pinnedCache
val dxvmSoProp = providers.gradleProperty("dxvmSo").orNull
val dxvmDepsDirProp = providers.gradleProperty("dxvmDepsDir").orNull
val dxvmJniDir = file("build/generated/dxvmJni/arm64-v8a")
val dxvmAssetsDir = file("build/generated/dxvmAssets")

val stageDxvm = tasks.register("stageDxvm") {
    onlyIf { dxvmSoProp != null || dxvmDepsDirProp != null }
    doLast {
        if (dxvmSoProp == null || dxvmDepsDirProp == null) {
            throw GradleException("DXVM packaging requires both -PdxvmSo=<ARM64 wrapper .so> and -PdxvmDepsDir=<helper directory>")
        }
        val wrapper = file(dxvmSoProp)
        val deps = file(dxvmDepsDirProp)
        if (!wrapper.isFile) throw GradleException("DXVM wrapper not found: ${wrapper.absolutePath}")
        if (!deps.isDirectory) throw GradleException("DXVM dependency directory not found: ${deps.absolutePath}")
        val helpers = deps.listFiles()?.filter { it.isFile && it.extension == "so" }.orEmpty()
        if (helpers.isEmpty()) throw GradleException("DXVM dependency directory contains no .so helper libraries: ${deps.absolutePath}")
        if (helpers.any { it.name == "libvulkan_wrapper.so" }) {
            throw GradleException("DXVM helper directory must not contain libvulkan_wrapper.so; provide it with -PdxvmSo")
        }
        delete(dxvmJniDir)
        dxvmJniDir.mkdirs()
        wrapper.copyTo(File(dxvmJniDir, "libvulkan_wrapper.so"), overwrite = true)
        helpers.forEach { it.copyTo(File(dxvmJniDir, it.name), overwrite = true) }
        val preloadNames = buildList {
            if (helpers.any { it.name == "libXau_so6.so" }) add("libXau_so6.so")
            if (helpers.any { it.name == "libxcb.so" }) add("libxcb.so")
            addAll(helpers.map { it.name }.filterNot { it == "libXau_so6.so" || it == "libxcb.so" }.sorted())
        }
        dxvmAssetsDir.mkdirs()
        File(dxvmAssetsDir, "dxvm-preload-libs.txt").writeText(preloadNames.joinToString("\n", postfix = "\n"))
        logger.lifecycle("Staged DXVM wrapper and ${helpers.size} helper libraries in ${dxvmJniDir.absolutePath}")
    }
}

val checkPanvkSo = tasks.register("checkPanvkSo") {
    inputs.property("panvkSoPath", panvkSoFile.absolutePath)
    inputs.property("pinnedSha", pinnedSha)
    outputs.upToDateWhen { panvkSoFile.exists() && (panvkSoProp != null || sha256Of(panvkSoFile) == pinnedSha) }
    doLast {
        if (panvkSoProp != null) {
            if (!panvkSoFile.exists()) throw GradleException("panvkSo not found: ${panvkSoFile.absolutePath}")
            if (sha256Of(panvkSoFile) != pinnedSha) logger.warn("WARNING: -PpanvkSo sha256 != bundled-driver.json pin ($pinnedSha): APK label will not match the bundled .so")
            return@doLast
        }
        if (!(pinnedCache.exists() && sha256Of(pinnedCache) == pinnedSha)) {
            pinnedCache.parentFile.mkdirs()
            val tmp = File(pinnedCache.parentFile, "${pinnedSha}.part")
            logger.lifecycle("Downloading bundled driver $pinnedUrl")
            URI(pinnedUrl).toURL().openStream().use { ins -> tmp.outputStream().use { ins.copyTo(it) } }
            val got = sha256Of(tmp)
            if (got != pinnedSha) {
                tmp.delete()
                throw GradleException("Bundled driver sha256 mismatch: expected $pinnedSha, got $got")
            }
            tmp.renameTo(pinnedCache)
        }
    }
}

val copyPanvkSo = tasks.register<Copy>("copyPanvkSo") {
    dependsOn(checkPanvkSo)
    from(panvkSoFile)
    into(file("build/generated/panvkJni/arm64-v8a"))
    rename { "libvulkan_panfrost.so" }
}

val checkBundledDriverJson = tasks.register("checkBundledDriverJson") {
    inputs.property("bundledDriverJsonPath", bundledDriverJsonFile.absolutePath)
    outputs.upToDateWhen { bundledDriverJsonFile.exists() }
    doLast {
        if (!bundledDriverJsonFile.exists()) {
            throw GradleException("Bundled driver JSON not found at: ${bundledDriverJsonFile.absolutePath}")
        }
    }
}

val copyBundledDriverJson = tasks.register<Copy>("copyBundledDriverJson") {
    dependsOn(checkBundledDriverJson)
    from(bundledDriverJsonFile)
    into(file("build/generated/panvkAssets"))
}

tasks.named("preBuild") {
    dependsOn(copyPanvkSo)
    dependsOn(copyBundledDriverJson)
    if (dxvmSoProp != null || dxvmDepsDirProp != null) dependsOn(stageDxvm)
}

android {
    namespace = "dev.zenithblue.panvktest"
    compileSdk = 36
    ndkVersion = "29.0.14206865"

    defaultConfig {
        applicationId = "dev.zenithblue.panvktest"
        // -PappIdSuffix=.foo installs a side-by-side copy (own data, own driver).
        providers.gradleProperty("appIdSuffix").orNull?.let { applicationIdSuffix = it }
        minSdk = 29
        targetSdk = 36
        versionCode = 15
        versionName = "1.2.7"

        ndk {
            abiFilters.add("arm64-v8a")
        }
    }

    buildTypes {
        debug {
            isDebuggable = true
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
    }

    externalNativeBuild {
        cmake {
            path = file("src/main/cpp/CMakeLists.txt")
            version = "3.22.1"
        }
    }

    sourceSets.getByName("main") {
        jniLibs.directories.add("build/generated/panvkJni")
        jniLibs.directories.add("build/generated/dxvmJni")
        assets.directories.add("build/generated/panvkAssets")
        assets.directories.add("build/generated/dxvmAssets")
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
            // The DXVM verifier compares packaged .so bytes against
            // the exact build inputs; AGP's stripDebugDebugSymbols
            // would alter them. Keep symbols for the DXVM payload
            // (wrapper + staged helpers) only.
            keepDebugSymbols += "**/libvulkan_wrapper.so"
            keepDebugSymbols += "**/libxcb.so"
            keepDebugSymbols += "**/libXau_so6.so"
            keepDebugSymbols += "**/libdrm.so"
            keepDebugSymbols += "**/libc++_shared.so"
            keepDebugSymbols += "**/libcutils.so"
            keepDebugSymbols += "**/libhardware.so"
        }
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2026.02.01")
    implementation(composeBom)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.13.0")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
}
