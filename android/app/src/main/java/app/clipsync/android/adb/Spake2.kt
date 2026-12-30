package app.clipsync.android.adb

import java.math.BigInteger
import java.security.MessageDigest
import java.security.SecureRandom

/**
 * SPAKE2 over edwards25519, byte-compatible with BoringSSL's `SPAKE2_*` (`spake25519.cc`), which
 * is what adb's Wireless-debugging pairing uses. Re-implemented from the algorithm, not copied:
 * no native code, so no per-ABI library in the APK.
 *
 * Checked by tests: the M and N points rebuilt from BoringSSL's seeds equal the first entries of
 * its precomputed tables, and a pairing server made of this code pairs with the real `adb pair`.
 *
 * Not constant-time (BigInteger). It runs once, at pairing, inside our own process.
 */
class Spake2(
    private val role: Role,
    private val myName: ByteArray,
    private val theirName: ByteArray,
    private val random: SecureRandom = SecureRandom(),
) {
    enum class Role { ALICE, BOB }

    private var privateKey: BigInteger? = null
    private var passwordScalar: BigInteger? = null
    private var passwordHash: ByteArray? = null
    private var myMessage: ByteArray? = null

    /** Our 32-byte message: P* = x·B + w·(M for alice, N for bob), x a multiple of 8. */
    fun generateMessage(password: ByteArray): ByteArray {
        check(myMessage == null) { "message already generated" }
        val seed = ByteArray(64).also { random.nextBytes(it) }
        // x25519_sc_reduce then left_shift_3: 8 * (r mod l).
        val x = Ed25519.fromLittleEndian(seed).mod(Ed25519.L).shiftLeft(3)
        val hash = sha512(password)
        val w = passwordScalarOf(hash)
        val mask = Ed25519.multiply(if (role == Role.ALICE) Ed25519.M else Ed25519.N, w)
        val message = Ed25519.encode(Ed25519.add(Ed25519.multiplyBase(x), mask))
        privateKey = x
        passwordScalar = w
        passwordHash = hash
        myMessage = message
        return message.copyOf()
    }

    /** The 64-byte shared key, or an exception if the peer's message is not a point. */
    fun processMessage(theirMessage: ByteArray): ByteArray {
        val x = checkNotNull(privateKey) { "generateMessage first" }
        require(theirMessage.size == 32) { "SPAKE2 message must be 32 bytes" }
        val qStar = Ed25519.decode(theirMessage) ?: throw IllegalArgumentException("peer message is not a point")
        val peersMask = Ed25519.multiply(if (role == Role.ALICE) Ed25519.N else Ed25519.M, passwordScalar!!)
        val q = Ed25519.add(qStar, Ed25519.negate(peersMask))
        val shared = Ed25519.encode(Ed25519.multiply(q, x))
        val digest = MessageDigest.getInstance("SHA-512")
        val mine = myMessage!!
        if (role == Role.ALICE) {
            digest.updateWithLength(myName)
            digest.updateWithLength(theirName)
            digest.updateWithLength(mine)
            digest.updateWithLength(theirMessage)
        } else {
            digest.updateWithLength(theirName)
            digest.updateWithLength(myName)
            digest.updateWithLength(theirMessage)
            digest.updateWithLength(mine)
        }
        digest.updateWithLength(shared)
        digest.updateWithLength(passwordHash!!)
        privateKey = null
        return digest.digest()
    }

    companion object {
        /**
         * BoringSSL reduces the password hash mod l and then (the "password scalar hack") adds
         * l, 2l and 4l as needed so the scalar is a multiple of 8. M and N have a small-order
         * part, so the exact integer matters, not only its value mod l.
         */
        fun passwordScalarOf(passwordHash: ByteArray): BigInteger {
            var s = Ed25519.fromLittleEndian(passwordHash).mod(Ed25519.L)
            if (s.testBit(0)) s = s.add(Ed25519.L)
            if (s.testBit(1)) s = s.add(Ed25519.L.shiftLeft(1))
            if (s.testBit(2)) s = s.add(Ed25519.L.shiftLeft(2))
            return s
        }

        private fun sha512(data: ByteArray): ByteArray = MessageDigest.getInstance("SHA-512").digest(data)

        private fun MessageDigest.updateWithLength(data: ByteArray) {
            val length = ByteArray(8)
            var n = data.size.toLong()
            for (i in 0 until 8) {
                length[i] = (n and 0xff).toByte()
                n = n ushr 8
            }
            update(length)
            update(data)
        }
    }
}

/** Minimal edwards25519 group arithmetic (extended coordinates) for [Spake2]. */
object Ed25519 {
    val P: BigInteger = BigInteger.ONE.shiftLeft(255).subtract(BigInteger.valueOf(19))
    val L: BigInteger = BigInteger.ONE.shiftLeft(252).add(BigInteger("27742317777372353535851937790883648493"))
    private val D: BigInteger = BigInteger.valueOf(-121665).multiply(BigInteger.valueOf(121666).modInverse(P)).mod(P)
    private val D2: BigInteger = D.shiftLeft(1).mod(P)
    private val SQRT_M1: BigInteger = BigInteger.valueOf(2).modPow(P.subtract(BigInteger.ONE).shiftRight(2), P)
    private val TWO = BigInteger.valueOf(2)

    /** (X, Y, Z, T) with x = X/Z, y = Y/Z, x*y = T/Z. */
    class Point(val x: BigInteger, val y: BigInteger, val z: BigInteger, val t: BigInteger)

    private val IDENTITY = Point(BigInteger.ZERO, BigInteger.ONE, BigInteger.ONE, BigInteger.ZERO)

    val BASE: Point = run {
        val y = BigInteger.valueOf(4).multiply(BigInteger.valueOf(5).modInverse(P)).mod(P)
        val x = recoverX(y, 0)!!
        affine(x, y)
    }

    /** BoringSSL's M and N (first entries of kSpakeMSmallPrecomp / kSpakeNSmallPrecomp). */
    val M: Point = decode(hex("5ada7e4bf6ddd9adb6626d32131c6b5c51a1e347a3478f53cfcf441b88eed12e"))!!
    val N: Point = decode(hex("10e3df0ae37d8e7a99b5fe74b44672103dbddcbd06af680d71329a11693bc778"))!!

    /** A point from affine coordinates. */
    fun affine(x: BigInteger, y: BigInteger) = Point(x, y, BigInteger.ONE, x.multiply(y).mod(P))

    /** Point addition. */
    fun add(a: Point, b: Point): Point {
        val aa = a.y.subtract(a.x).multiply(b.y.subtract(b.x)).mod(P)
        val bb = a.y.add(a.x).multiply(b.y.add(b.x)).mod(P)
        val cc = a.t.multiply(D2).multiply(b.t).mod(P)
        val dd = a.z.multiply(TWO).multiply(b.z).mod(P)
        val e = bb.subtract(aa)
        val f = dd.subtract(cc)
        val g = dd.add(cc)
        val h = bb.add(aa)
        return Point(e.multiply(f).mod(P), g.multiply(h).mod(P), f.multiply(g).mod(P), e.multiply(h).mod(P))
    }

    /** The point's negation. */
    fun negate(a: Point) = Point(P.subtract(a.x).mod(P), a.y, a.z, P.subtract(a.t).mod(P))

    /** Scalar multiplication. */
    fun multiply(point: Point, scalar: BigInteger): Point {
        require(scalar.signum() >= 0)
        var result = IDENTITY
        for (i in scalar.bitLength() - 1 downTo 0) {
            result = add(result, result)
            if (scalar.testBit(i)) result = add(result, point)
        }
        return result
    }

    /** Scalar multiplication of the base point. */
    fun multiplyBase(scalar: BigInteger) = multiply(BASE, scalar)

    /** The point's 32-byte compressed encoding. */
    fun encode(point: Point): ByteArray {
        val zi = point.z.modInverse(P)
        val x = point.x.multiply(zi).mod(P)
        val y = point.y.multiply(zi).mod(P)
        val out = toLittleEndian(y, 32)
        if (x.testBit(0)) out[31] = (out[31].toInt() or 0x80).toByte()
        return out
    }

    /** Standard decoding; null if the bytes are not a curve point. */
    fun decode(bytes: ByteArray): Point? {
        if (bytes.size != 32) return null
        val sign = (bytes[31].toInt() ushr 7) and 1
        val copy = bytes.copyOf().also { it[31] = (it[31].toInt() and 0x7f).toByte() }
        val y = fromLittleEndian(copy)
        if (y >= P) return null
        val x = recoverX(y, sign) ?: return null
        return affine(x, y)
    }

    /** Affine x and y of a point, for tests. */
    fun coordinates(point: Point): Pair<BigInteger, BigInteger> {
        val zi = point.z.modInverse(P)
        return point.x.multiply(zi).mod(P) to point.y.multiply(zi).mod(P)
    }

    private fun recoverX(y: BigInteger, sign: Int): BigInteger? {
        val yy = y.multiply(y).mod(P)
        val u = yy.subtract(BigInteger.ONE).mod(P)
        val v = D.multiply(yy).add(BigInteger.ONE).mod(P)
        val xx = u.multiply(v.modInverse(P)).mod(P)
        var x = xx.modPow(P.add(BigInteger.valueOf(3)).shiftRight(3), P)
        if (x.multiply(x).subtract(xx).mod(P).signum() != 0) x = x.multiply(SQRT_M1).mod(P)
        if (x.multiply(x).subtract(xx).mod(P).signum() != 0) return null
        if (x.signum() == 0 && sign == 1) return null
        if (x.testBit(0) != (sign == 1)) x = P.subtract(x)
        return x
    }

    /** An unsigned number from little-endian bytes. */
    fun fromLittleEndian(bytes: ByteArray): BigInteger = BigInteger(1, bytes.reversedArray())

    /** [value] as [size] little-endian bytes. */
    fun toLittleEndian(value: BigInteger, size: Int): ByteArray {
        val big = value.toByteArray() // big-endian, maybe with a leading 0
        val out = ByteArray(size)
        for (i in big.indices) {
            val pos = big.size - 1 - i
            if (pos < size) out[pos] = big[i]
        }
        return out
    }

    private fun hex(s: String) = ByteArray(s.length / 2) { s.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
}
