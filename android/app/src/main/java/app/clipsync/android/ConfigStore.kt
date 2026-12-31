package app.clipsync.android

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import app.clipsync.android.net.HubConfig
import java.security.KeyStore
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Settings; the token and the E2E key are wrapped with an Android Keystore key. */
class ConfigStore(context: Context) {
    private val defaultName = DeviceName.forWidth(context.resources.configuration.smallestScreenWidthDp)
    private val kind = DeviceName.kindForWidth(context.resources.configuration.smallestScreenWidthDp)
    private val prefs = context.getSharedPreferences("clipsync", Context.MODE_PRIVATE)

    var serviceEnabled: Boolean
        get() = prefs.getBoolean("service", false)
        set(value) = prefs.edit().putBoolean("service", value).apply()

    fun load(): HubConfig? {
        val urls = prefs.getString("urls", null)?.split(Regex("[\\s,]+"))?.filter { it.isNotEmpty() }
        val token = unwrap("token")
        val key = unwrap("e2e_key")
        if (urls.isNullOrEmpty() || token == null || key == null) return null
        return HubConfig(
            urls, token, key,
            deviceId = prefs.getString("device_id", "phone")!!,
            name = prefs.getString("name", defaultName)!!,
            groupId = prefs.getString("group_id", "default")!!,
            kind = kind,
        )
    }

    /**
     * An empty token or key keeps the stored one. A new token, or another group, starts without a
     * device list: the old one belongs to the old settings.
     */
    fun save(urls: String, token: String, key: String, deviceId: String, groupId: String) {
        val edit = prefs.edit()
            .putString("urls", urls.trim())
            .putString("device_id", deviceId.trim().ifEmpty { "phone" })
            .putString("group_id", groupId.trim().ifEmpty { "default" })
        if (token.isNotBlank() || groupId.trim() != field("group_id")) edit.remove(GROUP_LOG)
        if (token.isNotBlank()) edit.putString("token", wrap(token.trim()))
        if (key.isNotBlank()) edit.putString("e2e_key", wrap(key.trim()))
        edit.apply()
    }

    /** The group's device list (public keys and names, no secret) with the token and key it goes with. */
    fun saveGroup(log: String, token: String, key: String) {
        prefs.edit().putString(GROUP_LOG, log).putString("token", wrap(token)).putString("e2e_key", wrap(key)).commit()
    }

    val groupLog: String? get() = prefs.getString(GROUP_LOG, null)

    /** The name in the group's device list; null goes back to "Phone" or "Tablet". */
    fun saveName(name: String?) = prefs.edit().putString("name", name).apply()

    fun field(name: String): String = prefs.getString(name, "") ?: ""

    /** Another secret, wrapped like the token; null deletes it. */
    fun secret(name: String): String? = unwrap(name)

    fun setSecret(name: String, value: String?) {
        val edit = prefs.edit()
        if (value == null) edit.remove(name) else edit.putString(name, wrap(value))
        edit.apply()
    }

    private fun wrappingKey(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        generator.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build(),
        )
        return generator.generateKey()
    }

    private fun wrap(value: String): String {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, wrappingKey())
        val encoder = Base64.getEncoder()
        return encoder.encodeToString(cipher.iv) + ":" + encoder.encodeToString(cipher.doFinal(value.toByteArray()))
    }

    private fun unwrap(name: String): String? = try {
        val (iv, body) = prefs.getString(name, "")!!.split(":").map { Base64.getDecoder().decode(it) }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, wrappingKey(), GCMParameterSpec(128, iv))
        String(cipher.doFinal(body))
    } catch (e: Exception) {
        null
    }

    private companion object {
        const val ALIAS = "clipsync-config"
        const val GROUP_LOG = "group_log"
    }
}
