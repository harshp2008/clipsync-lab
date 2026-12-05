package app.clipsync.android.helper;

import app.clipsync.android.helper.IClipSink;

interface IClipHelper {
    void setSink(IClipSink sink) = 1;
    // Transaction code Shizuku uses to ask a user service to exit.
    void destroy() = 16777114;
}
