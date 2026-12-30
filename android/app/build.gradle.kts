plugins {
    id("com.android.application")
    // Compose is used for the helper (its setting, set-up wizard and diagnostics) and the Tailscale screen.
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "app.clipsync.android"
    // 37.1: what Compose 1.13 (Material 3 1.5.0) asks for. targetSdk stays 34, so the app behaves as before.
    compileSdk {
        version = release(37) { minorApiLevel = 1 }
    }
    buildToolsVersion = "36.0.0"

    defaultConfig {
        applicationId = "app.clipsync.android"
        minSdk = 29
        // 34 on purpose: see docs/research/android-seamless-clipboard.md (fallback path).
        targetSdk = 34
        versionCode = 1
        versionName = "0.0.1-spike"
    }

    signingConfigs {
        getByName("debug") {
            // Always the laptop's own debug key. The spike built with ANDROID_USER_HOME in
            // a sandbox, so its APK got a throwaway key that was then deleted, and no later
            // build could `adb install -r` over it (2026-12-05 record). Pinning the path
            // keeps every debug build on one key, so updates keep the app's settings.
            val home = file(System.getProperty("user.home") + "/.android/debug.keystore")
            if (home.isFile) storeFile = home
        }
    }

    buildFeatures {
        aidl = true
        buildConfig = true
        compose = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    sourceSets {
        // One copy of the wire vectors, shared with the Python tests.
        getByName("test").resources.directories.add("../../tests/vectors")
    }

    testOptions {
        unitTests.all {
            // Conscrypt's server socket (pairing tests) reflects into java.net on JDK 17+.
            it.jvmArgs("--add-opens", "java.base/java.net=ALL-UNNAMED")
            it.testLogging { events("passed", "skipped", "failed") }
        }
    }
}

dependencies {
    implementation("androidx.annotation:annotation:1.8.1")
    implementation("dev.rikka.shizuku:api:13.1.5")
    implementation("dev.rikka.shizuku:provider:13.1.5")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.google.code.gson:gson:2.11.0")
    implementation(platform("androidx.compose:compose-bom:2026.12.00"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.activity:activity-compose:1.10.1")
    // Custom Tab for the Tailscale sign-in page.
    implementation("androidx.browser:browser:1.8.0")
    // The embedded Tailscale node: build it first with scripts/build_tsbridge.sh.
    implementation(files("libs/tsbridge.aar"))
    testImplementation("junit:junit:4.13.2")
    // Test-only: TLS keying-material export on the laptop JVM for the pairing tests.
    // On the phone the public android.net.ssl.SSLSockets API does it (no Conscrypt in the APK).
    testImplementation("org.conscrypt:conscrypt-openjdk-uber:2.5.2")
}
