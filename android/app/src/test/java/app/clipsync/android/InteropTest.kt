package app.clipsync.android

import app.clipsync.android.net.HubClient
import app.clipsync.android.net.HubConfig
import app.clipsync.android.net.OneShot
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.SyncState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * Talks to a real Python hub and daemon. Skipped unless scripts/android_interop_check.py
 * started them and passed the (throwaway) settings in the environment.
 */
class InteropTest {
    @Test
    fun talksToThePythonDaemonThroughThePythonHub() {
        val url = System.getenv("CLIPSYNC_INTEROP_URL")
        assumeTrue("no Python hub running", url != null)
        val config = HubConfig(
            listOf(url!!),
            System.getenv("CLIPSYNC_INTEROP_TOKEN")!!,
            System.getenv("CLIPSYNC_INTEROP_KEY")!!,
            deviceId = "phone", name = "Phone", groupId = "family-a",
        )

        // Tile paths.
        assertEquals("from python नमस्ते", OneShot.fetch(config)?.text)
        assertTrue(OneShot.send(config, ClipPayload.text("from kotlin tile 📋")))

        // Long-lived connection, as the foreground service uses it.
        val received = LinkedBlockingQueue<ClipPayload>()
        val client = HubClient(config, SyncState("phone", Fernet(config.e2eKey)), { received.offer(it) })
        try {
            client.start()
            awaitText(received, "ack tile")
            assertTrue(client.publish(ClipPayload.text("from kotlin service")))
            awaitText(received, "ack service")
            val image = ByteArray(2_000_000) { (it * 31).toByte() }
            assertTrue(client.publish(ClipPayload.image(image, "image/png")))
            awaitText(received, "ack image")
        } finally {
            client.close()
        }

        assertNull(OneShot.fetch(config.copy(token = "wrong"), timeoutMs = 1500))
    }

    private fun awaitText(queue: LinkedBlockingQueue<ClipPayload>, expected: String) {
        val deadline = System.currentTimeMillis() + 15_000
        while (System.currentTimeMillis() < deadline) {
            if (queue.poll(500, TimeUnit.MILLISECONDS)?.text == expected) return
        }
        throw AssertionError("did not receive: $expected")
    }
}
