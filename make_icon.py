"""Generate the WISP application icon set.

Run without arguments to draw the built-in WISP mark, or pass a square-ish
source PNG as ``argv[1]`` to build the same icon set from custom artwork.

Outputs in the repository root:
  - ``icon.png``     1024x1024 master (also used by README/specs)
  - ``image.png``    copy of the master used by documentation
  - ``wisp.ico``     Windows multi-size icon
  - ``WISP.icns``    macOS icon (PNG-based ICNS; no macOS-only tools needed)
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


RESAMPLE = Image.Resampling.LANCZOS


def _draw_wisp_mark(size: int = 1024) -> Image.Image:
    """Draw a self-contained WISP mark: a cyan will-o'-wisp flame over a W."""
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded dark night-blue tile with a soft vertical gradient.
    radius = int(s * 0.22)
    bg = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    bg_px = bg.load()
    top = (14, 24, 43)
    bottom = (8, 52, 68)
    for y in range(s):
        t = y / max(1, s - 1)
        r = int(top[0] + (bottom[0] - top[0]) * t)
        g = int(top[1] + (bottom[1] - top[1]) * t)
        b = int(top[2] + (bottom[2] - top[2]) * t)
        for x in range(s):
            bg_px[x, y] = (r, g, b, 255)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, s - 1, s - 1), radius=radius, fill=255
    )
    img.paste(bg, (0, 0), mask)
    draw = ImageDraw.Draw(img)

    # Subtle inner ring.
    ring = int(s * 0.045)
    draw.rounded_rectangle(
        (ring, ring, s - ring - 1, s - ring - 1),
        radius=int(radius * 0.85),
        outline=(92, 224, 236, 70),
        width=max(2, int(s * 0.008)),
    )

    # Soft glow behind the wisp.
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy = int(s * 0.5), int(s * 0.42)
    gd.ellipse(
        (cx - int(s * 0.30), cy - int(s * 0.32), cx + int(s * 0.30), cy + int(s * 0.34)),
        fill=(64, 232, 238, 95),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(int(s * 0.08)))
    img.alpha_composite(glow)

    # Will-o'-wisp flame: three layered teardrop shapes.
    draw = ImageDraw.Draw(img)

    def teardrop(color, scale: float, y_shift: float = 0.0) -> None:
        w = s * 0.20 * scale
        h = s * 0.32 * scale
        x0 = s * 0.5 - w
        x1 = s * 0.5 + w
        base_y = s * 0.58 + y_shift
        top_y = base_y - h
        draw.ellipse((x0, base_y - h * 0.62, x1, base_y + h * 0.05), fill=color)
        draw.polygon(
            [
                (s * 0.5, top_y),
                (s * 0.5 - w * 1.02, base_y - h * 0.24),
                (s * 0.5 - w * 0.35, base_y - h * 0.05),
                (s * 0.5 + w * 0.38, base_y - h * 0.12),
                (s * 0.5 + w * 0.95, base_y - h * 0.28),
            ],
            fill=color,
        )

    teardrop((40, 184, 206, 210), 1.18)
    teardrop((86, 226, 232, 245), 0.86, y_shift=s * 0.025)
    teardrop((232, 253, 250, 255), 0.50, y_shift=s * 0.055)

    # Bright core dot.
    r = int(s * 0.048)
    draw.ellipse((cx - r, int(s * 0.47) - r, cx + r, int(s * 0.47) + r), fill=(250, 255, 255, 255))

    # Stylised W under the wisp.
    wx0, wx1 = int(s * 0.28), int(s * 0.72)
    wy0, wy1 = int(s * 0.69), int(s * 0.82)
    mid = s * 0.5
    stroke = max(6, int(s * 0.036))
    pts = [
        (wx0, wy0),
        (wx0 + (wx1 - wx0) * 0.20, wy1),
        (mid, wy0 + (wy1 - wy0) * 0.42),
        (wx1 - (wx1 - wx0) * 0.20, wy1),
        (wx1, wy0),
    ]
    draw.line(pts, fill=(214, 247, 250, 235), width=stroke, joint="curve")
    for px, py in pts:
        rr = stroke // 2
        draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(214, 247, 250, 235))

    return img


def _write_icns(images: dict[str, Image.Image], path: Path) -> None:
    chunks: list[bytes] = []
    for icon_type, im in images.items():
        tmp = path.with_suffix(f".{icon_type}.png")
        im.save(tmp, format="PNG")
        data = tmp.read_bytes()
        tmp.unlink(missing_ok=True)
        chunks.append(icon_type.encode("ascii") + struct.pack(">I", len(data) + 8) + data)
    body = b"".join(chunks)
    path.write_bytes(b"icns" + struct.pack(">I", len(body) + 8) + body)


def make_icon() -> None:
    root = Path(__file__).parent
    src_name = sys.argv[1] if len(sys.argv) > 1 else ""
    if src_name:
        src = root / src_name
        if not src.exists():
            raise SystemExit(f"source image not found: {src}")
        img = Image.open(src).convert("RGBA")
        w, h = img.size
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        master = img.crop((left, top, left + side, top + side))
    else:
        master = _draw_wisp_mark(1024)

    def downscale(side: int) -> Image.Image:
        if side == master.width:
            return master.copy()
        return master.resize((side, side), RESAMPLE)

    icon_1024 = downscale(1024)
    out_icon = root / "icon.png"
    icon_1024.save(out_icon)
    print("saved", out_icon)
    shutil.copy2(out_icon, root / "image.png")
    print("saved", root / "image.png")

    out_ico = root / "wisp.ico"
    icon_1024.save(
        out_ico,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("saved", out_ico)

    out_icns = root / "WISP.icns"
    icns_images = {
        "icp4": downscale(16),
        "icp5": downscale(32),
        "icp6": downscale(64),
        "ic07": downscale(128),
        "ic08": downscale(256),
        "ic09": downscale(512),
        "ic10": downscale(1024),
    }
    _write_icns(icns_images, out_icns)
    print("saved", out_icns)

    # On macOS also try iconutil when present for an Apple-native icon.
    iconutil = shutil.which("iconutil")
    if iconutil:
        iconset = root / "WISP.iconset"
        iconset.mkdir(exist_ok=True)
        for s in (16, 32, 128, 256, 512):
            downscale(s).save(iconset / f"icon_{s}x{s}.png")
            downscale(s * 2).save(iconset / f"icon_{s}x{s}@2x.png")
        subprocess.run(
            [iconutil, "-c", "icns", str(iconset), "-o", str(out_icns)],
            check=True,
        )
        for p in iconset.glob("*.png"):
            p.unlink(missing_ok=True)
        iconset.rmdir()
        print("saved (iconutil)", out_icns)


if __name__ == "__main__":
    try:
        make_icon()
    except Exception as exc:
        raise SystemExit(f"make_icon failed: {exc}") from exc
