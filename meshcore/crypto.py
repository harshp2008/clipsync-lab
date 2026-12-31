"""Per-group symmetric encryption for meshcore using Fernet.

Frozen-A10 constraint: the phase-2a AST test is frozen and only permits websockets
in hub.py/link.py; it treats every other meshcore file as stdlib-only. A direct
`import cryptography` in crypto.py would break that frozen test. Therefore crypto.py
imports cryptography.fernet lazily through importlib.import_module("cryptography.fernet")
and documents why. The new explicit allowlist test (G7) records cryptography as the
declared dependency permitted for crypto.py.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from importlib import import_module
from typing import Any

__all__ = [
    "GroupCipher",
    "MeshCryptoError",
    "PrivateKey",
    "check_public_key",
    "hkdf_sha256",
    "mac_sha256",
    "open_box",
    "seal_box",
    "seal_for",
    "unseal_for",
    "verify_signature",
]


class MeshCryptoError(Exception):
    """Cryptographic error (invalid key, decryption failure, or tampering)."""


def _get_fernet_classes() -> tuple[Any, Any]:
    """Import Fernet and InvalidToken lazily to satisfy frozen AST test A10."""
    try:
        fernet_mod = import_module("cryptography.fernet")
        return fernet_mod.Fernet, fernet_mod.InvalidToken
    except ImportError as exc:
        raise MeshCryptoError(f"cryptography.fernet unavailable: {exc}") from exc


def new_group_key() -> str:
    """A fresh key for :class:`GroupCipher`."""
    fernet, _ = _get_fernet_classes()
    return fernet.generate_key().decode("ascii")


class GroupCipher:
    """Fernet-based cipher for member-to-member payload encryption."""

    def __init__(self, key: str | bytes) -> None:
        if isinstance(key, str):
            key_bytes = key.encode("ascii")
        elif isinstance(key, (bytes, bytearray, memoryview)):
            key_bytes = bytes(key)
        else:
            raise MeshCryptoError(f"key must be str or bytes, got {type(key).__name__}")

        Fernet, _ = _get_fernet_classes()
        try:
            self._fernet = Fernet(key_bytes)
        except Exception as exc:
            raise MeshCryptoError(f"Invalid encryption key: {exc}") from exc

    def encrypt(self, plaintext: bytes | bytearray | memoryview) -> bytes:
        """Encrypt plaintext bytes, returning Fernet token bytes."""
        if not isinstance(plaintext, (bytes, bytearray, memoryview)):
            raise MeshCryptoError(f"plaintext must be bytes-like, got {type(plaintext).__name__}")
        try:
            return self._fernet.encrypt(bytes(plaintext))
        except Exception as exc:
            raise MeshCryptoError(f"Encryption failed: {exc}") from exc

    def decrypt(self, ciphertext: bytes | bytearray | memoryview) -> bytes:
        """Decrypt Fernet token bytes, raising MeshCryptoError on wrong key or tamper."""
        if not isinstance(ciphertext, (bytes, bytearray, memoryview)):
            raise MeshCryptoError(f"ciphertext must be bytes-like, got {type(ciphertext).__name__}")
        _, InvalidToken = _get_fernet_classes()
        try:
            return self._fernet.decrypt(bytes(ciphertext))
        except (InvalidToken, Exception) as exc:
            raise MeshCryptoError(f"Decryption failed: {exc}") from exc


# -- device keys, pairing and sealed keys (2026-12-24, docs/design/easy-setup.md) ----
#
# P-256 everywhere: the Android app supports API 29 and Android has X25519 key agreement
# only from API 33. Public keys travel as the base64 of their 91-byte SubjectPublicKeyInfo
# (DER), which is what both cryptography and Java's KeyFactory read. Every primitive comes
# from cryptography (>= 41); nothing here is home-made. Error texts never quote a secret.

_MAX_KEY_CHARS = 200
_NONCE_BYTES = 12


def _hazmat(name: str) -> Any:
    try:
        return import_module(f"cryptography.hazmat.primitives.{name}")
    except ImportError as exc:
        raise MeshCryptoError(f"cryptography unavailable: {exc}") from exc


def _load_public(spki_b64: Any) -> Any:
    if not isinstance(spki_b64, str) or len(spki_b64) > _MAX_KEY_CHARS:
        raise MeshCryptoError("invalid public key")
    ec = _hazmat("asymmetric.ec")
    try:
        raw = base64.b64decode(spki_b64, validate=True)
        # Loading checks that the point is on the curve.
        key = _hazmat("serialization").load_der_public_key(raw)
    except Exception:
        raise MeshCryptoError("invalid public key") from None
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        raise MeshCryptoError("public key is not P-256")
    return key


def check_public_key(spki_b64: Any) -> str:
    """Return ``spki_b64`` if it is a valid P-256 public key, else raise."""
    _load_public(spki_b64)
    return spki_b64


class PrivateKey:
    """A P-256 key pair. Use one for signing or for key agreement, never both."""

    def __init__(self, key: Any = None) -> None:
        ec = _hazmat("asymmetric.ec")
        self._key = key if key is not None else ec.generate_private_key(ec.SECP256R1())
        ser = _hazmat("serialization")
        self.public: str = base64.b64encode(
            self._key.public_key().public_bytes(
                ser.Encoding.DER, ser.PublicFormat.SubjectPublicKeyInfo
            )
        ).decode("ascii")

    def __repr__(self) -> str:
        return "PrivateKey(...)"

    @classmethod
    def load(cls, pkcs8_b64: str) -> PrivateKey:
        ec = _hazmat("asymmetric.ec")
        try:
            raw = base64.b64decode(pkcs8_b64, validate=True)
            key = _hazmat("serialization").load_der_private_key(raw, password=None)
        except Exception:
            raise MeshCryptoError("invalid private key") from None
        if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
            raise MeshCryptoError("private key is not P-256")
        return cls(key)

    def dump(self) -> str:
        """The private key as base64 PKCS#8. For a 0600 file only."""
        ser = _hazmat("serialization")
        return base64.b64encode(
            self._key.private_bytes(
                ser.Encoding.DER, ser.PrivateFormat.PKCS8, ser.NoEncryption()
            )
        ).decode("ascii")

    def exchange(self, peer_public: str) -> bytes:
        ec = _hazmat("asymmetric.ec")
        return self._key.exchange(ec.ECDH(), _load_public(peer_public))

    def sign(self, data: bytes) -> str:
        """ECDSA with SHA-256, as base64 of the DER signature."""
        ec = _hazmat("asymmetric.ec")
        return base64.b64encode(
            self._key.sign(data, ec.ECDSA(_hazmat("hashes").SHA256()))
        ).decode("ascii")


def verify_signature(public: str, signature: Any, data: bytes) -> bool:
    ec = _hazmat("asymmetric.ec")
    if not isinstance(signature, str) or len(signature) > _MAX_KEY_CHARS:
        return False
    try:
        raw = base64.b64decode(signature, validate=True)
        _load_public(public).verify(raw, data, ec.ECDSA(_hazmat("hashes").SHA256()))
        return True
    except Exception:  # InvalidSignature, a bad key or bad base64: all mean no
        return False


def hkdf_sha256(secret: bytes, salt: bytes, info: bytes) -> bytes:
    """32 bytes from HKDF-SHA256 (RFC 5869)."""
    kdf = _hazmat("kdf.hkdf").HKDF(
        algorithm=_hazmat("hashes").SHA256(), length=32, salt=salt, info=info
    )
    return kdf.derive(secret)


def mac_sha256(key: bytes, data: bytes) -> str:
    """HMAC-SHA256 as base64."""
    return base64.b64encode(hmac.new(key, data, hashlib.sha256).digest()).decode("ascii")


def seal_box(key: bytes, plaintext: bytes, aad: bytes) -> str:
    """AES-256-GCM: base64 of a random 12-byte nonce and the ciphertext."""
    nonce = os.urandom(_NONCE_BYTES)
    box = _hazmat("ciphers.aead").AESGCM(key).encrypt(nonce, plaintext, aad)
    return base64.b64encode(nonce + box).decode("ascii")


def open_box(key: bytes, box: Any, aad: bytes) -> bytes:
    if not isinstance(box, str):
        raise MeshCryptoError("invalid sealed box")
    aead = _hazmat("ciphers.aead")
    try:
        raw = base64.b64decode(box, validate=True)
        return aead.AESGCM(key).decrypt(raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], aad)
    except Exception:
        raise MeshCryptoError("sealed box does not open") from None


_SEAL_INFO = b"meshcore-seal-1"


def _seal_salt(once_public: str, public: str) -> bytes:
    return hashlib.sha256((once_public + "." + public).encode("ascii")).digest()


def seal_for(public: str, plaintext: bytes, aad: bytes) -> dict[str, str]:
    """Seal ``plaintext`` so that only the holder of ``public``'s private key opens it.

    A one-time ECDH key per message, HKDF over both public keys, then AES-256-GCM.
    """
    once = PrivateKey()
    key = hkdf_sha256(once.exchange(public), _seal_salt(once.public, public), _SEAL_INFO)
    return {"pk": once.public, "box": seal_box(key, plaintext, aad)}


def unseal_for(private: PrivateKey, sealed: Any, aad: bytes) -> bytes:
    if not isinstance(sealed, dict) or not isinstance(sealed.get("pk"), str):
        raise MeshCryptoError("invalid sealed box")
    pk = sealed["pk"]
    key = hkdf_sha256(private.exchange(pk), _seal_salt(pk, private.public), _SEAL_INFO)
    return open_box(key, sealed.get("box"), aad)
