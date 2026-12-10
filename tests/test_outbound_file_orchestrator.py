import asyncio
from unittest.mock import AsyncMock

from i2pchat.presentation.outbound_file_orchestrator import OutboundFileOrchestrator
from i2pchat.presentation.outbound_file_queue import (
    OutboundFileQueueItem,
    QueueItemState,
)


def test_orchestrator_stores_message_id_from_send():
    async def _run() -> None:
        orch = OutboundFileOrchestrator(
            peer_id="peer1",
            send_file=AsyncMock(return_value=4242),
            ensure_live=AsyncMock(),
        )
        item = OutboundFileQueueItem.new(
            local_path="/tmp/a.txt",
            display_name="a.txt",
            size_bytes=10,
            as_image=False,
        )
        orch.enqueue_items([item])
        for _ in range(50):
            await asyncio.sleep(0.02)
            if item.message_id == "4242":
                break
        assert item.message_id == "4242"
        orch.on_delivery("4242", "delivered")

    asyncio.run(_run())


def test_on_send_progress_updates_during_awaiting_ack():
    orch = OutboundFileOrchestrator(
        peer_id="p",
        send_file=AsyncMock(return_value=1),
        ensure_live=AsyncMock(),
    )
    item = OutboundFileQueueItem.new(
        local_path="/x",
        display_name="doc.bin",
        size_bytes=1000,
        as_image=False,
    )
    item.state = QueueItemState.AWAITING_ACK
    orch.queue.items.append(item)
    orch.on_send_progress("doc.bin", 400, 1000)
    assert item.transferred_bytes == 400