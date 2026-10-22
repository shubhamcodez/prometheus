"""Screen capture, crops, DPI mapping, and cheap visual hashes."""
from __future__ import annotations

import base64
import hashlib
import io
import threading
from dataclasses import dataclass
from typing import Optional

try:
    import mss
    import mss.tools

    HAS_MSS = True
except ImportError:
    HAS_MSS = False

try:
    from PIL import Image, ImageDraw, ImageFont

    HAS_PIL = True
except ImportError:
    HAS_PIL = False


@dataclass
class ScreenShot:
    """One capture in screenshot-pixel space, plus mapping to the OS mouse."""

    png: bytes
    width: int
    height: int
    mouse_scale_x: float = 1.0
    mouse_scale_y: float = 1.0
    origin_x: int = 0
    origin_y: int = 0
    image: Optional["Image.Image"] = None

    def png_bytes(self) -> bytes:
        """Full PNG. Encoded from the raw capture only when a caller asks for it."""
        if self.png:
            return self.png
        if self.image is not None:
            self.png = encode_png(self.image)
        return self.png

    @property
    def b64(self) -> str:
        return base64.b64encode(self.png_bytes()).decode("ascii")

    def to_mouse(self, x: float, y: float) -> tuple[int, int]:
        mx = int(round(float(x) * self.mouse_scale_x)) + int(self.origin_x)
        my = int(round(float(y) * self.mouse_scale_y)) + int(self.origin_y)
        return mx, my


def _mouse_size() -> tuple[int, int]:
    try:
        import pyautogui

        w, h = pyautogui.size()
        return int(w), int(h)
    except Exception:
        return 0, 0


def dpi_mouse_mapping(
    capture_w: int,
    capture_h: int,
    origin_x: int,
    origin_y: int,
    mouse_w: int = 0,
    mouse_h: int = 0,
) -> tuple[float, float, int, int]:
    """Map screenshot pixels → OS mouse space (logical pixels on DPI-scaled displays)."""
    sx = 1.0
    sy = 1.0
    if mouse_w > 0 and capture_w > 0:
        sx = float(mouse_w) / float(capture_w)
    if mouse_h > 0 and capture_h > 0:
        sy = float(mouse_h) / float(capture_h)
    sx = min(4.0, max(0.25, sx))
    sy = min(4.0, max(0.25, sy))
    if abs(sx - 1.0) < 0.02:
        sx = 1.0
    if abs(sy - 1.0) < 0.02:
        sy = 1.0
    ox = int(round(float(origin_x) * sx))
    oy = int(round(float(origin_y) * sy))
    return sx, sy, ox, oy


_GRAB_LOCK = threading.Lock()
_GRABBER = None


def _close_grabber() -> None:
    global _GRABBER
    grabber = _GRABBER
    _GRABBER = None
    if grabber is None:
        return
    try:
        grabber.close()
    except Exception:
        pass


def _grab_primary() -> tuple[dict, bytes, tuple[int, int]]:
    """Grab the primary display. Reuse one screen grabber across steps."""
    global _GRABBER
    error: Exception | None = None
    for _attempt in range(2):
        try:
            if _GRABBER is None:
                _GRABBER = mss.mss()
            sct = _GRABBER
            mons = sct.monitors
            mon = mons[1] if len(mons) > 1 else mons[0]
            shot = sct.grab(mon)
            return dict(mon), shot.rgb, shot.size
        except Exception as exc:
            error = exc
            _close_grabber()
    assert error is not None
    raise error


def capture_screen() -> ScreenShot:
    if not HAS_MSS:
        raise RuntimeError("mss not installed. pip install mss")
    with _GRAB_LOCK:
        mon, raw, size = _grab_primary()
    width = int(mon["width"])
    height = int(mon["height"])
    img = None
    png = b""
    if HAS_PIL and raw:
        img = Image.frombytes("RGB", size, raw)
    else:
        png = mss.tools.to_png(raw, size)
    left = int(mon.get("left") or 0)
    top = int(mon.get("top") or 0)
    mw, mh = _mouse_size()
    sx, sy, ox, oy = dpi_mouse_mapping(width, height, left, top, mw, mh)
    return ScreenShot(
        png=png,
        width=width,
        height=height,
        mouse_scale_x=sx,
        mouse_scale_y=sy,
        origin_x=ox,
        origin_y=oy,
        image=img,
    )


def decode_png(png: bytes) -> "Image.Image":
    if not HAS_PIL:
        raise RuntimeError("Pillow not installed")
    return Image.open(io.BytesIO(png)).convert("RGB")


def encode_png(img: "Image.Image") -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def zoom_around(png: bytes, cx: int, cy: int, side: int = 520) -> tuple[bytes, int, int]:
    """Crop a square around a screenshot point. Returns png and the crop's top-left."""
    return _zoom_image(decode_png(png), cx, cy, side, png)


def _zoom_image(
    img: "Image.Image",
    cx: int,
    cy: int,
    side: int,
    png: bytes,
) -> tuple[bytes, int, int]:
    width, height = img.size
    side = min(int(side), width, height)
    if side < 1:
        return png or encode_png(img), 0, 0
    left = max(0, min(int(cx) - side // 2, width - side))
    top = max(0, min(int(cy) - side // 2, height - side))
    return encode_png(img.crop((left, top, left + side, top + side))), left, top


def zoom_from_shot(shot: ScreenShot, cx: int, cy: int, side: int = 520) -> tuple[bytes, int, int]:
    if shot.image is not None:
        return _zoom_image(shot.image, cx, cy, side, b"")
    return zoom_around(shot.png, cx, cy, side)


def zoom_view(shot: ScreenShot, cx: int, cy: int, side: int = 520) -> tuple["Image.Image", int, int]:
    """Crop the capture that is already in memory. Does not encode it first."""
    img = shot.image if shot.image is not None else decode_png(shot.png_bytes())
    width, height = img.size
    side_px = min(int(side), width, height)
    if side_px < 1:
        return img, 0, 0
    left = max(0, min(int(cx) - side_px // 2, width - side_px))
    top = max(0, min(int(cy) - side_px // 2, height - side_px))
    return img.crop((left, top, left + side_px, top + side_px)), left, top


def vision_to_shot(
    x: float,
    y: float,
    scale_x: float,
    scale_y: float,
    origin: tuple[int, int] = (0, 0),
) -> tuple[float, float]:
    """Map a point in the image the model saw back to full screenshot pixels."""
    return float(x) * float(scale_x) + int(origin[0]), float(y) * float(scale_y) + int(origin[1])


def crop_image(shot: ScreenShot, x: int, y: int, w: int, h: int) -> "Image.Image":
    img = shot.image if shot.image is not None else decode_png(shot.png_bytes())
    x = max(0, min(int(x), shot.width - 1))
    y = max(0, min(int(y), shot.height - 1))
    w = max(8, min(int(w), shot.width - x))
    h = max(8, min(int(h), shot.height - y))
    return img.crop((x, y, x + w, y + h))


def crop_rect(shot: ScreenShot, x: int, y: int, w: int, h: int) -> bytes:
    return encode_png(crop_image(shot, x, y, w, h))


def _resize_image(img: "Image.Image", png: bytes, max_side: int) -> tuple[bytes, int, int, float, float]:
    w, h = img.size
    if max(w, h) <= max_side:
        return png or encode_png(img), w, h, 1.0, 1.0
    if w >= h:
        nw, nh = max_side, max(1, int(round(h * max_side / w)))
    else:
        nh, nw = max_side, max(1, int(round(w * max_side / h)))
    out = img.resize((nw, nh), Image.Resampling.LANCZOS)
    return encode_png(out), nw, nh, w / nw, h / nh


def resize_for_vision(png: bytes, max_side: int = 1280) -> tuple[bytes, int, int, float, float]:
    """Downscale for the VLM. Returns (png, w, h, scale_from_model_x, scale_from_model_y)."""
    return _resize_image(decode_png(png), png, max_side)


def vision_and_hash(png: bytes, max_side: int = 1280) -> tuple[bytes, int, int, float, float, str]:
    """Downscale and hash one decode of the same screenshot."""
    img = decode_png(png)
    return vision_from_image(img, max_side, png)


def vision_from_image(
    img: "Image.Image",
    max_side: int = 1280,
    png: bytes = b"",
) -> tuple[bytes, int, int, float, float, str]:
    """Downscale and hash a capture that is already decoded."""
    vis, w, h, sx, sy = _resize_image(img, png, max_side)
    return vis, w, h, sx, sy, _hash_image(img)


def vision_from_shot(shot: ScreenShot, max_side: int = 1280) -> tuple[bytes, int, int, float, float, str]:
    """Use the raw capture when it is still in memory, otherwise the PNG."""
    if shot.image is not None:
        return vision_from_image(shot.image, max_side, shot.png)
    return vision_and_hash(shot.png, max_side)


def ui_preview_b64(png: bytes, *, max_side: int = 1280) -> str:
    """Base64 of the downscaled screenshot the timeline shows."""
    vis, *_rest = resize_for_vision(png, max_side=max_side)
    return base64.b64encode(vis).decode("ascii")


def _hash_image(img: "Image.Image", grid: int = 24) -> str:
    small = img.convert("L").resize((grid, grid), Image.Resampling.BILINEAR)
    return hashlib.sha1(small.tobytes()).hexdigest()[:16]


def pixel_hash(png: bytes, *, grid: int = 24) -> str:
    """Tiny perceptual hash: downsample and digest. Stable across mild JPEG-like noise."""
    return _hash_image(decode_png(png), grid)


def shot_hash(shot: ScreenShot, grid: int = 24) -> str:
    if shot.image is not None:
        return _hash_image(shot.image, grid)
    return pixel_hash(shot.png, grid=grid)


def hashes_close(a: Optional[str], b: Optional[str]) -> bool:
    return bool(a and b and a == b)


def draw_board_grid(img: "Image.Image", white_at_bottom: bool = True) -> "Image.Image":
    """Copy a board crop and draw 8×8 lines plus rank and file labels."""
    labeled = img.copy()
    w, h = labeled.size
    draw = ImageDraw.Draw(labeled)
    try:
        font = ImageFont.truetype("arial.ttf", max(10, min(w, h) // 22))
    except Exception:
        font = ImageFont.load_default()
    cw, ch = w / 8.0, h / 8.0
    for i in range(9):
        x = int(round(i * cw))
        y = int(round(i * ch))
        draw.line([(x, 0), (x, h)], fill=(20, 20, 20), width=2)
        draw.line([(0, y), (w, y)], fill=(20, 20, 20), width=2)
    files = "abcdefgh" if white_at_bottom else "hgfedcba"
    ranks = "87654321" if white_at_bottom else "12345678"
    for i, lab in enumerate(files):
        draw.text((int((i + 0.08) * cw), int(h - ch * 0.28)), lab, fill=(255, 220, 40), font=font)
    for i, lab in enumerate(ranks):
        draw.text((int(0.06 * cw), int((i + 0.08) * ch)), lab, fill=(255, 220, 40), font=font)
    return labeled


def overlay_board_grid(png: bytes, white_at_bottom: bool = True) -> bytes:
    """Draw 8×8 lines and rank/file labels so the VLM can ground squares."""
    return encode_png(draw_board_grid(decode_png(png), white_at_bottom))


def cell_crop(board_png: bytes, square: str, white_at_bottom: bool) -> bytes:
    from .chess_geom import square_cell_px

    img = decode_png(board_png)
    w, h = img.size
    x0, y0, x1, y1 = square_cell_px(square, w, h, white_at_bottom, inset=0.12)
    return encode_png(img.crop((x0, y0, x1, y1)))
