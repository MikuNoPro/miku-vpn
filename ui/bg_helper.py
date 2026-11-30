"""Blurred & dimmed wallpaper background renderer for GEI VPN Tkinter UI."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional, Tuple

try:
    from PIL import Image, ImageFilter, ImageTk
    HAS_PIL = True
except Exception:
    HAS_PIL = False

from core.config import ASSETS_DIR


class BackgroundRenderer:
    """Loads, cover-crops, blurs, and dims the app wallpaper for crisp UI legibility."""

    def __init__(
        self,
        image_name: str = "bg_miku.jpg",
        blur_radius: float = 1.6,
        overlay_alpha: float = 0.56,
        card_overlay_alpha: float = 0.78,
        tint_rgb: Tuple[int, int, int] = (10, 15, 28),
    ) -> None:
        self.blur_radius = blur_radius
        self.overlay_alpha = overlay_alpha
        self.card_overlay_alpha = card_overlay_alpha
        self.tint_rgb = tint_rgb

        self._orig: Optional["Image.Image"] = None
        self._full_bg: Optional["Image.Image"] = None
        self._full_card_bg: Optional["Image.Image"] = None
        self._size: Tuple[int, int] = (0, 0)
        self._photo_cache: Dict[str, "ImageTk.PhotoImage"] = {}

        if HAS_PIL:
            img_path = self._find_image(image_name)
            if img_path and img_path.exists():
                try:
                    self._orig = Image.open(img_path).convert("RGB")
                except Exception:
                    self._orig = None

    @staticmethod
    def _find_image(image_name: str) -> Optional[Path]:
        p = ASSETS_DIR / image_name
        if p.exists():
            return p
        local = Path(__file__).resolve().parent.parent / "assets" / image_name
        if local.exists():
            return local
        return None

    @property
    def available(self) -> bool:
        return HAS_PIL and self._orig is not None

    def _cover_resize(self, img: "Image.Image", w: int, h: int) -> "Image.Image":
        iw, ih = img.size
        scale = max(w / iw, h / ih)
        nw = max(w, int(iw * scale))
        nh = max(h, int(ih * scale))
        resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
        # Center crop horizontally, slightly favor upper-middle vertically so face stays framed
        left = (nw - w) // 2
        top = max(0, min(nh - h, int((nh - h) * 0.35)))
        return resized.crop((left, top, left + w, top + h))

    def prepare(self, width: int, height: int) -> bool:
        """Prepare blurred + darkened full-window base layers for the given window size."""
        if not self.available or width < 50 or height < 50:
            return False
        if (width, height) == self._size and self._full_bg is not None:
            return True

        cropped = self._cover_resize(self._orig, width, height)
        blurred = cropped.filter(ImageFilter.GaussianBlur(radius=self.blur_radius))

        tint = Image.new("RGB", (width, height), self.tint_rgb)
        self._full_bg = Image.blend(blurred, tint, self.overlay_alpha)
        self._full_card_bg = Image.blend(blurred, tint, self.card_overlay_alpha)
        self._size = (width, height)
        self._photo_cache.clear()
        return True

    def get_slice(
        self,
        key: str,
        x: int,
        y: int,
        w: int,
        h: int,
        darker: bool = False,
    ) -> Optional["ImageTk.PhotoImage"]:
        """Return a coordinate-aligned PhotoImage slice of the wallpaper."""
        base = self._full_card_bg if darker else self._full_bg
        if base is None or w <= 0 or h <= 0:
            return None
        bw, bh = base.size
        x0 = max(0, min(x, bw - 1))
        y0 = max(0, min(y, bh - 1))
        x1 = max(x0 + 1, min(x + w, bw))
        y1 = max(y0 + 1, min(y + h, bh))
        cropped = base.crop((x0, y0, x1, y1))
        if cropped.size != (w, h):
            cropped = cropped.resize((w, h), Image.Resampling.BILINEAR)
        photo = ImageTk.PhotoImage(cropped)
        self._photo_cache[key] = photo
        return photo
