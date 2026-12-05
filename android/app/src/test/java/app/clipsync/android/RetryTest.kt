package app.clipsync.android

import org.junit.Assert.assertEquals
import org.junit.Test

class RetryTest {
    @Test
    fun delaysGrowAndTheLastOneRepeats() {
        val retry = Retry(listOf(1, 3))
        assertEquals(listOf(1000L, 3000L, 3000L), List(3) { retry.nextDelayMs() })
    }

    @Test
    fun resetStartsOver() {
        val retry = Retry()
        val first = retry.nextDelayMs()
        retry.nextDelayMs()
        retry.reset()
        assertEquals(first, retry.nextDelayMs())
    }
}
