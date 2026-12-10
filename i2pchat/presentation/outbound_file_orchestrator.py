"""Async worker: one pending file at a time, wait for peer FILE_ACK before the next."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Awaitable, Callable, Optional

from i2pchat.presentation.outbound_file_queue import (
    OutboundFileQueue,
    OutboundFileQueueItem,
    QueueItemState,
)

logger = logging.getLogger(__name__)

ACK_WAIT_SEC = 60 * 30
DELIVERED_FLASH_SEC = 1.5

SendFileFn = Callable[[str, bool], Awaitable[Optional[int]]]
AbortFileFn = Callable[[], Awaitable[None]]
EnsureLiveFn = Callable[[], Awaitable[None]]
CancelEpochFn = Callable[[], int]
OnItemDoneFn = Callable[[OutboundFileQueueItem], None]


class OutboundFileOrchestrator:
    def __init__(
        self,
        *,
        peer_id: str,
        send_file: SendFileFn,
        ensure_live: EnsureLiveFn,
        abort_file: Optional[AbortFileFn] = None,
        cancel_epoch: Optional[CancelEpochFn] = None,
        armed_epoch: Optional[dict[str, Optional[int]]] = None,
        on_queue_changed: Optional[Callable[[OutboundFileQueue], None]] = None,
        on_item_done: Optional[OnItemDoneFn] = None,
    ) -> None:
        self.peer_id = peer_id
        self.queue = OutboundFileQueue()
        self._send_file = send_file
        self._ensure_live = ensure_live
        self._abort_file = abort_file
        self._cancel_epoch = cancel_epoch
        self._armed_epoch = armed_epoch
        self._on_queue_changed = on_queue_changed
        self._on_item_done = on_item_done
        self._task: Optional[asyncio.Task[None]] = None
        self._ack_waiters: dict[str, asyncio.Future[None]] = {}
        self._name_waiters: dict[str, asyncio.Future[None]] = {}
        self._stop = False

    def notify(self) -> None:
        if self._on_queue_changed:
            self._on_queue_changed(self.queue)

    def enqueue_items(self, items: list[OutboundFileQueueItem]) -> None:
        self.queue.append_batch(items)
        self.notify()
        self._ensure_worker()

    def on_delivery(self, message_id: str, delivery_state: str) -> None:
        mid = (message_id or "").strip()
        if not mid:
            return
        if delivery_state.lower() not in {"delivered", "delivery_state_delivered"}:
            return
        fut = self._ack_waiters.pop(mid, None)
        if fut is not None and not fut.done():
            fut.set_result(None)

    def on_file_delivered(self, filename: str) -> None:
        base = os.path.basename((filename or "").strip())
        if not base:
            return
        fut = self._name_waiters.pop(base, None)
        if fut is not None and not fut.done():
            fut.set_result(None)

    def cancel_pending(self, item_id: str) -> Optional[OutboundFileQueueItem]:
        it = self.queue.cancel(item_id)
        if it is not None:
            self.queue.prune_finished(keep_delivered_flash=False)
            self.notify()
        return it

    def retry_failed(self, item_id: str) -> bool:
        it = self.queue.retry_failed(item_id)
        if it is None:
            return False
        self.notify()
        self._ensure_worker()
        return True

    def dismiss_failed(self, item_id: str) -> bool:
        it = self.queue.dismiss_failed(item_id)
        if it is None:
            return False
        self.queue.prune_finished(keep_delivered_flash=False)
        self.notify()
        return True

    def move_pending(self, item_id: str, new_index: int) -> bool:
        ok = self.queue.move_pending(item_id, new_index)
        if ok:
            self.notify()
        return ok

    def reorder_pending(self, ordered_ids: list[str]) -> bool:
        ok = self.queue.reorder_pending(ordered_ids)
        if ok:
            self.notify()
        return ok

    def on_send_progress(self, filename: str, received: int, size: int) -> None:
        active = self.queue.active()
        if active is None or active.state not in {
            QueueItemState.SENDING,
            QueueItemState.AWAITING_ACK,
        }:
            return
        base = os.path.basename((filename or "").strip())
        if base and base != active.display_name and active.display_name not in filename:
            return
        if size > 0:
            active.transferred_bytes = max(0, min(int(received), int(size)))
        self.notify()

    async def abort_active(self) -> None:
        if self._abort_file is not None:
            try:
                await self._abort_file()
            except Exception:
                logger.debug("abort_file failed", exc_info=True)
        active = self.queue.active()
        if active is not None:
            active.state = QueueItemState.FAILED
            active.error = "cancelled"
        self.notify()

    def shutdown(self) -> None:
        self._stop = True
        if self._task is not None and not self._task.done():
            self._task.cancel()

    def _ensure_worker(self) -> None:
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._task = loop.create_task(self._run())

    async def _wait_name_ack(self, display_name: str) -> bool:
        base = os.path.basename((display_name or "").strip())
        if not base:
            return False
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()
        self._name_waiters[base] = fut
        try:
            await asyncio.wait_for(fut, timeout=ACK_WAIT_SEC)
            return True
        except asyncio.TimeoutError:
            self._name_waiters.pop(base, None)
            return False

    async def _wait_ack(self, message_id: str) -> bool:
        mid = (message_id or "").strip()
        if not mid:
            return False
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()
        self._ack_waiters[mid] = fut
        try:
            await asyncio.wait_for(fut, timeout=ACK_WAIT_SEC)
            return True
        except asyncio.TimeoutError:
            self._ack_waiters.pop(mid, None)
            return False

    async def _run(self) -> None:
        try:
            while not self._stop:
                item = self.queue.next_pending()
                if item is None:
                    return
                item.state = QueueItemState.SENDING
                item.transferred_bytes = 0
                self.notify()
                try:
                    epoch = self._cancel_epoch() if self._cancel_epoch is not None else None
                    if self._armed_epoch is not None:
                        self._armed_epoch["value"] = epoch
                    await self._ensure_live()
                    if epoch is not None and self._cancel_epoch is not None and self._cancel_epoch() != epoch:
                        item.state = QueueItemState.FAILED
                        item.error = "cancelled"
                        self.notify()
                        continue
                    mid = await self._send_file(item.local_path, item.as_image)
                    if mid is None:
                        raise RuntimeError("file send failed")
                    if mid > 0:
                        item.message_id = str(mid)
                except Exception as exc:
                    item.state = QueueItemState.FAILED
                    item.error = str(exc)
                    self.notify()
                    continue
                item.state = QueueItemState.AWAITING_ACK
                self.notify()
                ok = False
                if item.message_id:
                    ok = await self._wait_ack(item.message_id)
                if not ok:
                    ok = await self._wait_name_ack(item.display_name)
                if not ok:
                    item.state = QueueItemState.FAILED
                    item.error = "delivery ack timeout"
                    self.notify()
                    continue
                item.state = QueueItemState.DELIVERED_FLASH
                self.notify()
                await asyncio.sleep(DELIVERED_FLASH_SEC)
                done_item = item
                item.state = QueueItemState.CANCELLED
                self.queue.prune_finished(keep_delivered_flash=False)
                self.notify()
                if self._on_item_done is not None:
                    try:
                        self._on_item_done(done_item)
                    except Exception:
                        logger.debug("on_item_done failed", exc_info=True)
        except asyncio.CancelledError:
            return


def sort_pick_paths(paths: list[str], *, size_of: Callable[[str], int]) -> list[str]:
    return sorted(paths, key=lambda p: (size_of(p), os.path.basename(p).lower()))