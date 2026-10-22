"""Generate Tauri PNG/ICO/ICNS icons from frontend/public/Prometheus.jpg.

The mark is a circle. Corners outside that disc are transparent.
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontend" / "public" / "Prometheus.jpg"
OUT = ROOT / "src-tauri" / "icons"


def circle_mask(size: int) -> Image.Image:
    """Antialiased disc. The ellipse is inset by half a pixel so the edge stays inside the canvas."""
    scale = 4
    big = Image.new("L", (size * scale, size * scale), 0)
    ImageDraw.Draw(big).ellipse((1, 1, size * scale - 2, size * scale - 2), fill=255)
    return big.resize((size, size), Image.Resampling.LANCZOS)


def as_circle(img: Image.Image) -> Image.Image:
    img = img.convert("RGBA")
    img.putalpha(circle_mask(img.width))
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    img = as_circle(Image.open(SRC))
    img.save(ROOT / "frontend" / "public" / "Prometheus.png")
    img.save(ROOT / "frontend" / "public" / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    for size, name in (
        (32, "32x32.png"),
        (128, "128x128.png"),
        (256, "128x128@2x.png"),
        (256, "icon.png"),
    ):
        img.resize((size, size), Image.Resampling.LANCZOS).save(OUT / name)
    ico_sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    img.save(OUT / "icon.ico", sizes=ico_sizes)
    write_icns(img, OUT / "icon.icns")
    print(f"Wrote icons in {OUT}")


def write_icns(img: Image.Image, path: Path) -> None:
    """PNG-backed .icns. macOS reads these types without iconutil."""
    chunks = b""
    for size, tag in (
        (16, b"icp4"),
        (32, b"icp5"),
        (64, b"icp6"),
        (128, b"ic07"),
        (256, b"ic08"),
        (512, b"ic09"),
        (1024, b"ic10"),
    ):
        buf = io.BytesIO()
        img.resize((size, size), Image.Resampling.LANCZOS).save(buf, format="PNG")
        png = buf.getvalue()
        chunks += tag + (len(png) + 8).to_bytes(4, "big") + png
    path.write_bytes(b"icns" + (len(chunks) + 8).to_bytes(4, "big") + chunks)


if __name__ == "__main__":
    main()
