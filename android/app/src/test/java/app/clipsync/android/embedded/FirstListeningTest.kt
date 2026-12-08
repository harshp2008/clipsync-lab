package app.clipsync.android.embedded

import app.clipsync.android.adb.AdbException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class FirstListeningTest {
    private fun fail(reason: AdbException.Reason): Nothing = throw AdbException(reason, "test")

    @Test
    fun aStalePortIsSkipped() {
        val tried = mutableListOf<Int>()
        val got = firstListening(listOf(1, 2, 3)) { tried += it; if (it == 1) fail(AdbException.Reason.NOT_LISTENING) else it }
        assertEquals(2, got)
        assertEquals(listOf(1, 2), tried)
    }

    @Test
    fun otherFailuresAndAllStaleAreReported() {
        val auth = assertThrows(AdbException::class.java) { firstListening(listOf(1, 2)) { fail(AdbException.Reason.NOT_AUTHORIZED) } }
        assertEquals(AdbException.Reason.NOT_AUTHORIZED, auth.reason)
        val none = assertThrows(AdbException::class.java) { firstListening(listOf(1, 2)) { fail(AdbException.Reason.NOT_LISTENING) } }
        assertEquals(AdbException.Reason.NOT_LISTENING, none.reason)
    }
}
