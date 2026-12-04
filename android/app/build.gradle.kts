plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "app.clipsync.android"
    compileSdk = 36
    buildToolsVersion = "35.0.0"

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
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }

    sourceSets {
        // One copy of the wire vectors, shared with the Python tests.
        getByName("test").resources.srcDir("../../tests/vectors")
    }

    testOptions {
        unitTests.all {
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
    testImplementation("junit:junit:4.13.2")
}
