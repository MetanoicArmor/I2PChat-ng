from i2pchat.presentation.outbound_file_queue import (
    OutboundFileQueue,
    OutboundFileQueueItem,
    QueueItemState,
)


def _item(name: str, size: int, path: str = "/tmp/x") -> OutboundFileQueueItem:
    return OutboundFileQueueItem.new(
        local_path=f"{path}/{name}",
        display_name=name,
        size_bytes=size,
        as_image=False,
    )


def test_append_batch_sorted_by_size():
    q = OutboundFileQueue()
    q.append_batch([_item("big", 100), _item("small", 10)])
    assert [it.display_name for it in q.items] == ["small", "big"]


def test_second_batch_appended_after_first():
    q = OutboundFileQueue()
    q.append_batch([_item("a", 50)])
    q.append_batch([_item("z", 5), _item("m", 20)])
    assert [it.display_name for it in q.items] == ["a", "z", "m"]


def test_move_pending_reorders_tail_only():
    q = OutboundFileQueue()
    q.append_batch([_item("a", 1), _item("b", 2), _item("c", 3)])
    b = q.items[1]
    assert q.move_pending(b.id, 0)
    assert [it.display_name for it in q.items] == ["b", "a", "c"]


def test_retry_failed_returns_to_pending():
    q = OutboundFileQueue()
    q.append_batch([_item("a", 1)])
    it = q.items[0]
    it.state = QueueItemState.FAILED
    it.error = "timeout"
    ret = q.retry_failed(it.id)
    assert ret is not None
    assert it.state == QueueItemState.PENDING
    assert it.error == ""


def test_reorder_pending_from_drag():
    q = OutboundFileQueue()
    q.append_batch([_item("a", 1), _item("b", 2), _item("c", 3)])
    ids = [it.id for it in q.items]
    assert q.reorder_pending([ids[2], ids[0], ids[1]])
    assert [it.display_name for it in q.items] == ["c", "a", "b"]