"""Screen and foreground window capture with smart resizing for local vs cloud VLMs."""

from __future__ import annotations

import io
from dataclasses import dataclass

import mss
from PIL import Image, ImageGrab

from skyfall.config import CaptureTarget, SkyfallConfig
from skyfall.privacy import PrivacyBlockedError, check_window_privacy
from skyfall.win32_utils import get_active_user_window_info, set_dpi_aware


@dataclass(frozen=True)
class CapturedFrame:
    """Captured screenshot together with window metadata and coordinate mapping."""

    png_bytes: bytes
    original_width: int
    original_height: int
    active_window: str
    process_name: str
    capture_origin: tuple[int, int]

    def prepare_for_vlm(self, max_side: int, quality: int = 85) -> tuple[bytes, str, int, int]:
        """Return resized JPEG bytes, mime type, width, and height for VLM inference."""
        return resize_image_bytes(self.png_bytes, max_side=max_side, quality=quality)


def resize_image_bytes(
    image_bytes: bytes,
    max_side: int,
    quality: int = 85,
) -> tuple[bytes, str, int, int]:
    """Resize an image preserving aspect ratio and encode as JPEG."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        width, height = rgb.size
        largest = max(width, height)
        if max_side > 0 and largest > max_side:
            scale = max_side / float(largest)
            new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
            rgb = rgb.resize(new_size, Image.Resampling.LANCZOS)
            width, height = rgb.size

        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue(), "image/jpeg", width, height


def capture_frame(
    config: SkyfallConfig,
    target: CaptureTarget | None = None,
    bypass_privacy: bool = False,
) -> CapturedFrame:
    """Capture 1 frame of the screen or active window after checking privacy rules."""
    set_dpi_aware()
    fg = get_active_user_window_info()

    if not bypass_privacy:
        privacy = check_window_privacy(fg.title, fg.process_name, config.privacy_blocklist)
        if not privacy.allowed:
            raise PrivacyBlockedError(
                f"Captura bloqueada pela regra de privacidade ({privacy.matched_rule!r}) "
                f"na janela '{fg.title}' ({fg.process_name})."
            )

    chosen_target = target or config.capture_target
    with mss.mss() as sct:
        if chosen_target == "window" and fg.rect is not None:
            left, top, right, bottom = fg.rect
            monitor = {
                "left": left,
                "top": top,
                "width": max(1, right - left),
                "height": max(1, bottom - top),
            }
            origin = (left, top)
        else:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            monitor = {
                "left": mon["left"],
                "top": mon["top"],
                "width": mon["width"],
                "height": mon["height"],
            }
            origin = (mon["left"], mon["top"])

        try:
            shot = sct.grab(monitor)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        except Exception:
            bbox = (
                monitor["left"],
                monitor["top"],
                monitor["left"] + monitor["width"],
                monitor["top"] + monitor["height"],
            )
            img = ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return CapturedFrame(
            png_bytes=buf.getvalue(),
            original_width=img.width,
            original_height=img.height,
            active_window=fg.title,
            process_name=fg.process_name,
            capture_origin=origin,
        )
