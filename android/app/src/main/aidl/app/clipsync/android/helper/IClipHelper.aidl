package app.clipsync.android.helper;

import app.clipsync.android.helper.IClipSink;

interface IClipHelper {
    void setSink(IClipSink sink) = 1;
    // So the app can replace a helper left running from an older APK.
    int helperVersion() = 2;
    // Read the clipboard once and hand it to this sink: what was copied while nobody watched.
    void readCurrent(IClipSink once) = 3;
    // Transaction code Shizuku uses to ask a user service to exit.
    void destroy() = 16777114;
}
