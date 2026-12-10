"""Persist per-peer pending outbound file picks (paths must still exist on disk)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from i2pchat.presentation.outbound_file_queue import (
    OutboundFileQueueItem,
    QueueItemState,
)


@dataclass(frozen=True)
class StoredQueueItem:
    local_path: str
    display_name: str
    size_bytes: int
    as_image: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "local_path": self.local_path,
            "display_name": self.display_name,
            "size_bytes": self.size_bytes,
            "as_image": self.as_image,
        }

    @staticmethod
    def from_json(raw: dict[str, Any]) -> StoredQueueItem | None:
        path = str(raw.get("local_path", "")).strip()
        if not path:
            return None
        return StoredQueueItem(
            local_path=path,
            display_name=str(raw.get("display_name") or os.path.basename(path)),
            size_bytes=max(0, int(raw.get("size_bytes", 0))),
            as_image=bool(raw.get("as_image")),
        )


def queue_store_path(root: Path, peer: str) -> Path:
    safe = peer.replace("/", "_").replace("\\", "_")
    return root / "outbound_queues" / f"{safe}.json"


def save_pending_queue(root: Path, peer: str, items: list[OutboundFileQueueItem]) -> None:
    pending = [
        StoredQueueItem(
            local_path=it.local_path,
            display_name=it.display_name,
            size_bytes=it.size_bytes,
            as_image=it.as_image,
        )
        for it in items
        if it.state == QueueItemState.PENDING
    ]
    path = queue_store_path(root, peer)
    if not pending:
        if path.is_file():
            path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"peer": peer, "items": [p.to_json() for p in pending]}, indent=2),
        encoding="utf-8",
    )


def load_pending_queue(root: Path, peer: str) -> list[OutboundFileQueueItem]:
    path = queue_store_path(root, peer)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    out: list[OutboundFileQueueItem] = []
    for raw in data.get("items", []):
        if not isinstance(raw, dict):
            continue
        stored = StoredQueueItem.from_json(raw)
        if stored is None or not os.path.isfile(stored.local_path):
            continue
        out.append(
            OutboundFileQueueItem.new(
                local_path=stored.local_path,
                display_name=stored.display_name,
                size_bytes=stored.size_bytes,
                as_image=stored.as_image,
            )
        )
    return out