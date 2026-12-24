package app.clipsync.android

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NetworkHistoryTest {
    @Test
    fun theFirstNetworkIsNoChange() {
        val history = NetworkHistory()
        assertFalse(history.available("wifi 1"))
        assertFalse(history.available("wifi 1"))
    }

    @Test
    fun aReturnedNetworkIsAChangeOnce() {
        val history = NetworkHistory()
        history.available("wifi 1")
        history.lost()
        assertTrue(history.available("wifi 1"))
        assertFalse(history.available("wifi 1"))
    }

    @Test
    fun anotherNetworkIsAChangeWithoutALoss() {
        val history = NetworkHistory()
        history.available("wifi 1")
        assertTrue(history.available("mobile 2"))
    }
}
