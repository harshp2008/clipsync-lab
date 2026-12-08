package app.clipsync.android.helper;

import android.os.ParcelFileDescriptor;

// Implemented by the app. The clip travels through a pipe because a binder
// transaction cannot hold a large text or an image. A clip is a blob: MIME type,
// optional display name (null for text and images; files and contacts later), bytes.
oneway interface IClipSink {
    void onClip(String mime, String name, in ParcelFileDescriptor data) = 1;
    // readCurrent only: the clipboard is empty or holds nothing readable.
    void onNothing() = 2;
}
