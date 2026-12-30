package app.clipsync.android.adb

import java.io.ByteArrayOutputStream
import java.math.BigInteger
import java.security.KeyFactory
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.PrivateKey
import java.security.Signature
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.security.interfaces.RSAPrivateCrtKey
import java.security.interfaces.RSAPublicKey
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.RSAPublicKeySpec
import java.util.Base64
import java.util.Calendar
import java.util.Date
import java.util.TimeZone

/**
 * The app's adb identity: an RSA-2048 key, its adb public-key string (what pairing sends) and a
 * self-signed certificate (what TLS shows). Pure JVM code; storage is in [AdbKeyStore].
 */
class AdbKey private constructor(val privateKey: PrivateKey, val publicKey: RSAPublicKey) {
    val certificate: X509Certificate by lazy { SelfSignedCertificate.create(privateKey, publicKey) }

    /** `<base64 of the adb RSAPublicKey struct> <name>`, as in `~/.android/adbkey.pub`. */
    fun adbPublicKey(name: String = DEFAULT_NAME): String = AdbPublicKey.encode(publicKey) + " " + name

    /** The private key in PKCS#8 form. */
    fun pkcs8(): ByteArray = privateKey.encoded

    companion object {
        const val DEFAULT_NAME = "clipsync@phone"

        fun generate(): AdbKey {
            val pair: KeyPair = KeyPairGenerator.getInstance("RSA").apply { initialize(2048) }.generateKeyPair()
            return AdbKey(pair.private, pair.public as RSAPublicKey)
        }

        fun fromPkcs8(bytes: ByteArray): AdbKey {
            val factory = KeyFactory.getInstance("RSA")
            val private = factory.generatePrivate(PKCS8EncodedKeySpec(bytes)) as RSAPrivateCrtKey
            val public = factory.generatePublic(RSAPublicKeySpec(private.modulus, private.publicExponent)) as RSAPublicKey
            return AdbKey(private, public)
        }
    }
}

/** adb's `RSAPublicKey` struct (android_pubkey.c): 524 bytes, little-endian words. */
object AdbPublicKey {
    private const val WORDS = 64 // 2048 bits
    const val SIZE = 4 + 4 + WORDS * 4 + WORDS * 4 + 4

    /** The public key in adb's base64 format (as in `adbkey.pub`). */
    fun encode(key: RSAPublicKey): String = Base64.getEncoder().encodeToString(encodeStruct(key.modulus, key.publicExponent))

    /** adb's binary RSA public key struct for modulus [n] and exponent [e]. */
    fun encodeStruct(n: BigInteger, e: BigInteger): ByteArray {
        require(n.bitLength() <= WORDS * 32) { "only 2048-bit keys" }
        val r32 = BigInteger.ONE.shiftLeft(32)
        val n0inv = r32.subtract(n.mod(r32).modInverse(r32)).mod(r32) // -1/n mod 2^32
        val rr = BigInteger.ONE.shiftLeft(WORDS * 32 * 2).mod(n)
        val out = ByteArray(SIZE)
        putInt(out, 0, WORDS)
        putInt(out, 4, n0inv.toInt())
        System.arraycopy(Ed25519.toLittleEndian(n, WORDS * 4), 0, out, 8, WORDS * 4)
        System.arraycopy(Ed25519.toLittleEndian(rr, WORDS * 4), 0, out, 8 + WORDS * 4, WORDS * 4)
        putInt(out, 8 + WORDS * 8, e.toInt())
        return out
    }

    /** Modulus and exponent back out of the struct (tests compare with adb's own key files). */
    fun decodeStruct(bytes: ByteArray): Pair<BigInteger, BigInteger> {
        require(bytes.size == SIZE && getInt(bytes, 0) == WORDS) { "not a 2048-bit adb key" }
        val n = Ed25519.fromLittleEndian(bytes.copyOfRange(8, 8 + WORDS * 4))
        val e = BigInteger.valueOf(getInt(bytes, 8 + WORDS * 8).toLong() and 0xffffffffL)
        return n to e
    }

    private fun putInt(b: ByteArray, at: Int, v: Int) {
        for (i in 0 until 4) b[at + i] = (v ushr (8 * i)).toByte()
    }

    private fun getInt(b: ByteArray, at: Int): Int =
        (0 until 4).fold(0) { acc, i -> acc or ((b[at + i].toInt() and 0xff) shl (8 * i)) }
}

/** A minimal DER writer for one self-signed X.509 v3 certificate (no BouncyCastle). */
object SelfSignedCertificate {
    private val SHA256_WITH_RSA = byteArrayOf(0x2a, 0x86.toByte(), 0x48, 0x86.toByte(), 0xf7.toByte(), 0x0d, 0x01, 0x01, 0x0b)
    private val COMMON_NAME = byteArrayOf(0x55, 0x04, 0x03)

    /** A self-signed certificate for the key, for the TLS handshake with adbd. */
    fun create(privateKey: PrivateKey, publicKey: RSAPublicKey, commonName: String = "clipsync"): X509Certificate {
        val algorithm = seq(oid(SHA256_WITH_RSA), byteArrayOf(0x05, 0x00))
        val name = seq(set(seq(oid(COMMON_NAME), tlv(0x0c, commonName.toByteArray()))))
        val notBefore = Calendar.getInstance(TimeZone.getTimeZone("UTC")).apply { set(2020, 0, 1, 0, 0, 0) }.time
        val notAfter = Calendar.getInstance(TimeZone.getTimeZone("UTC")).apply { set(2049, 11, 31, 0, 0, 0) }.time
        val tbs = seq(
            tlv(0xa0, integer(BigInteger.valueOf(2))), // [0] version v3
            integer(BigInteger.ONE),
            algorithm,
            name,
            seq(utcTime(notBefore), utcTime(notAfter)),
            name,
            publicKey.encoded, // SubjectPublicKeyInfo, already DER
        )
        val signature = Signature.getInstance("SHA256withRSA").run {
            initSign(privateKey)
            update(tbs)
            sign()
        }
        val der = seq(tbs, algorithm, tlv(0x03, byteArrayOf(0) + signature))
        return CertificateFactory.getInstance("X.509").generateCertificate(der.inputStream()) as X509Certificate
    }

    private fun utcTime(date: Date): ByteArray {
        val c = Calendar.getInstance(TimeZone.getTimeZone("UTC")).apply { time = date }
        val text = String.format(
            java.util.Locale.ROOT,
            "%02d%02d%02d%02d%02d%02dZ",
            c.get(Calendar.YEAR) % 100, c.get(Calendar.MONTH) + 1, c.get(Calendar.DAY_OF_MONTH),
            c.get(Calendar.HOUR_OF_DAY), c.get(Calendar.MINUTE), c.get(Calendar.SECOND),
        )
        return tlv(0x17, text.toByteArray())
    }

    private fun integer(v: BigInteger) = tlv(0x02, v.toByteArray())
    private fun oid(body: ByteArray) = tlv(0x06, body)
    private fun seq(vararg parts: ByteArray) = tlv(0x30, concat(*parts))
    private fun set(vararg parts: ByteArray) = tlv(0x31, concat(*parts))

    private fun concat(vararg parts: ByteArray): ByteArray = ByteArrayOutputStream().apply { parts.forEach { write(it) } }.toByteArray()

    private fun tlv(tag: Int, body: ByteArray): ByteArray {
        val out = ByteArrayOutputStream()
        out.write(tag)
        val n = body.size
        when {
            n < 0x80 -> out.write(n)
            n < 0x100 -> { out.write(0x81); out.write(n) }
            n < 0x10000 -> { out.write(0x82); out.write(n ushr 8); out.write(n and 0xff) }
            else -> { out.write(0x83); out.write(n ushr 16); out.write((n ushr 8) and 0xff); out.write(n and 0xff) }
        }
        out.write(body)
        return out.toByteArray()
    }
}
