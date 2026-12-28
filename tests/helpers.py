"""Shared synthetic fixtures and distortion helpers for accuracy testing."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Dict, Tuple

import cv2
import numpy as np
from docx import Document
from PIL import Image, ImageDraw, ImageFont

from handwriting.charset import ALL_SLOTS, CELL_SPECS
from handwriting.template_gen import generate_template_image

FONT_PATH = "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"
ITALIC_FONT_PATH = "/usr/share/fonts/truetype/ubuntu/Ubuntu-Italic[wdth,wght].ttf"


def _get_test_font(size: int = 128, path: str = FONT_PATH) -> ImageFont.ImageFont:
    if Path(path).exists():
        return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def fill_template_synthetic(
    ink_color: Tuple[int, int, int] = (20, 20, 24),
    font_size: int = 128,
    font_path: str = FONT_PATH,
    variant_offset: int = 0,
) -> tuple[Image.Image, Dict[int, np.ndarray]]:
    """Fill every cell of a fresh template with known ground-truth glyphs.

    Returns:
        (filled_template_rgb, gt_masks_by_cell_index)
        where each gt_mask is a bool array of shape (roi_h, roi_w) showing exact drawn ink.
    """
    tpl = generate_template_image()
    draw = ImageDraw.Draw(tpl)
    font = _get_test_font(font_size, font_path)
    gt_masks: Dict[int, np.ndarray] = {}

    for spec in CELL_SPECS:
        # Place character anchored cleanly on the exact cell baseline (anchor='ms' = middle-baseline)
        cx = (spec.rx0 + spec.rx1) // 2 + (variant_offset * 4 if spec.variant > 0 else 0)
        by = spec.baseline_y

        # Render into an isolated ROI mask first so we have exact ground truth pixels
        roi_w = spec.rx1 - spec.rx0
        roi_h = spec.ry1 - spec.ry0
        local_mask = Image.new("L", (roi_w, roi_h), 0)
        ldraw = ImageDraw.Draw(local_mask)
        ldraw.text(
            (cx - spec.rx0, by - spec.ry0),
            spec.char,
            fill=255,
            font=font,
            anchor="ms",
        )
        gt_masks[spec.index] = np.array(local_mask) > 40

        # Composite onto template using requested pen ink color
        draw.text((cx, by), spec.char, fill=ink_color, font=font, anchor="ms")

    return tpl, gt_masks


def apply_phone_photo_distortion(
    img: Image.Image,
    jpeg_quality: int = 78,
    shadow_strength: float = 0.38,
    noise_sigma: float = 4.0,
) -> Image.Image:
    """Simulate a realistic phone scan: perspective warp, uneven shadow, noise, and JPEG."""
    bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]

    # Put template onto a slightly darker desk background so corners remain well inside frame
    pad = 160
    canvas = np.full((h + 2 * pad, w + 2 * pad, 3), (175, 168, 158), dtype=np.uint8)
    canvas[pad : pad + h, pad : pad + w] = bgr
    ch, cw = canvas.shape[:2]

    # Moderate perspective warp simulating holding a phone at an angle
    src = np.array([[0, 0], [cw, 0], [cw, ch], [0, ch]], dtype=np.float32)
    dst = np.array(
        [
            [95, 70],
            [cw - 60, 125],
            [cw - 115, ch - 65],
            [50, ch - 110],
        ],
        dtype=np.float32,
    )
    mat = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(
        canvas,
        mat,
        (cw, ch),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(150, 145, 138),
    )

    # Diagonal shadow gradient across the page
    yy, xx = np.mgrid[0:ch, 0:cw].astype(np.float32)
    grad = 1.0 - shadow_strength * (0.65 * (xx / cw) + 0.35 * (yy / ch))
    lit = np.clip(warped.astype(np.float32) * grad[:, :, None], 0, 255)

    # Subtle sensor noise
    rng = np.random.default_rng(12345)
    noisy = np.clip(lit + rng.normal(0.0, noise_sigma, lit.shape), 0, 255).astype(np.uint8)

    # JPEG roundtrip compression
    rgb = cv2.cvtColor(noisy, cv2.COLOR_BGR2RGB)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="JPEG", quality=jpeg_quality)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def save_image_inside_docx(img: Image.Image, path: Path) -> Path:
    """Create a DOCX file containing `img` as an embedded image."""
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    doc = Document()
    doc.add_paragraph("My handwriting sample")
    doc.add_picture(buf)
    doc.save(path)
    return path
