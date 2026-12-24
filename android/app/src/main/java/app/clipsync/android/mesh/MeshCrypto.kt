package app.clipsync.android.mesh

import java.security.GeneralSecurityException
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyAgreement
import javax.crypto.Mac
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.PBEKeySpec
import javax.crypto.spec.SecretKeySpec

/** A message or key of the join or device-list protocol that is not valid. Safe to show. */
class MeshException(message: String, cause: Throwable? = null) : Exception(message, cause)

/**
 * The same primitives as Python's meshcore/crypto.py, from the platform's own providers: P-256
 * ECDH and ECDSA, HKDF-SHA256, PBKDF2, HMAC and AES-256-GCM. P-256 because Android has X25519
 * key agreement only from API 33. Checked against tests/vectors/meshcore_join_v1.json.
 */
object MeshCrypto {
    private const val GCM_NONCE = 12
    private const val MAX_KEY_CHARS = 200
    private val SEAL_INFO = "meshcore-seal-1".toByteArray()

    fun b64(raw: ByteArray): String = Base64.getEncoder().encodeToString(raw)

    fun unb64(text: String): ByteArray = try {
        Base64.getDecoder().decode(text)
    } catch (e: IllegalArgumentException) {
        throw MeshException("invalid base64", e)
    }

    fun sha256(data: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(data)

    fun hex(raw: ByteArray): String = raw.joinToString("") { "%02x".format(it) }

    fun randomHex(bytes: Int): String = hex(ByteArray(bytes).also(SecureRandom()::nextBytes))

    fun hmac(key: ByteArray, data: ByteArray): ByteArray =
        Mac.getInstance("HmacSHA256").run { init(SecretKeySpec(key, "HmacSHA256")); doFinal(data) }

    /** 32 bytes of HKDF-SHA256 (RFC 5869). */
    fun hkdf(secret: ByteArray, salt: ByteArray, info: ByteArray): ByteArray =
        hmac(hmac(salt, secret), info + 1.toByte())

    /** [code] is ASCII (the code alphabet), so the provider's character encoding does not matter. */
    fun pbkdf2(code: String, salt: ByteArray, rounds: Int): ByteArray {
        val spec = PBEKeySpec(code.toCharArray(), salt, rounds, 256)
        return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded
    }

    fun seal(key: ByteArray, plain: ByteArray, aad: ByteArray): String {
        val nonce = ByteArray(GCM_NONCE).also(SecureRandom()::nextBytes)
        return b64(nonce + gcm(Cipher.ENCRYPT_MODE, key, nonce, aad).doFinal(plain))
    }

    fun open(key: ByteArray, box: String, aad: ByteArray): ByteArray = try {
        val raw = unb64(box)
        if (raw.size <= GCM_NONCE) throw MeshException("sealed box does not open")
        gcm(Cipher.DECRYPT_MODE, key, raw.copyOf(GCM_NONCE), aad).doFinal(raw, GCM_NONCE, raw.size - GCM_NONCE)
    } catch (e: GeneralSecurityException) {
        throw MeshException("sealed box does not open", e)
    }

    private fun gcm(mode: Int, key: ByteArray, nonce: ByteArray, aad: ByteArray): Cipher =
        Cipher.getInstance("AES/GCM/NoPadding").apply {
            init(mode, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
            updateAAD(aad)
        }

    /** Opens what a device sealed to [own]'s public key (Python's `seal_for`). */
    fun unseal(own: MeshKey, oncePublic: String, box: String, aad: ByteArray): ByteArray {
        val salt = sha256("$oncePublic.${own.public}".toByteArray())
        return open(hkdf(own.exchange(oncePublic), salt, SEAL_INFO), box, aad)
    }

    /** A P-256 public key from base64 SubjectPublicKeyInfo. */
    fun publicKey(text: String): PublicKey {
        if (text.length > MAX_KEY_CHARS) throw MeshException("invalid public key")
        val key = try {
            KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(unb64(text)))
        } catch (e: GeneralSecurityException) {
            throw MeshException("invalid public key", e)
        }
        if ((key as? ECPublicKey)?.params?.order != P256_ORDER) throw MeshException("not a P-256 key")
        return key
    }

    fun verify(public: String, signature: String, data: ByteArray): Boolean = try {
        Signature.getInstance("SHA256withECDSA").run {
            initVerify(publicKey(public))
            update(data)
            verify(unb64(signature))
        }
    } catch (e: MeshException) {
        false
    } catch (e: GeneralSecurityException) {
        false
    }

    fun same(a: String, b: String): Boolean = MessageDigest.isEqual(a.toByteArray(), b.toByteArray())

    private val P256_ORDER =
        java.math.BigInteger("ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551", 16)
}

/** A P-256 key pair: for one join, or one of this device's two long-term keys. */
class MeshKey private constructor(private val private: PrivateKey, val public: String) {
    override fun toString() = "MeshKey(...)"

    fun exchange(peerPublic: String): ByteArray = try {
        KeyAgreement.getInstance("ECDH").run {
            init(private)
            doPhase(MeshCrypto.publicKey(peerPublic), true)
            generateSecret()
        }
    } catch (e: GeneralSecurityException) {
        throw MeshException("invalid public key", e)
    }

    fun sign(data: ByteArray): String = MeshCrypto.b64(
        Signature.getInstance("SHA256withECDSA").run { initSign(private); update(data); sign() },
    )

    /** For the wrapped store of ConfigStore only: "private.public", both base64. */
    fun dump(): String = MeshCrypto.b64(private.encoded) + "." + public

    companion object {
        fun generate(): MeshKey {
            val pair = KeyPairGenerator.getInstance("EC")
                .apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
            return MeshKey(pair.private, MeshCrypto.b64(pair.public.encoded))
        }

        fun load(dumped: String): MeshKey = try {
            val (private, public) = dumped.split(".", limit = 2)
            MeshCrypto.publicKey(public)
            MeshKey(
                KeyFactory.getInstance("EC").generatePrivate(PKCS8EncodedKeySpec(MeshCrypto.unb64(private))),
                public,
            )
        } catch (e: IndexOutOfBoundsException) {
            throw MeshException("invalid stored key", e)
        } catch (e: GeneralSecurityException) {
            throw MeshException("invalid stored key", e)
        }
    }
}

/** This device's long-term keys: [sign] proves who it is, [box] lets others send it a new group key. */
class MeshIdentity(val sign: MeshKey, val box: MeshKey) {
    override fun toString() = "MeshIdentity(...)"
}
