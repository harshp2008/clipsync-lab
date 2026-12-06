package app.clipsync.android.adb

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

class AdbKeyTest {
    /** A public key written by the real `adb keygen` (platform-tools 34.0.4); throwaway, private half discarded. */
    private val adbKeygenPub: String =
        javaClass.getResourceAsStream("/adb/adb-keygen-throwaway.pub")!!.bufferedReader().readText().trim()

    @Test
    fun ourEncoderReproducesAdbKeygenBytes() {
        val struct = Base64.getDecoder().decode(adbKeygenPub.substringBefore(' '))
        assertEquals(AdbPublicKey.SIZE, struct.size)
        val (n, e) = AdbPublicKey.decodeStruct(struct)
        // n0inv and R^2 mod n are recomputed by our code from the modulus alone.
        assertArrayEquals(struct, AdbPublicKey.encodeStruct(n, e))
    }

    @Test
    fun generatedKeyRoundTripsThroughPkcs8() {
        val key = AdbKey.generate()
        val again = AdbKey.fromPkcs8(key.pkcs8())
        assertEquals(key.adbPublicKey(), again.adbPublicKey())
        assertTrue(key.adbPublicKey().endsWith(" clipsync@phone"))
        assertEquals(key.publicKey.modulus, AdbPublicKey.decodeStruct(Base64.getDecoder().decode(key.adbPublicKey().substringBefore(' '))).first)
    }

    @Test
    fun certificateIsSelfSignedForOurKey() {
        val key = AdbKey.generate()
        val cert = key.certificate
        cert.verify(key.publicKey)
        cert.checkValidity()
        assertEquals(3, cert.version)
        assertEquals(key.publicKey, cert.publicKey)
        assertEquals("CN=clipsync", cert.subjectX500Principal.name)
    }
}
