package app.clipsync.android

import android.app.Application
import app.clipsync.android.embedded.HelperStore

class ClipsyncApp : Application() {
    override fun onCreate() {
        super.onCreate()
        // B71: fix the helper mode before anything (a screen, a join, the debug config) saves settings.
        HelperStore(this).decideMode()
    }
}
