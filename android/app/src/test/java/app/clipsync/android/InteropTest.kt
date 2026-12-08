package app.clipsync.android

import app.clipsync.android.net.HubClient
import app.clipsync.android.net.HubConfig
import app.clipsync.android.net.OneShot
import app.clipsync.android.wire.ClipPayload
import app.clipsync.android.wire.Fernet
import app.clipsync.android.wire.SyncState
import app.clipsync.android.clip.ImageSniffer
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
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
        var service: HubClient? = null
        val client = HubClient(
            config,
            SyncState("phone", Fernet(config.e2eKey)),
            { clip ->
                clip.payload?.let { received.offer(it) }
                service?.ack(clip.version) // as the service does once it is on the clipboard
            },
            acks = true,
        )
        service = client
        try {
            client.start()
            awaitText(received, "ack tile")
            assertTrue(client.publish(ClipPayload.text("from kotlin service")))
            awaitText(received, "ack service")
            // Images both ways: a real ~2 MB PNG to the laptop, a real PNG back.
            val phoneImage = File(System.getenv("CLIPSYNC_INTEROP_PHONE_IMAGE")!!).readBytes()
            val laptopImage = File(System.getenv("CLIPSYNC_INTEROP_LAPTOP_IMAGE")!!).readBytes()
            assertEquals("image/png", ImageSniffer.mimeOf(phoneImage))
            assertTrue(client.publish(ClipPayload.image(phoneImage, "image/png")))
            val back = awaitImage(received)
            assertEquals("image/png", back.mime)
            assertArrayEquals(laptopImage, back.body)
            assertTrue(client.publish(ClipPayload.text("got laptop image")))
            awaitText(received, "ack done")
            // The laptop applied our last clip and the Python hub passed its confirmation on.
            val deadline = System.currentTimeMillis() + 5_000
            while (client.unconfirmed != null && System.currentTimeMillis() < deadline) Thread.sleep(20)
            assertNull(client.unconfirmed)
        } finally {
            client.close()
        }

        assertNull(OneShot.fetch(config.copy(token = "wrong"), timeoutMs = 1500))
    }

    private fun awaitImage(queue: LinkedBlockingQueue<ClipPayload>): ClipPayload {
        val deadline = System.currentTimeMillis() + 15_000
        while (System.currentTimeMillis() < deadline) {
            val got = queue.poll(500, TimeUnit.MILLISECONDS)
            if (got?.kind == "image") return got
        }
        throw AssertionError("did not receive an image")
    }

    private fun awaitText(queue: LinkedBlockingQueue<ClipPayload>, expected: String) {
        val deadline = System.currentTimeMillis() + 15_000
        while (System.currentTimeMillis() < deadline) {
            if (queue.poll(500, TimeUnit.MILLISECONDS)?.text == expected) return
        }
        throw AssertionError("did not receive: $expected")
    }
}
