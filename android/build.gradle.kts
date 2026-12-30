// AGP 9 (Kotlin is built in) and Gradle 9, because the stable Material 3 Expressive library (material3 1.5.0)
// needs AGP 9.1 or newer. Kotlin and the Compose compiler plugin must be the same version.
buildscript {
    dependencies { classpath("org.jetbrains.kotlin:kotlin-gradle-plugin:2.2.21") }
}
plugins {
    id("com.android.application") version "9.3.3" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.2.21" apply false
}
