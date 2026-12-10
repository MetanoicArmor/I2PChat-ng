from i2pchat.presentation.format_bytes import format_transfer_bytes


def test_format_transfer_bytes():
    assert format_transfer_bytes(500) == "500 B"
    assert "KiB" in format_transfer_bytes(2048)
    assert "MiB" in format_transfer_bytes(2 * 1024 * 1024)