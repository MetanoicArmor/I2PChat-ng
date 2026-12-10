from i2pchat.protocol.block_transfer import (
    BLOCK_SIZE,
    BlockManifest,
    chunk_fits,
    decode_block_frame,
    encode_block_frame,
    manifest_is_acceptable,
    parse_want,
    plan_manifest,
    want_signal,
)


def test_manifest_roundtrip(tmp_path):
    path = tmp_path / "a.bin"
    path.write_bytes(b"x" * 100)
    manifest = plan_manifest(str(path), file_id="abc")
    parsed = BlockManifest.parse(manifest.wire())
    assert parsed is not None
    assert parsed.file_id == "abc"
    assert parsed.block_count == 1
    assert parsed.size == 100


def test_manifest_rejects_peer_geometry(tmp_path):
    path = tmp_path / "a.bin"
    path.write_bytes(b"x" * 100)
    manifest = plan_manifest(str(path))
    assert manifest_is_acceptable(manifest)
    assert chunk_fits(manifest, 0, 100)
    assert not chunk_fits(manifest, 1, 100)
    assert not chunk_fits(manifest, 0, BLOCK_SIZE)
    traversal = BlockManifest(
        file_id=manifest.file_id,
        name="../secret",
        size=100,
        block_size=BLOCK_SIZE,
        block_count=1,
    )
    assert not manifest_is_acceptable(traversal)
    hostile = BlockManifest(
        file_id=manifest.file_id,
        name=manifest.name,
        size=100,
        block_size=1,
        block_count=10**8,
    )
    assert not manifest_is_acceptable(hostile)
    hidden = BlockManifest(
        file_id=manifest.file_id,
        name=".bashrc",
        size=100,
        block_size=BLOCK_SIZE,
        block_count=1,
    )
    assert manifest_is_acceptable(hidden)


def test_block_frame_roundtrip():
    body = encode_block_frame("abc", 3, b"hello")
    decoded = decode_block_frame(body)
    assert decoded == ("abc", 3, b"hello")
    assert parse_want(want_signal("abc", 3)) == ("abc", 3)
