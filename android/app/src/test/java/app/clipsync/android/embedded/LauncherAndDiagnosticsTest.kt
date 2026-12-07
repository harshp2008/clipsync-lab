package app.clipsync.android.embedded

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LauncherAndDiagnosticsTest {
    private val apk = "/data/app/~~AbC123==/app.clipsync.android-XyZ987==/base.apk"

    @Test
    fun commandStartsTheHelperInItsOwnSessionAndGrantsThePermission() {
        val c = HelperLauncher.command("app.clipsync.android", apk, killOld = true)
        assertTrue(c.contains("pm grant app.clipsync.android android.permission.WRITE_SECURE_SETTINGS"))
        assertTrue(c.contains("CLASSPATH='$apk' setsid /system/bin/app_process /system/bin --nice-name=clipsync-helper app.clipsync.android.helper.HelperMain"))
        assertTrue(c.contains("pkill -f '^clipsync-helper'"))
        assertTrue(c.indexOf("pkill") < c.indexOf("app_process"))
        // B45: the launch comes first, the slow pm grant after it, so a hang-up cannot skip the launch.
        assertTrue(c.indexOf("app_process") < c.indexOf("echo launched=1"))
        assertTrue(c.indexOf("echo launched=1") < c.indexOf("pm grant"))
        for (marker in listOf("grant=", "launched=", "authtime=", "tlsport=")) assertTrue(marker, c.contains(marker))
        assertTrue(c.contains("</dev/null >/dev/null 2>&1 &)"))
        assertEquals(15, HelperLauncher.PROCESS_NAME.length)
    }

    @Test
    fun pkillIsOnlyInTheCommandWhenAskedFor() {
        assertFalse(HelperLauncher.command("app.clipsync.android", apk).contains("pkill"))
    }

    @Test(expected = IllegalArgumentException::class)
    fun aQuoteInThePathIsRefused() {
        HelperLauncher.command("app.clipsync.android", "/data/app/x'; reboot; '/base.apk")
    }

    @Test
    fun parsesTheLaunchOutput() {
        val r = HelperLauncher.parse("grant=0\nauthtime=0\ntlsport=37123\nlaunched=1\n")
        assertEquals(true, r.granted)
        assertEquals(0L, r.authTimeoutMs)
        assertTrue(r.authTimeoutDisabled)
        assertTrue(r.launched)
    }

    @Test
    fun parsesDefaultsAndFailures() {
        val r = HelperLauncher.parse("grant=255\nauthtime=null\ntlsport=\n")
        assertEquals(false, r.granted)
        assertNull(r.authTimeoutMs) // "null" from settings = Android's default of 7 days
        assertFalse(r.authTimeoutDisabled)
        assertFalse(r.launched)
        assertNull(HelperLauncher.parse("").granted)
    }

    @Test
    fun redactorRemovesSecretsAndKeepsTheUsefulParts() {
        val fernet = "q3nNp7Vd1kO2u9Zr0yW8xT4bHcLmEaSgFjKiPoQwUeY="
        val token = "Zx81kPq0Lm2nB7vC4xR9tY6uI3oP5aSdFgHjKl0qWe"
        val text = """
            state: Running
            token=$token
            e2e_key: $fernet
            pairing code 482913 was typed
            clip text: hello there
            hub: ws://100.102.147.28:48765/
            port 37123 at 12:30:01 on 2026-12-06
            -----BEGIN PRIVATE KEY-----
            MIIEvQIBADANBgkqhkiG9w0BAQEFAASC
            -----END PRIVATE KEY-----
            class app.clipsync.android.helper.HelperMain
            bare $fernet
        """.trimIndent()
        val out = Redactor.redact(text)
        assertFalse(out, out.contains(token))
        assertFalse(out, out.contains(fernet))
        assertFalse(out, out.contains("482913"))
        assertFalse(out, out.contains("hello there"))
        assertFalse(out, out.contains("MIIEvQIBADANBgkqhkiG9w0BAQEFAASC"))
        assertTrue(out, out.contains("state: Running"))
        assertTrue(out, out.contains("ws://100.102.147.28:48765/"))
        assertTrue(out, out.contains("port 37123 at 12:30:01 on 2026-12-06"))
        assertTrue(out, out.contains("app.clipsync.android.helper.HelperMain"))
    }

    @Test
    fun reportHasSectionsHistoryAndErrorsAndIsRedacted() {
        val r = Diagnostics.report(
            listOf("app" to listOf("version" to "0.0.2", "mode" to "embedded")),
            listOf(Diagnostics.Event("12:00:00", "NotSetUp"), Diagnostics.Event("12:01:00", "Running")),
            listOf(Diagnostics.Event("12:00:30", "WRONG_CODE (code 123456)")),
        )
        assertTrue(r.contains("[app]\nversion: 0.0.2\nmode: embedded"))
        assertTrue(r.contains("12:01:00  Running"))
        assertTrue(r.contains("WRONG_CODE"))
        assertFalse(r.contains("123456"))
    }

    @Test
    fun helperDeathLineKeepsItsFactsThroughTheReport() {
        val line = Diagnostics.helperDeath(upSeconds = 640, screenOn = true, locked = false, usb = "rndis+adb", wirelessDebugging = true)
        assertEquals("helper died: exit reason unavailable; up=640s screen=on locked=false usb=rndis+adb wdbg=true", line)
        val r = Diagnostics.report(emptyList(), emptyList(), listOf(Diagnostics.Event("12-07 10:21:46", line)))
        assertTrue(r, r.contains("12-07 10:21:46  $line"))
        assertTrue(Diagnostics.helperDeath(null, false, true, "?", null).endsWith("up=? screen=off locked=true usb=? wdbg=?"))
    }
}
