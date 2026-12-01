"""Frosted glassmorphism wallpaper renderer for Miku VPN (ROG x Hatsune Miku Edition)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional, Tuple

try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageTk
    HAS_PIL = True
except Exception:
    HAS_PIL = False

from core.config import ASSETS_DIR


class BackgroundRenderer:
    """Produces frosted, color-graded wallpaper layers and rounded glass card panels."""

    def __init__(
        self,
        image_name: str = "bg_miku.jpg",
        blur_radius: float = 1.6,
        card_blur_radius: float = 9.0,
        overlay_alpha: float = 0.48,
        card_overlay_alpha: float = 0.72,
        tint_rgb: Tuple[int, int, int] = (8, 12, 24),
    ) -> None:
        self.blur_radius = blur_radius
        self.card_blur_radius = card_blur_radius
        self.overlay_alpha = overlay_alpha
        self.card_overlay_alpha = card_overlay_alpha
        self.tint_rgb = tint_rgb

        self._default_image_name = image_name
        self._orig: Optional["Image.Image"] = None
        self._full_bg: Optional["Image.Image"] = None
        self._full_card_bg: Optional["Image.Image"] = None
        self._size: Tuple[int, int] = (0, 0)
        self._photo_cache: Dict[str, "ImageTk.PhotoImage"] = {}

        if HAS_PIL:
            self.load_image(image_name)

    def load_image(self, path_or_name: str) -> bool:
        """Load either an absolute custom image path or a bundled asset name."""
        if not HAS_PIL:
            return False
        p = Path(path_or_name) if path_or_name else None
        if p and p.is_file():
            target = p
        else:
            target = self._find_image(path_or_name or self._default_image_name)
        if target and target.exists():
            try:
                self._orig = Image.open(target).convert("RGB")
                self._size = (0, 0)
                self._full_bg = None
                self._full_card_bg = None
                self._photo_cache.clear()
                return True
            except Exception:
                return False
        return False

    def set_style(self, blur_radius: float, overlay_alpha: float) -> None:
        self.blur_radius = max(0.0, min(blur_radius, 12.0))
        self.overlay_alpha = max(0.15, min(overlay_alpha, 0.85))
        self._size = (0, 0)
        self._full_bg = None
        self._full_card_bg = None
        self._photo_cache.clear()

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
        left = (nw - w) // 2
        top = max(0, min(nh - h, int((nh - h) * 0.28)))
        return resized.crop((left, top, left + w, top + h))

    def prepare(self, width: int, height: int) -> bool:
        """Prepare crisp blurred main background + deep frosted glass layer."""
        if not self.available or width < 50 or height < 50:
            return False
        if (width, height) == self._size and self._full_bg is not None:
            return True

        cropped = self._cover_resize(self._orig, width, height)
        # Slightly enhance color saturation so Miku teal & ROG pink pop softly behind glass
        vibrant = ImageEnhance.Color(cropped).enhance(1.12)

        main_blur = vibrant.filter(ImageFilter.GaussianBlur(radius=self.blur_radius))
        card_blur = vibrant.filter(ImageFilter.GaussianBlur(radius=self.card_blur_radius))

        tint = Image.new("RGB", (width, height), self.tint_rgb)
        self._full_bg = Image.blend(main_blur, tint, self.overlay_alpha)
        self._full_card_bg = Image.blend(card_blur, tint, self.card_overlay_alpha)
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
        border_color: Optional[Tuple[int, int, int]] = None,
        accent_top_color: Optional[Tuple[int, int, int]] = None,
    ) -> Optional["ImageTk.PhotoImage"]:
        """Return a coordinate-aligned PhotoImage slice with optional neon glass rim."""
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

        if border_color is not None or accent_top_color is not None:
            cropped = cropped.copy()
            draw = ImageDraw.Draw(cropped)
            if border_color is not None and w > 2 and h > 2:
                draw.rectangle((0, 0, w - 1, h - 1), outline=border_color, width=1)
            if accent_top_color is not None and w > 4:
                draw.rectangle((0, 0, w - 1, 2), fill=accent_top_color)

        photo = ImageTk.PhotoImage(cropped)
        self._photo_cache[key] = photo
        return photo


def create_tray_icon_image():
    """Generate a crisp 64x64 Miku Teal + ROG Pink neon icon for the Windows System Tray."""
    if not HAS_PIL:
        return None
    img = Image.new("RGBA", (64, 64), (8, 12, 24, 255))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=(12, 22, 40, 255), outline=(57, 197, 187, 255), width=4)
    d.arc((10, 10, 54, 54), start=190, end=330, fill=(255, 46, 136, 255), width=4)
    d.ellipse((20, 20, 44, 44), fill=(57, 197, 187, 255))
    d.ellipse((26, 26, 38, 38), fill=(8, 12, 24, 255))
    return img
