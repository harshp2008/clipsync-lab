package app.clipsync.android.helper;

import android.os.ParcelFileDescriptor;

// Implemented by the app. The clip travels through a pipe because a binder
// transaction cannot hold a large text or an image.
oneway interface IClipSink {
    void onClip(String mime, in ParcelFileDescriptor data) = 1;
}
