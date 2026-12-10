"""Outbound live file send queue (per peer): sort picks by size, strict sequential send."""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, field
from typing import Optional


class QueueItemState(enum.StrEnum):
    PENDING = "pending"
    SENDING = "sending"
    AWAITING_ACK = "awaiting_ack"
    DELIVERED_FLASH = "delivered_flash"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class OutboundFileQueueItem:
    id: str
    local_path: str
    display_name: str
    size_bytes: int
    as_image: bool
    state: QueueItemState = QueueItemState.PENDING
    message_id: str = ""
    error: str = ""
    transferred_bytes: int = 0

    @staticmethod
    def new(
        *,
        local_path: str,
        display_name: str,
        size_bytes: int,
        as_image: bool,
    ) -> OutboundFileQueueItem:
        return OutboundFileQueueItem(
            id=uuid.uuid4().hex,
            local_path=local_path,
            display_name=display_name,
            size_bytes=max(0, int(size_bytes)),
            as_image=bool(as_image),
        )


@dataclass
class OutboundFileQueue:
    """Per-peer queue; append_batch sorts only the new pick, then extends the tail."""

    items: list[OutboundFileQueueItem] = field(default_factory=list)

    def append_batch(
        self, batch: list[OutboundFileQueueItem]
    ) -> list[OutboundFileQueueItem]:
        if not batch:
            return []
        ordered = sorted(batch, key=lambda it: (it.size_bytes, it.display_name.lower()))
        self.items.extend(ordered)
        return ordered

    def active(self) -> Optional[OutboundFileQueueItem]:
        for it in self.items:
            if it.state in {
                QueueItemState.SENDING,
                QueueItemState.AWAITING_ACK,
                QueueItemState.DELIVERED_FLASH,
            }:
                return it
        return None

    def next_pending(self) -> Optional[OutboundFileQueueItem]:
        for it in self.items:
            if it.state == QueueItemState.PENDING:
                return it
        return None

    def pending_count_excluding_active(self) -> int:
        active_id = self.active().id if self.active() else ""
        return sum(
            1
            for it in self.items
            if it.state == QueueItemState.PENDING and it.id != active_id
        )

    def more_pending_after_active(self) -> int:
        """Pending items still waiting after the current send finishes."""
        seen_active = False
        count = 0
        for it in self.items:
            if it.state in {
                QueueItemState.SENDING,
                QueueItemState.AWAITING_ACK,
                QueueItemState.DELIVERED_FLASH,
            }:
                seen_active = True
                continue
            if seen_active and it.state == QueueItemState.PENDING:
                count += 1
        if not seen_active:
            return sum(1 for it in self.items if it.state == QueueItemState.PENDING)
        return count

    def find(self, item_id: str) -> Optional[OutboundFileQueueItem]:
        for it in self.items:
            if it.id == item_id:
                return it
        return None

    def cancel(self, item_id: str) -> Optional[OutboundFileQueueItem]:
        it = self.find(item_id)
        if it is None or it.state != QueueItemState.PENDING:
            return None
        it.state = QueueItemState.CANCELLED
        return it

    def retry_failed(self, item_id: str) -> Optional[OutboundFileQueueItem]:
        it = self.find(item_id)
        if it is None or it.state != QueueItemState.FAILED:
            return None
        it.state = QueueItemState.PENDING
        it.error = ""
        it.transferred_bytes = 0
        it.message_id = ""
        return it

    def dismiss_failed(self, item_id: str) -> Optional[OutboundFileQueueItem]:
        it = self.find(item_id)
        if it is None or it.state != QueueItemState.FAILED:
            return None
        it.state = QueueItemState.CANCELLED
        return it

    def reorder_pending(self, ordered_ids: list[str]) -> bool:
        """Replace pending tail order (active/sending rows stay fixed)."""
        pending = [it for it in self.items if it.state == QueueItemState.PENDING]
        if not pending or len(ordered_ids) != len(pending):
            return False
        by_id = {it.id: it for it in pending}
        if set(ordered_ids) != set(by_id):
            return False
        ordered = [by_id[i] for i in ordered_ids]
        rebuilt: list[OutboundFileQueueItem] = []
        pi = 0
        for it in self.items:
            if it.state == QueueItemState.PENDING:
                rebuilt.append(ordered[pi])
                pi += 1
            else:
                rebuilt.append(it)
        self.items = rebuilt
        return True

    def move_pending(self, item_id: str, new_index: int) -> bool:
        pending = [it for it in self.items if it.state == QueueItemState.PENDING]
        if not pending:
            return False
        moving = self.find(item_id)
        if moving is None or moving.state != QueueItemState.PENDING:
            return False
        try:
            old_i = pending.index(moving)
        except ValueError:
            return False
        new_index = max(0, min(new_index, len(pending) - 1))
        if old_i == new_index:
            return True
        pending.pop(old_i)
        pending.insert(new_index, moving)
        rebuilt: list[OutboundFileQueueItem] = []
        pi = 0
        for it in self.items:
            if it.state == QueueItemState.PENDING:
                rebuilt.append(pending[pi])
                pi += 1
            else:
                rebuilt.append(it)
        self.items = rebuilt
        return True

    def prune_finished(self, *, keep_delivered_flash: bool = True) -> None:
        keep: list[OutboundFileQueueItem] = []
        for it in self.items:
            if it.state == QueueItemState.DELIVERED_FLASH and keep_delivered_flash:
                keep.append(it)
            elif it.state in {QueueItemState.PENDING, QueueItemState.SENDING,
                              QueueItemState.AWAITING_ACK}:
                keep.append(it)
            elif it.state in {QueueItemState.FAILED}:
                keep.append(it)
        self.items = keep

    def is_idle(self) -> bool:
        return self.next_pending() is None and self.active() is None