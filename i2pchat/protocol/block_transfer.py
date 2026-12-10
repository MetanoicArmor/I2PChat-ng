"""Block file transfer: manifest, fixed-size chunks, and want/have by index.

Used when both peers advertised ``CAPS|blocks=1``. Otherwise the classic
``F``/``D``/``E`` file flow stays in place. Pictures are not a separate wire
type; they are files that may use either flow.
"""

from __future__ import annotations

import base64
import os
import re
import uuid
from dataclasses import dataclass, field

BLOCK_SIZE = 32_768
MAX_BLOCK_FILE_SIZE = 2 * 1024 * 1024 * 1024
_FILE_ID = re.compile(r"^[0-9a-fA-F]{8,64}$")


@dataclass
class BlockManifest:
    file_id: str
    name: str
    size: int
    block_size: int
    block_count: int
    source_path: str = ""

    def wire(self) -> str:
        return (
            f"BLOCK_MANIFEST|{self.file_id}|{self.name}|{self.size}|"
            f"{self.block_size}|{self.block_count}"
        )

    @staticmethod
    def parse(payload: str) -> BlockManifest | None:
        parts = payload.split("|")
        if len(parts) < 6 or parts[0] != "BLOCK_MANIFEST":
            return None
        try:
            return BlockManifest(
                file_id=parts[1],
                name=os.path.basename(parts[2]),
                size=int(parts[3]),
                block_size=int(parts[4]),
                block_count=int(parts[5]),
            )
        except ValueError:
            return None


@dataclass
class BlockFile:
    manifest: BlockManifest
    have: set[int] = field(default_factory=set)
    message_id: int = 0

    def first_missing(self) -> int | None:
        for index in range(self.manifest.block_count):
            if index not in self.have:
                return index
        return None

    def complete(self) -> bool:
        return self.manifest.block_count > 0 and len(self.have) >= self.manifest.block_count


def manifest_is_acceptable(manifest: BlockManifest) -> bool:
    """Reject a peer manifest that does not match the fixed block geometry."""
    if manifest.size < 0 or manifest.size > MAX_BLOCK_FILE_SIZE:
        return False
    if manifest.block_size != BLOCK_SIZE:
        return False
    if not manifest.name or manifest.name != os.path.basename(manifest.name):
        return False
    if len(manifest.name) > 200 or not _FILE_ID.fullmatch(manifest.file_id):
        return False
    expected = 1 if manifest.size == 0 else (manifest.size + BLOCK_SIZE - 1) // BLOCK_SIZE
    return manifest.block_count == expected


def chunk_fits(manifest: BlockManifest, index: int, length: int) -> bool:
    if index < 0 or length < 0 or not manifest_is_acceptable(manifest):
        return False
    if index >= manifest.block_count:
        return False
    if manifest.size == 0:
        return index == 0 and length == 0
    offset = index * manifest.block_size
    remaining = manifest.size - offset
    return length == min(manifest.block_size, remaining)


def plan_manifest(path: str, *, file_id: str = "") -> BlockManifest:
    size = os.path.getsize(path)
    count = max(1, (size + BLOCK_SIZE - 1) // BLOCK_SIZE) if size else 1
    return BlockManifest(
        file_id=file_id or uuid.uuid4().hex[:16],
        name=os.path.basename(path),
        size=size,
        block_size=BLOCK_SIZE,
        block_count=count,
        source_path=path,
    )


def read_block(path: str, index: int, *, block_size: int = BLOCK_SIZE) -> bytes:
    if index < 0 or block_size <= 0 or block_size > BLOCK_SIZE:
        return b""
    size = os.path.getsize(path)
    offset = index * block_size
    if offset > size or (size == 0 and index > 0):
        return b""
    with open(path, "rb") as handle:
        handle.seek(offset)
        if handle.tell() != offset:
            return b""
        return handle.read(min(block_size, size - offset))


def encode_block_frame(file_id: str, index: int, chunk: bytes) -> str:
    return f"{file_id}|{index}|{base64.b64encode(chunk).decode('ascii')}"


def decode_block_frame(body: str) -> tuple[str, int, bytes] | None:
    file_id, sep, rest = body.partition("|")
    index_text, sep2, b64 = rest.partition("|")
    if not sep or not sep2 or not file_id:
        return None
    try:
        return file_id, int(index_text), base64.b64decode(b64, validate=True)
    except (ValueError, Exception):
        return None


def want_signal(file_id: str, index: int) -> str:
    return f"BLOCK_WANT|{file_id}|{index}"


def parse_want(payload: str) -> tuple[str, int] | None:
    parts = payload.split("|")
    if len(parts) < 3 or parts[0] != "BLOCK_WANT":
        return None
    try:
        return parts[1], int(parts[2])
    except ValueError:
        return None
