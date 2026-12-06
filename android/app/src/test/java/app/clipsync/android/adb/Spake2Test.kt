package app.clipsync.android.adb

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.math.BigInteger
import java.security.MessageDigest
import java.security.SecureRandom

class Spake2Test {
    private fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }

    /** BoringSSL's genpoint(): sha256 of the seed, then sha256 again until the bytes decode. */
    private fun genpoint(seed: String): Ed25519.Point {
        var v = MessageDigest.getInstance("SHA-256").digest(seed.toByteArray())
        while (true) {
            Ed25519.decode(v)?.let { return it }
            v = MessageDigest.getInstance("SHA-256").digest(v)
        }
    }

    @Test
    fun baseEncodesAsTheStandardEd25519Base() {
        assertEquals("5866666666666666666666666666666666666666666666666666666666666666", hex(Ed25519.encode(Ed25519.BASE)))
    }

    @Test
    fun orderTimesBaseIsIdentity() {
        val identity = Ed25519.encode(Ed25519.multiplyBase(Ed25519.L))
        assertEquals("01" + "00".repeat(31), hex(identity))
    }

    @Test
    fun mAndNMatchBoringSslSeedsAndTables() {
        // Seeds and the first table entries come from boringssl crypto/curve25519/spake25519.cc.
        assertEquals(hex(Ed25519.encode(Ed25519.M)), hex(Ed25519.encode(genpoint("edwards25519 point generation seed (M)"))))
        assertEquals(hex(Ed25519.encode(Ed25519.N)), hex(Ed25519.encode(genpoint("edwards25519 point generation seed (N)"))))
        // Table entry 1 of kSpakeMSmallPrecomp starts with x = c8a663c5... (little-endian).
        val (mx, _) = Ed25519.coordinates(Ed25519.M)
        assertEquals("c8a663c597f1ee40ab6242ee256f326c752ca7d3bd323b1e119cbd04a9786f45", hex(Ed25519.toLittleEndian(mx, 32)))
        val (nx, _) = Ed25519.coordinates(Ed25519.N)
        assertEquals("201bc5b343177110441e73b3ae3fbf9ff544c8138fd101c28a1a6dea4d005d6e", hex(Ed25519.toLittleEndian(nx, 32)))
    }

    @Test
    fun mHasASmallOrderPartSoTheExactPasswordScalarMatters() {
        // l*M is not the identity: M is not in the prime-order subgroup (why BoringSSL's hack exists).
        assertFalse(hex(Ed25519.encode(Ed25519.multiply(Ed25519.M, Ed25519.L))) == "01" + "00".repeat(31))
        assertEquals("01" + "00".repeat(31), hex(Ed25519.encode(Ed25519.multiply(Ed25519.M, Ed25519.L.shiftLeft(3)))))
    }

    @Test
    fun passwordScalarIsAMultipleOfEightAndCongruentModL() {
        val random = SecureRandom()
        repeat(50) {
            val hash = ByteArray(64).also { random.nextBytes(it) }
            val s = Spake2.passwordScalarOf(hash)
            assertEquals(BigInteger.ZERO, s.mod(BigInteger.valueOf(8)))
            assertEquals(Ed25519.fromLittleEndian(hash).mod(Ed25519.L), s.mod(Ed25519.L))
            assertTrue(s < Ed25519.L.shiftLeft(3))
        }
    }

    @Test
    fun aliceAndBobAgreeOnTheKey() {
        val alice = Spake2(Spake2.Role.ALICE, PairingProtocol.CLIENT_NAME, PairingProtocol.SERVER_NAME)
        val bob = Spake2(Spake2.Role.BOB, PairingProtocol.SERVER_NAME, PairingProtocol.CLIENT_NAME)
        val pw = "123456".toByteArray() + ByteArray(64) { it.toByte() }
        val a = alice.generateMessage(pw)
        val b = bob.generateMessage(pw)
        val ka = alice.processMessage(b)
        val kb = bob.processMessage(a)
        assertEquals(64, ka.size)
        assertArrayEquals(ka, kb)
    }

    @Test
    fun aWrongPasswordGivesDifferentKeys() {
        val alice = Spake2(Spake2.Role.ALICE, PairingProtocol.CLIENT_NAME, PairingProtocol.SERVER_NAME)
        val bob = Spake2(Spake2.Role.BOB, PairingProtocol.SERVER_NAME, PairingProtocol.CLIENT_NAME)
        val a = alice.generateMessage("123456".toByteArray())
        val b = bob.generateMessage("123457".toByteArray())
        assertFalse(alice.processMessage(b).contentEquals(bob.processMessage(a)))
    }

    @Test
    fun decodeRejectsNonPoints() {
        // y = 2 has no x on the curve.
        val bytes = ByteArray(32).also { it[0] = 2 }
        assertNull(Ed25519.decode(bytes))
    }

    @Test
    fun hkdfMatchesRfc5869CaseThreeShape() {
        // RFC 5869 test case 3: zero-length salt and info, IKM = 22 x 0x0b.
        val okm = PairingProtocol.hkdfSha256(ByteArray(22) { 0x0b }, ByteArray(0), 32)
        assertEquals("8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d", hex(okm))
    }
}
