package app.clipsync.android.wire

import java.nio.ByteBuffer
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec

/** A bad Fernet key or token: malformed, wrong key or tampered, or not decryptable. */
class FernetException(message: String, cause: Throwable? = null) : Exception(message, cause)

/**
 * Fernet, byte compatible with Python's `cryptography.fernet` as meshcore uses it
 * (no TTL check). Token = base64url(0x80 | time u64 BE | iv 16 | AES-128-CBC | HMAC-SHA256 32).
 */
class Fernet(keyBase64: String) {
    private val signingKey: SecretKeySpec
    private val encryptionKey: SecretKeySpec

    init {
        val raw = try {
            Base64.getUrlDecoder().decode(keyBase64.trim())
        } catch (e: IllegalArgumentException) {
            throw FernetException("key is not url-safe base64", e)
        }
        if (raw.size != 32) throw FernetException("key must decode to 32 bytes")
        signingKey = SecretKeySpec(raw, 0, 16, "HmacSHA256")
        encryptionKey = SecretKeySpec(raw, 16, 16, "AES")
    }

    /** Encrypt into a Fernet token (random IV, current time). */
    fun encrypt(plaintext: ByteArray): ByteArray {
        val iv = ByteArray(16).also { SecureRandom().nextBytes(it) }
        return encrypt(plaintext, System.currentTimeMillis() / 1000, iv)
    }

    /** Fixed time and IV: for the test vectors only. */
    internal fun encrypt(plaintext: ByteArray, timestampSeconds: Long, iv: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/CBC/PKCS5Padding")
        cipher.init(Cipher.ENCRYPT_MODE, encryptionKey, IvParameterSpec(iv))
        val body = cipher.doFinal(plaintext)
        val signed = ByteBuffer.allocate(HEADER + body.size)
            .put(VERSION).putLong(timestampSeconds).put(iv).put(body).array()
        return Base64.getUrlEncoder().encode(signed + hmac(signed, signed.size))
    }

    /** Check and decrypt a Fernet token. */
    fun decrypt(token: ByteArray): ByteArray {
        val raw = try {
            Base64.getUrlDecoder().decode(token)
        } catch (e: IllegalArgumentException) {
            throw FernetException("token is not url-safe base64", e)
        }
        val signedLength = raw.size - MAC
        if (signedLength < HEADER + 16 || raw[0] != VERSION) throw FernetException("not a Fernet token")
        val expected = hmac(raw, signedLength)
        if (!MessageDigest.isEqual(expected, raw.copyOfRange(signedLength, raw.size))) {
            throw FernetException("wrong key or tampered token")
        }
        return try {
            val cipher = Cipher.getInstance("AES/CBC/PKCS5Padding")
            cipher.init(Cipher.DECRYPT_MODE, encryptionKey, IvParameterSpec(raw, 9, 16))
            cipher.doFinal(raw, HEADER, signedLength - HEADER)
        } catch (e: java.security.GeneralSecurityException) {
            throw FernetException("decryption failed", e)
        }
    }

    private fun hmac(data: ByteArray, length: Int): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(signingKey)
        mac.update(data, 0, length)
        return mac.doFinal()
    }

    private companion object {
        const val VERSION: Byte = 0x80.toByte()
        const val HEADER = 1 + 8 + 16
        const val MAC = 32
    }
}
