"""Human-readable byte sizes for transfer UI."""

from __future__ import annotations


def format_transfer_bytes(n: int) -> str:
    value = max(0, int(n))
    if value < 1024:
        return f"{value} B"
    kb = value / 1024.0
    if kb < 1024.0:
        return f"{kb:.1f} KiB"
    mb = kb / 1024.0
    if mb < 1024.0:
        return f"{mb:.2f} MiB"
    return f"{mb / 1024.0:.2f} GiB"