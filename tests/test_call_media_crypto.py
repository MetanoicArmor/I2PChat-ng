"""Encrypted call media: key agreement, the I2C3 datagram and its negotiation."""

from __future__ import annotations

import asyncio
import unittest
from dataclasses import dataclass, field
from unittest import mock

from i2pchat.core import call_session as call_session_mod
from i2pchat.core.call_crypto import (
    MAGIC_ENCRYPTED,
    REPLAY_WINDOW,
    MediaCipher,
    ReplayWindow,
    derive_media_keys,
)
from i2pchat.core.call_session import CallPhase, CallSessionManager
from i2pchat.core.call_signals import (
    CallAccept,
    CallInvite,
    call_id_hash16,
    parse_call_signal,
)
from i2pchat.core.media_framing import (
    MAX_PAYLOAD,
    TYPE_OPUS,
    TYPE_PCM16,
    MediaPacket,
    decode_media_packet,
)

# The same vector is checked by CallMediaCryptoTest.kt on Android.
KAT_CALL_ID = "kat-call-1"
KAT_INVITER_KEY = bytes(range(32))
KAT_ACCEPTER_KEY = bytes(range(32, 64))
KAT_KEY_I2A = "1e65ab5c7181e9d07eef7431ad33852607627c40495efdb21ffd13aeea600d66"
KAT_KEY_A2I = "a74c082f2028ce8957eb8ef6fda5999aa0514dc8c8f01ecfda3bfe59d0ba0461"
KAT_DATAGRAM = (
    "493243330000000000000001d4300b8aa408e5abde3d77846c30011d6ee126c236edeb2c"
    "c0a01b8830889d959966a4ec9a655618c4"
)

PEER = "peer.b32.i2p"
REMOTE = "R" * 100
KEY_HEX = "ab" * 32


def _kat_packet() -> MediaPacket:
    return MediaPacket(
        call_hash=call_id_hash16(KAT_CALL_ID),
        seq=7,
        ts_ms=0x01020304,
        ptype=TYPE_OPUS,
        flags=0,
        payload=b"i2pchat media",
    )


def _pair(call_id: str = "cid-1") -> tuple[MediaCipher, MediaCipher]:
    keys = dict(
        inviter_key=b"\x11" * 32,
        accepter_key=b"\x22" * 32,
        call_hash=call_id_hash16(call_id),
    )
    return (
        MediaCipher.for_call(call_id, is_inviter=True, **keys),
        MediaCipher.for_call(call_id, is_inviter=False, **keys),
    )


def _packet(call_id: str = "cid-1", seq: int = 1, payload: bytes = b"\x01" * 40) -> MediaPacket:
    return MediaPacket(
        call_hash=call_id_hash16(call_id),
        seq=seq,
        ts_ms=1000 + seq,
        ptype=TYPE_PCM16,
        flags=0,
        payload=payload,
    )


class MediaCipherTests(unittest.TestCase):
    def test_known_answer(self) -> None:
        to_accepter, to_inviter = derive_media_keys(KAT_CALL_ID, KAT_INVITER_KEY, KAT_ACCEPTER_KEY)
        self.assertEqual(to_accepter.hex(), KAT_KEY_I2A)
        self.assertEqual(to_inviter.hex(), KAT_KEY_A2I)
        inviter = MediaCipher.for_call(
            KAT_CALL_ID,
            inviter_key=KAT_INVITER_KEY,
            accepter_key=KAT_ACCEPTER_KEY,
            is_inviter=True,
            call_hash=call_id_hash16(KAT_CALL_ID),
        )
        self.assertEqual(inviter.seal(_kat_packet()).hex(), KAT_DATAGRAM)

    def test_known_answer_opens_on_the_accepter(self) -> None:
        accepter = MediaCipher.for_call(
            KAT_CALL_ID,
            inviter_key=KAT_INVITER_KEY,
            accepter_key=KAT_ACCEPTER_KEY,
            is_inviter=False,
            call_hash=call_id_hash16(KAT_CALL_ID),
        )
        self.assertEqual(accepter.open(bytes.fromhex(KAT_DATAGRAM)), _kat_packet())

    def test_roundtrip_both_directions(self) -> None:
        inviter, accepter = _pair()
        self.assertEqual(accepter.open(inviter.seal(_packet(seq=1))), _packet(seq=1))
        self.assertEqual(inviter.open(accepter.seal(_packet(seq=2))), _packet(seq=2))

    def test_largest_packet_roundtrips(self) -> None:
        inviter, accepter = _pair()
        pkt = _packet(payload=b"\x5a" * MAX_PAYLOAD)
        self.assertEqual(accepter.open(inviter.seal(pkt)), pkt)

    def test_payload_is_not_visible_on_the_wire(self) -> None:
        inviter, _ = _pair()
        payload = b"plainly audible speech " * 4
        sealed = inviter.seal(_packet(payload=payload))
        self.assertEqual(sealed[:4], MAGIC_ENCRYPTED)
        self.assertNotIn(payload[:16], sealed)
        self.assertIsNone(decode_media_packet(sealed))

    def test_any_flipped_bit_is_rejected(self) -> None:
        inviter, accepter = _pair()
        sealed = inviter.seal(_packet())
        for i in range(len(sealed)):
            forged = bytearray(sealed)
            forged[i] ^= 0x01
            self.assertIsNone(accepter.open(bytes(forged)), f"byte {i}")
        # The window must be untouched by the forgeries.
        self.assertEqual(accepter.open(sealed), _packet())

    def test_truncated_and_oversized_are_rejected(self) -> None:
        inviter, accepter = _pair()
        sealed = inviter.seal(_packet())
        for cut in (0, 4, 12, 27, len(sealed) - 1):
            self.assertIsNone(accepter.open(sealed[:cut]))
        self.assertIsNone(accepter.open(sealed + b"\x00" * 8192))

    def test_replay_is_rejected(self) -> None:
        inviter, accepter = _pair()
        sealed = inviter.seal(_packet())
        self.assertIsNotNone(accepter.open(sealed))
        self.assertIsNone(accepter.open(sealed))

    def test_own_packet_reflected_back_is_rejected(self) -> None:
        inviter, _ = _pair()
        self.assertIsNone(inviter.open(inviter.seal(_packet())))

    def test_packet_of_another_call_is_rejected(self) -> None:
        inviter, _ = _pair("cid-1")
        _, other_accepter = _pair("cid-2")
        self.assertIsNone(other_accepter.open(inviter.seal(_packet("cid-1"))))

    def test_different_keys_do_not_open(self) -> None:
        inviter, _ = _pair()
        stranger = MediaCipher.for_call(
            "cid-1",
            inviter_key=b"\x11" * 32,
            accepter_key=b"\x33" * 32,
            is_inviter=False,
            call_hash=call_id_hash16("cid-1"),
        )
        self.assertIsNone(stranger.open(inviter.seal(_packet())))

    def test_reordered_packets_are_all_accepted_once(self) -> None:
        inviter, accepter = _pair()
        sealed = [inviter.seal(_packet(seq=i)) for i in range(1, 41)]
        for raw in reversed(sealed):
            self.assertIsNotNone(accepter.open(raw))
        for raw in sealed:
            self.assertIsNone(accepter.open(raw))

    def test_bad_key_sizes_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            derive_media_keys("cid-1", b"\x00" * 31, b"\x00" * 32)
        with self.assertRaises(ValueError):
            MediaCipher(send_key=b"\x00" * 32, recv_key=b"\x00" * 32, call_hash=b"short")


class ReplayWindowTests(unittest.TestCase):
    def test_zero_is_never_fresh(self) -> None:
        self.assertFalse(ReplayWindow().accept(0))

    def test_in_order_and_repeat(self) -> None:
        w = ReplayWindow()
        self.assertTrue(w.accept(1))
        self.assertTrue(w.accept(2))
        self.assertFalse(w.accept(2))
        self.assertFalse(w.accept(1))

    def test_late_packet_inside_window(self) -> None:
        w = ReplayWindow(size=8)
        self.assertTrue(w.accept(10))
        self.assertTrue(w.accept(3))  # offset 7: last slot of the window
        self.assertFalse(w.accept(3))
        self.assertFalse(w.accept(2))  # offset 8: too old

    def test_jump_past_window_forgets_old_counters(self) -> None:
        w = ReplayWindow(size=8)
        self.assertTrue(w.accept(1))
        self.assertTrue(w.accept(100))
        self.assertFalse(w.accept(1))
        self.assertFalse(w.accept(92))
        self.assertTrue(w.accept(93))
        self.assertFalse(w.accept(100))

    def test_default_window_size(self) -> None:
        w = ReplayWindow()
        self.assertTrue(w.accept(REPLAY_WINDOW + 5))
        self.assertTrue(w.accept(6))
        self.assertFalse(w.accept(5))


class MediaKeySignalTests(unittest.TestCase):
    def test_invite_carries_key_as_trailing_field(self) -> None:
        wire = CallInvite("cid-1", True, True, "opus,vp8", 300_000, REMOTE, KEY_HEX).encode()
        self.assertEqual(wire, f"CALL_INVITE|cid-1|video|opus,vp8|300000|{REMOTE}|k={KEY_HEX}")
        parsed = parse_call_signal(wire)
        assert parsed is not None
        self.assertEqual(parsed.media_key, KEY_HEX)
        self.assertFalse(parsed.media_key_malformed)
        self.assertEqual(parsed.datagram_b32, REMOTE)

    def test_accept_carries_key_as_trailing_field(self) -> None:
        wire = CallAccept("cid-1", "opus,jpeg", 250_000, REMOTE, KEY_HEX).encode()
        self.assertEqual(wire, f"CALL_ACCEPT|cid-1|opus,jpeg|250000|{REMOTE}|k={KEY_HEX}")
        parsed = parse_call_signal(wire)
        assert parsed is not None
        self.assertEqual(parsed.media_key, KEY_HEX)
        self.assertEqual(parsed.datagram_b32, REMOTE)

    def test_signal_without_key_is_unchanged(self) -> None:
        wire = CallInvite("cid-1", True, False, "opus,jpeg", 320_000, REMOTE).encode()
        self.assertEqual(wire, f"CALL_INVITE|cid-1|audio|opus,jpeg|320000|{REMOTE}")
        parsed = parse_call_signal(wire)
        assert parsed is not None
        self.assertEqual(parsed.media_key, "")
        self.assertFalse(parsed.media_key_malformed)

    def test_malformed_key_is_flagged_not_dropped_to_plaintext(self) -> None:
        for bad in ("", "ab" * 31, "ab" * 33, "AB" * 32, "zz" * 32, "ab" * 32 + " x"):
            with self.subTest(bad=bad):
                parsed = parse_call_signal(f"CALL_INVITE|cid-1|audio|opus|320000|{REMOTE}|k={bad}")
                assert parsed is not None
                self.assertEqual(parsed.media_key, "")
                self.assertTrue(parsed.media_key_malformed)

    def test_unknown_trailing_fields_are_skipped(self) -> None:
        parsed = parse_call_signal(f"CALL_ACCEPT|cid-1|opus|320000|{REMOTE}|x=1|k={KEY_HEX}|y=2")
        assert parsed is not None
        self.assertEqual(parsed.media_key, KEY_HEX)


@dataclass
class FakeDatagram:
    local_destination_b64: str = "A" * 120
    local_b32: str = "b" * 52 + ".b32.i2p"
    local_udp_port: int = 12345
    closed: bool = False
    sent: list[tuple[str, bytes]] = field(default_factory=list)

    async def send(self, destination_b64_or_b32: str, payload: bytes) -> None:
        self.sent.append((destination_b64_or_b32, payload))

    async def close(self) -> None:
        self.closed = True


@dataclass
class Side:
    mgr: CallSessionManager
    dg: FakeDatagram
    signals: list[str]
    events: list[tuple[str, dict]]

    def media(self) -> list[dict]:
        return [p for k, p in self.events if k == "media_packet"]

    def last_signal(self, kind: str) -> str:
        return next(s for s in reversed(self.signals) if s.startswith(kind + "|"))


def _side(local_dest: str) -> Side:
    dg = FakeDatagram(local_destination_b64=local_dest)
    signals: list[str] = []
    events: list[tuple[str, dict]] = []

    async def open_dg(session_id: str) -> FakeDatagram:
        return dg

    async def send_signal(peer: str, body: str) -> bool:
        signals.append(body)
        return True

    mgr = CallSessionManager(
        sam_address=("127.0.0.1", 7656),
        send_signal=send_signal,
        on_event=lambda k, p: events.append((k, p)),
        open_datagram=open_dg,  # type: ignore[arg-type]
    )
    return Side(mgr, dg, signals, events)


async def _wait_dg(mgr: CallSessionManager) -> None:
    for _ in range(100):
        if mgr._dg is not None:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("datagram session did not open")


ALICE_DEST = "A" * 120
BOB_DEST = "B" * 120


async def _connected() -> tuple[Side, Side]:
    """Two managers taken through INVITE/ACCEPT, signals relayed by hand."""
    alice, bob = _side(ALICE_DEST), _side(BOB_DEST)
    await alice.mgr.start_outgoing("bob.b32.i2p", video=False)
    await _wait_dg(alice.mgr)
    for _ in range(100):
        if any(s.startswith("CALL_INVITE|") for s in alice.signals):
            break
        await asyncio.sleep(0.01)
    await bob.mgr.handle_signal("alice.b32.i2p", alice.last_signal("CALL_INVITE"))
    await _wait_dg(bob.mgr)
    await bob.mgr.accept_incoming()
    await alice.mgr.handle_signal("bob.b32.i2p", bob.last_signal("CALL_ACCEPT"))
    return alice, bob


class EncryptedCallTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_current_clients_encrypt_media(self) -> None:
        alice, bob = await _connected()
        invite = parse_call_signal(alice.last_signal("CALL_INVITE"))
        accept = parse_call_signal(bob.last_signal("CALL_ACCEPT"))
        assert invite is not None and accept is not None
        self.assertEqual(len(invite.media_key), 64)
        self.assertEqual(len(accept.media_key), 64)
        self.assertNotEqual(invite.media_key, accept.media_key)
        self.assertEqual(alice.mgr.state.phase, CallPhase.ACTIVE)
        self.assertEqual(bob.mgr.state.phase, CallPhase.ACTIVE)
        self.assertTrue(alice.mgr.snapshot()["media_encrypted"])
        self.assertTrue(bob.mgr.snapshot()["media_encrypted"])

        speech = bytes(range(256)) * 2
        await alice.mgr.send_audio_frame(speech, opus=False)
        self.assertEqual(len(alice.dg.sent), 1)
        _, wire = alice.dg.sent[0]
        self.assertEqual(wire[:4], MAGIC_ENCRYPTED)
        self.assertNotIn(speech[:32], wire)
        self.assertIsNone(decode_media_packet(wire))

        await bob.mgr._on_datagram(ALICE_DEST, wire)
        self.assertEqual([m["payload"] for m in bob.media()], [speech])

        # And back.
        await bob.mgr.send_audio_frame(speech[::-1], opus=False)
        await alice.mgr._on_datagram(BOB_DEST, bob.dg.sent[-1][1])
        self.assertEqual([m["payload"] for m in alice.media()], [speech[::-1]])
        await alice.mgr.hangup()
        await bob.mgr.hangup()

    async def test_fragmented_video_survives_encryption(self) -> None:
        alice, bob = await _connected()
        alice.mgr._rx_packets = 1  # path is up
        alice.mgr.state.local_cam = True
        frame = bytes(range(256)) * 50
        await alice.mgr.send_jpeg_frame(frame)
        self.assertGreater(len(alice.dg.sent), 1)
        for _, wire in reversed(alice.dg.sent):
            await bob.mgr._on_datagram(ALICE_DEST, wire)
        self.assertEqual([m["payload"] for m in bob.media()], [frame])
        await alice.mgr.hangup()
        await bob.mgr.hangup()

    async def test_replayed_datagram_is_dropped(self) -> None:
        alice, bob = await _connected()
        await alice.mgr.send_audio_frame(b"\x07" * 640, opus=False)
        wire = alice.dg.sent[0][1]
        await bob.mgr._on_datagram(ALICE_DEST, wire)
        await bob.mgr._on_datagram(ALICE_DEST, wire)
        self.assertEqual(len(bob.media()), 1)
        self.assertEqual(bob.mgr.stats()["rx_dropped"], 1)
        await alice.mgr.hangup()
        await bob.mgr.hangup()

    async def test_plaintext_packet_is_dropped_on_encrypted_call(self) -> None:
        alice, bob = await _connected()
        pkt = MediaPacket(
            call_hash=call_id_hash16(bob.mgr.state.call_id),
            seq=1,
            ts_ms=1,
            ptype=TYPE_PCM16,
            flags=0,
            payload=b"\x00" * 64,
        )
        await bob.mgr._on_datagram(ALICE_DEST, pkt.encode())
        self.assertEqual(bob.media(), [])
        # An unauthenticated packet must not open the send path either.
        self.assertEqual(bob.mgr.stats()["rx_packets"], 0)
        await alice.mgr.hangup()
        await bob.mgr.hangup()

    async def test_forged_datagram_does_not_count_as_received(self) -> None:
        alice, bob = await _connected()
        await alice.mgr.send_audio_frame(b"\x07" * 640, opus=False)
        forged = bytearray(alice.dg.sent[0][1])
        forged[-1] ^= 0x80
        await bob.mgr._on_datagram(ALICE_DEST, bytes(forged))
        self.assertEqual(bob.media(), [])
        self.assertEqual(bob.mgr.stats()["rx_packets"], 0)
        self.assertEqual(bob.mgr.stats()["rx_dropped"], 1)
        await alice.mgr.hangup()
        await bob.mgr.hangup()

    async def test_sender_is_checked_before_decryption(self) -> None:
        alice, bob = await _connected()
        await alice.mgr.send_audio_frame(b"\x07" * 640, opus=False)
        wire = alice.dg.sent[0][1]
        await bob.mgr._on_datagram("S" * 120, wire)
        self.assertEqual(bob.media(), [])
        # The real sender's copy is still fresh: the stranger did not burn it.
        await bob.mgr._on_datagram(ALICE_DEST, wire)
        self.assertEqual(len(bob.media()), 1)
        await alice.mgr.hangup()
        await bob.mgr.hangup()

    async def test_keys_stay_out_of_snapshot_and_events(self) -> None:
        alice, bob = await _connected()
        invite = parse_call_signal(alice.last_signal("CALL_INVITE"))
        accept = parse_call_signal(bob.last_signal("CALL_ACCEPT"))
        assert invite is not None and accept is not None
        for side in (alice, bob):
            seen = repr(side.mgr.snapshot()) + repr(side.mgr.stats()) + repr(side.events)
            self.assertNotIn(invite.media_key, seen)
            self.assertNotIn(accept.media_key, seen)
        await alice.mgr.hangup()
        await bob.mgr.hangup()

    async def test_keys_are_dropped_when_the_call_ends(self) -> None:
        alice, bob = await _connected()
        self.assertIsNotNone(alice.mgr._cipher)
        await alice.mgr.hangup()
        await bob.mgr.hangup()
        for mgr in (alice.mgr, bob.mgr):
            self.assertIsNone(mgr._cipher)
            self.assertIsNone(mgr._local_media_key)
            self.assertIsNone(mgr._remote_media_key)
            self.assertFalse(mgr.snapshot()["media_encrypted"])

    async def test_each_call_gets_new_keys(self) -> None:
        keys = set()
        for _ in range(2):
            alice, bob = await _connected()
            invite = parse_call_signal(alice.last_signal("CALL_INVITE"))
            accept = parse_call_signal(bob.last_signal("CALL_ACCEPT"))
            assert invite is not None and accept is not None
            keys.update((invite.media_key, accept.media_key))
            await alice.mgr.hangup()
            await bob.mgr.hangup()
        self.assertEqual(len(keys), 4)


class LegacyPeerTests(unittest.IsolatedAsyncioTestCase):
    async def _outgoing(self) -> Side:
        alice = _side(ALICE_DEST)
        await alice.mgr.start_outgoing(PEER, video=False)
        await _wait_dg(alice.mgr)
        for _ in range(100):
            if any(s.startswith("CALL_INVITE|") for s in alice.signals):
                break
            await asyncio.sleep(0.01)
        return alice

    async def test_accept_without_key_falls_back_to_plaintext(self) -> None:
        alice = await self._outgoing()
        await alice.mgr.handle_signal(
            PEER, CallAccept(alice.mgr.state.call_id, "opus,jpeg", 250_000, REMOTE).encode()
        )
        self.assertEqual(alice.mgr.state.phase, CallPhase.ACTIVE)
        self.assertFalse(alice.mgr.snapshot()["media_encrypted"])
        await alice.mgr.send_audio_frame(b"\x00" * 640, opus=False)
        self.assertIsNotNone(decode_media_packet(alice.dg.sent[0][1]))
        await alice.mgr.hangup()

    async def test_invite_without_key_is_answered_without_key(self) -> None:
        bob = _side(BOB_DEST)
        invite = CallInvite("cid-old", True, False, "opus,jpeg", 320_000, REMOTE)
        await bob.mgr.handle_signal(PEER, invite.encode())
        await _wait_dg(bob.mgr)
        await bob.mgr.accept_incoming()
        accept = parse_call_signal(bob.last_signal("CALL_ACCEPT"))
        assert accept is not None
        self.assertEqual(accept.media_key, "")
        self.assertNotIn("|k=", bob.last_signal("CALL_ACCEPT"))
        self.assertFalse(bob.mgr.snapshot()["media_encrypted"])
        await bob.mgr.hangup()

    async def test_encrypted_packet_is_dropped_on_plaintext_call(self) -> None:
        alice = await self._outgoing()
        call_id = alice.mgr.state.call_id
        await alice.mgr.handle_signal(PEER, CallAccept(call_id, "opus,jpeg", 250_000, REMOTE).encode())
        cipher = MediaCipher.for_call(
            call_id,
            inviter_key=b"\x01" * 32,
            accepter_key=b"\x02" * 32,
            is_inviter=False,
            call_hash=call_id_hash16(call_id),
        )
        await alice.mgr._on_datagram(REMOTE, cipher.seal(_packet(call_id)))
        self.assertEqual(alice.media(), [])
        await alice.mgr.hangup()

    async def test_malformed_key_in_invite_is_ignored(self) -> None:
        bob = _side(BOB_DEST)
        await bob.mgr.handle_signal(PEER, f"CALL_INVITE|cid-1|audio|opus|320000|{REMOTE}|k=nothex")
        self.assertEqual(bob.mgr.state.phase, CallPhase.IDLE)
        self.assertEqual(bob.signals, [])

    async def test_malformed_key_in_accept_does_not_start_plaintext_call(self) -> None:
        alice = await self._outgoing()
        call_id = alice.mgr.state.call_id
        await alice.mgr.handle_signal(
            PEER, f"CALL_ACCEPT|{call_id}|opus,jpeg|250000|{REMOTE}|k={'ab' * 31}"
        )
        self.assertEqual(alice.mgr.state.phase, CallPhase.OUTGOING)
        await alice.mgr.hangup()

    async def test_strict_mode_rejects_invite_without_key(self) -> None:
        bob = _side(BOB_DEST)
        with mock.patch.object(call_session_mod, "ALLOW_PLAINTEXT_MEDIA", False):
            invite = CallInvite("cid-old", True, False, "opus,jpeg", 320_000, REMOTE)
            await bob.mgr.handle_signal(PEER, invite.encode())
        self.assertEqual(bob.mgr.state.phase, CallPhase.IDLE)
        self.assertEqual(bob.signals, ["CALL_REJECT|cid-old|unencrypted"])

    async def test_strict_mode_ends_call_on_accept_without_key(self) -> None:
        alice = await self._outgoing()
        call_id = alice.mgr.state.call_id
        with mock.patch.object(call_session_mod, "ALLOW_PLAINTEXT_MEDIA", False):
            await alice.mgr.handle_signal(
                PEER, CallAccept(call_id, "opus,jpeg", 250_000, REMOTE).encode()
            )
        self.assertEqual(alice.mgr.state.phase, CallPhase.IDLE)
        self.assertEqual(alice.mgr.state.error, "unencrypted")
        self.assertEqual(alice.signals[-1], f"CALL_HANGUP|{call_id}")
        await alice.mgr.send_audio_frame(b"\x00" * 640, opus=False)
        self.assertEqual(alice.dg.sent, [])


class ProbeBackoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_audio_is_not_held_while_video_stays_at_one_frame_per_second(self) -> None:
        alice, bob = await _connected()
        alice.mgr.state.local_cam = True
        for _ in range(10):
            await alice.mgr.send_audio_frame(b"\x00" * 640, opus=False)
        self.assertEqual(len(alice.dg.sent), 10)
        clock = [1000.0]
        with mock.patch.object(call_session_mod.time, "monotonic", lambda: clock[0]):
            sent_at: list[float] = []
            for _ in range(17):
                before = len(alice.dg.sent)
                await alice.mgr.send_jpeg_frame(b"\xff" * 20)
                if len(alice.dg.sent) > before:
                    sent_at.append(clock[0] - 1000.0)
                clock[0] += 0.5
        # Eight seconds of silence from the peer: video keeps its 1/s probe and
        # does not fall off to a rarer one. A rarer probe is what left the call
        # stuck, because only an inbound packet lifts it.
        self.assertEqual(sent_at, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])
        await alice.mgr.hangup()
        await bob.mgr.hangup()

    async def test_first_authentic_packet_lifts_the_video_hold(self) -> None:
        alice, bob = await _connected()
        alice.mgr.state.local_cam = True
        for _ in range(5):
            await alice.mgr.send_jpeg_frame(b"\xff" * 20)
        self.assertEqual(len(alice.dg.sent), 1)
        await bob.mgr.send_audio_frame(b"\x01" * 640, opus=False)
        await alice.mgr._on_datagram(BOB_DEST, bob.dg.sent[0][1])
        # One inbound packet does not open the video gate: a full-rate camera
        # stream on top of that is what filled the tunnel.
        for _ in range(5):
            await alice.mgr.send_jpeg_frame(b"\xff" * 20)
        self.assertEqual(len(alice.dg.sent), 1)
        alice.mgr._rx_packets = call_session_mod.VIDEO_FLOW_RX
        alice.mgr._video_sent_at = 0.0
        await alice.mgr.send_jpeg_frame(b"\xff" * 20)
        self.assertEqual(len(alice.dg.sent), 2)
        await alice.mgr.hangup()
        await bob.mgr.hangup()


if __name__ == "__main__":
    unittest.main()
