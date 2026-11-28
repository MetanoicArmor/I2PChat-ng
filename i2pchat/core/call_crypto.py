"""End-to-end encryption of call media (datagram format ``I2C3``).

The chat stream is encrypted by the application; call media used to rely on I2P
alone, so the router on either side handled audio and video in the clear. With
``I2C3`` the media gets its own keys, agreed over the already-secure stream.

Key agreement
    Each side adds 32 random bytes to its call signal as a trailing ``k=<hex>``
    field: the inviter in ``CALL_INVITE``, the accepter in ``CALL_ACCEPT``. A
    peer that sends no key is an older client, and the call falls back to the
    plain ``I2C2`` framing. ::

        salt = SHA-256("I2PCHAT-CALL1-SALT|" + call_id)
        prk  = HKDF-Extract(salt, inviter_key || accepter_key)
        key_inviter_to_accepter = HKDF-Expand(prk, "I2PCHAT-CALL1|media|i2a", 32)
        key_accepter_to_inviter = HKDF-Expand(prk, "I2PCHAT-CALL1|media|a2i", 32)

Datagram
    ::

        "I2C3" counter(8, BE) ChaCha20-Poly1305(key, nonce, aad, body)

        nonce = 00 00 00 00 || counter
        aad   = "I2C3" || call_hash(16)
        body  = seq(4) ts_ms(4) ptype(1) flags(1) frag_idx(1) frag_total(1) payload

    ``counter`` starts at 1 and grows by one per datagram in each direction. The
    receiver keeps a sliding window over it and drops repeats. ``body`` is the
    ``I2C2`` packet without its magic and call hash.

Android mirrors this file in ``CallMediaCrypto.kt``.
"""

from __future__ import annotations

import hashlib
import secrets
import struct
from typing import Optional

from i2pchat.core.media_framing import (
    MAX_PACKET_PAYLOAD,
    MediaPacket,
    decode_media_body,
)
from i2pchat.crypto import hkdf_expand, hkdf_extract

try:
    from nacl.bindings import (
        crypto_aead_chacha20poly1305_ietf_decrypt,
        crypto_aead_chacha20poly1305_ietf_encrypt,
    )
    from nacl.exceptions import CryptoError

    AEAD_AVAILABLE = True
except ImportError:  # pragma: no cover - PyNaCl is a hard dependency of the chat channel
    AEAD_AVAILABLE = False

MAGIC_ENCRYPTED = b"I2C3"
MEDIA_KEY_SIZE = 32
TAG_SIZE = 16
BODY_HEADER_SIZE = 12
ENCRYPTED_OVERHEAD = len(MAGIC_ENCRYPTED) + 8 + TAG_SIZE
MAX_ENCRYPTED_SIZE = ENCRYPTED_OVERHEAD + BODY_HEADER_SIZE + MAX_PACKET_PAYLOAD
# Media runs over several tunnels with different latency, so packets overtake
# each other by far more than the 64 a TCP-like window would allow.
REPLAY_WINDOW = 1024

_COUNTER = struct.Struct(">Q")
_SALT_LABEL = b"I2PCHAT-CALL1-SALT|"
_INFO_INVITER_TO_ACCEPTER = b"I2PCHAT-CALL1|media|i2a"
_INFO_ACCEPTER_TO_INVITER = b"I2PCHAT-CALL1|media|a2i"


def media_encryption_available() -> bool:
    return AEAD_AVAILABLE


def new_media_key() -> bytes:
    return secrets.token_bytes(MEDIA_KEY_SIZE)


def derive_media_keys(call_id: str, inviter_key: bytes, accepter_key: bytes) -> tuple[bytes, bytes]:
    """Return ``(inviter_to_accepter, accepter_to_inviter)`` for one call."""
    if len(inviter_key) != MEDIA_KEY_SIZE or len(accepter_key) != MEDIA_KEY_SIZE:
        raise ValueError("call media key must be 32 bytes")
    salt = hashlib.sha256(_SALT_LABEL + call_id.encode("utf-8")).digest()
    prk = hkdf_extract(salt, inviter_key + accepter_key)
    return (
        hkdf_expand(prk, _INFO_INVITER_TO_ACCEPTER, MEDIA_KEY_SIZE),
        hkdf_expand(prk, _INFO_ACCEPTER_TO_INVITER, MEDIA_KEY_SIZE),
    )


class ReplayWindow:
    """Remembers the last ``size`` packet counters and refuses a repeated one."""

    def __init__(self, size: int = REPLAY_WINDOW) -> None:
        self._size = size
        self._top = 0  # highest counter accepted; the first packet carries 1
        self._seen = 0  # bit i: counter ``top - i`` was accepted

    def fresh(self, counter: int) -> bool:
        if counter <= 0:
            return False
        if counter > self._top:
            return True
        offset = self._top - counter
        return offset < self._size and not (self._seen >> offset) & 1

    def accept(self, counter: int) -> bool:
        """Record ``counter``. False when it is a repeat or older than the window."""
        if not self.fresh(counter):
            return False
        if counter > self._top:
            shift = counter - self._top
            if shift >= self._size:
                self._seen = 1
            else:
                self._seen = ((self._seen << shift) | 1) & ((1 << self._size) - 1)
            self._top = counter
        else:
            self._seen |= 1 << (self._top - counter)
        return True


class MediaCipher:
    """Seals outgoing and opens incoming media datagrams of one call."""

    def __init__(self, *, send_key: bytes, recv_key: bytes, call_hash: bytes) -> None:
        if not AEAD_AVAILABLE:
            raise RuntimeError("PyNaCl is required for encrypted call media")
        if len(send_key) != MEDIA_KEY_SIZE or len(recv_key) != MEDIA_KEY_SIZE:
            raise ValueError("call media key must be 32 bytes")
        if len(call_hash) != 16:
            raise ValueError("call_hash must be 16 bytes")
        self._send_key = send_key
        self._recv_key = recv_key
        self._call_hash = call_hash
        self._aad = MAGIC_ENCRYPTED + call_hash
        self._send_counter = 0
        self._window = ReplayWindow()

    @classmethod
    def for_call(
        cls,
        call_id: str,
        *,
        inviter_key: bytes,
        accepter_key: bytes,
        is_inviter: bool,
        call_hash: bytes,
    ) -> "MediaCipher":
        to_accepter, to_inviter = derive_media_keys(call_id, inviter_key, accepter_key)
        if is_inviter:
            return cls(send_key=to_accepter, recv_key=to_inviter, call_hash=call_hash)
        return cls(send_key=to_inviter, recv_key=to_accepter, call_hash=call_hash)

    @staticmethod
    def _nonce(counter: int) -> bytes:
        return b"\x00\x00\x00\x00" + _COUNTER.pack(counter)

    def seal(self, pkt: MediaPacket) -> bytes:
        self._send_counter += 1
        counter = self._send_counter
        sealed = crypto_aead_chacha20poly1305_ietf_encrypt(
            pkt.encode_body(), self._aad, self._nonce(counter), self._send_key
        )
        return MAGIC_ENCRYPTED + _COUNTER.pack(counter) + sealed

    def open(self, data: bytes) -> Optional[MediaPacket]:
        """Decrypt one datagram. None for anything that is not a fresh, authentic packet."""
        if len(data) < ENCRYPTED_OVERHEAD + BODY_HEADER_SIZE or len(data) > MAX_ENCRYPTED_SIZE:
            return None
        if data[:4] != MAGIC_ENCRYPTED:
            return None
        (counter,) = _COUNTER.unpack(data[4:12])
        if not self._window.fresh(counter):
            return None
        try:
            body = crypto_aead_chacha20poly1305_ietf_decrypt(
                data[12:], self._aad, self._nonce(counter), self._recv_key
            )
        except CryptoError:
            return None
        pkt = decode_media_body(self._call_hash, body)
        if pkt is None:
            return None
        # Only an authenticated packet may move the window: a forged counter
        # would otherwise push real packets out of it.
        if not self._window.accept(counter):
            return None
        return pkt
