package app.clipsync.android.embedded

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import app.clipsync.android.adb.AdbKey
import java.security.KeyStore
import java.text.SimpleDateFormat
import java.util.Base64
import java.util.Date
import java.util.Locale
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Embedded-helper settings and the adb key. The adb private key (PKCS#8) is stored encrypted
 * with AES-256-GCM under an AndroidKeyStore key, like the token and E2E key in ConfigStore.
 */
class HelperStore(context: Context) {
    private val prefs = context.getSharedPreferences("helper", Context.MODE_PRIVATE)
    private val mode = HelperMode(prefs, context.getSharedPreferences("clipsync", Context.MODE_PRIVATE)) {
        runCatching { context.packageManager.getPackageInfo(SHIZUKU_APP, 0) }.isSuccess
    }

    /** "Use the old Shizuku app instead". Only the user changes it: see [HelperMode]. */
    var useShizuku: Boolean
        get() = mode.useShizuku
        set(value) {
            mode.useShizuku = value
        }

    /** At process start, before anything can save settings. */
    fun decideMode() = mode.decide()

    var setupDone: Boolean
        get() = prefs.getBoolean("setup_done", false)
        set(value) = prefs.edit().putBoolean("setup_done", value).apply()

    /** Furthest wizard step reached (ordinal). Only a hint: requirements are re-checked live. */
    var wizardStep: Int
        get() = prefs.getInt("wizard_step", 0)
        set(value) = prefs.edit().putInt("wizard_step", value).apply()

    var paired: Boolean
        get() = prefs.getBoolean("paired", false)
        set(value) = prefs.edit().putBoolean("paired", value).apply()

    var lastAdbConnect: Long
        get() = prefs.getLong("last_adb", 0)
        set(value) = prefs.edit().putLong("last_adb", value).apply()

    /** adb_allowed_connection_time as last read through adb; -1 = never read, -2 = Android default. */
    var authTimeoutMs: Long
        get() = prefs.getLong("auth_timeout", -1)
        set(value) = prefs.edit().putLong("auth_timeout", value).apply()

    var lastGrantOk: Boolean?
        get() = if (prefs.contains("grant_ok")) prefs.getBoolean("grant_ok", false) else null
        set(value) = prefs.edit().apply { if (value == null) remove("grant_ok") else putBoolean("grant_ok", value) }.apply()

    /** The adb identity, created on first use. */
    fun adbKey(): AdbKey {
        prefs.getString("adb_key", null)?.let { stored ->
            runCatching { return AdbKey.fromPkcs8(unwrap(stored)) }
        }
        val key = AdbKey.generate()
        prefs.edit().putString("adb_key", wrap(key.pkcs8())).putBoolean("paired", false).apply()
        return key
    }

    fun hasAdbKey(): Boolean = prefs.contains("adb_key")

    // --- history for the diagnostics screen (content-free lines only) ---

    fun addHistory(line: String) = append("history", line, 60)
    fun addError(line: String) = append("errors", line, 20)
    fun history(): List<Diagnostics.Event> = read("history")
    fun errors(): List<Diagnostics.Event> = read("errors")

    private fun append(name: String, line: String, keep: Int) {
        val time = SimpleDateFormat("MM-dd HH:mm:ss", Locale.ROOT).format(Date())
        val lines = (prefs.getString(name, "").orEmpty().split('\n').filter { it.isNotBlank() } + "$time\t${line.replace('\n', ' ')}").takeLast(keep)
        prefs.edit().putString(name, lines.joinToString("\n")).apply()
    }

    private fun read(name: String): List<Diagnostics.Event> =
        prefs.getString(name, "").orEmpty().split('\n').filter { '\t' in it }.map {
            Diagnostics.Event(it.substringBefore('\t'), it.substringAfter('\t'))
        }

    private fun wrappingKey(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }

    private fun wrap(value: ByteArray): String {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, wrappingKey())
        val e = Base64.getEncoder()
        return e.encodeToString(cipher.iv) + ":" + e.encodeToString(cipher.doFinal(value))
    }

    private fun unwrap(stored: String): ByteArray {
        val (iv, body) = stored.split(":").map { Base64.getDecoder().decode(it) }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, wrappingKey(), GCMParameterSpec(128, iv))
        return cipher.doFinal(body)
    }

    private companion object {
        const val ALIAS = "clipsync-adb-key"
        const val SHIZUKU_APP = "moe.shizuku.privileged.api" // also under <queries> in the manifest
    }
}
