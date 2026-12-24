"""clipsync.qr: the terminal QR code decodes back to its text (needs OpenCV, else skipped)."""

from __future__ import annotations

import pytest

from clipsync.qr import qr_matrix, qr_text

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")


@pytest.mark.parametrize("text", [
    "clipsync://pair?c=ABCDEFGH&r=0123456789abcdef0123456789abcdef&f=0123456789abcdef0123456789abcdef",
    "clipsync://pair?c=K7QXM2PA&r=" + "a" * 32 + "&f=" + "b" * 32 + "&h=100.78.225.111:48765",
])
def test_qr_decodes(text):
    m = qr_matrix(text)
    n, scale, quiet = len(m), 8, 4
    img = np.full(((n + 2 * quiet) * scale,) * 2, 255, np.uint8)
    for y in range(n):
        for x in range(n):
            if m[y][x]:
                img[(y + quiet) * scale:(y + quiet + 1) * scale, (x + quiet) * scale:(x + quiet + 1) * scale] = 0
    assert cv2.QRCodeDetector().detectAndDecode(img)[0] == text


def test_qr_text_is_half_blocks():
    out = qr_text("x")
    assert out and set(out) <= set(" ▀▄█\n\x1b[0;3m47")
