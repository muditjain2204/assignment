"""Generate the printable A4 handwriting capture template with fiducial markers."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from .charset import (
    CELL_BORDER_COLOR,
    CELL_SPECS,
    DPI,
    GUIDE_LINE_COLOR,
    HEADER_BG_COLOR,
    LABEL_HEIGHT,
    MARKER_CENTERS,
    MARKER_OUTER_SIZE,
    ORIENTATION_DOT_CENTER,
    ORIENTATION_DOT_RADIUS,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    TEMPLATE_VERSION,
)

_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf",
]


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES if bold else _FONT_CANDIDATES[1:] + _FONT_CANDIDATES[:1]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _draw_fiducial_marker(draw: ImageDraw.ImageDraw, cx: int, cy: int, outer_size: int) -> None:
    """Draw a 3-layer concentric square finder pattern (black / white / black)."""
    half_o = outer_size // 2
    half_m = round(outer_size * 0.66 / 2)
    half_i = round(outer_size * 0.34 / 2)

    draw.rectangle([cx - half_o, cy - half_o, cx + half_o, cy + half_o], fill=(0, 0, 0))
    draw.rectangle([cx - half_m, cy - half_m, cx + half_m, cy + half_m], fill=(255, 255, 255))
    draw.rectangle([cx - half_i, cy - half_i, cx + half_i, cy + half_i], fill=(0, 0, 0))


def _draw_dashed_line(
    draw: ImageDraw.ImageDraw,
    x0: int,
    x1: int,
    y: int,
    color: tuple[int, int, int],
    width: int = 2,
    dash_len: int = 12,
    gap_len: int = 10,
) -> None:
    x = x0
    while x < x1:
        end_x = min(x + dash_len, x1)
        draw.line([(x, y), (end_x, y)], fill=color, width=width)
        x += dash_len + gap_len


def generate_template_image() -> Image.Image:
    """Render the canonical 300-DPI A4 handwriting template as an RGB PIL Image."""
    img = Image.new("RGB", (PAGE_WIDTH, PAGE_HEIGHT), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    # 1. Corner fiducial markers + top-left orientation dot
    for cx, cy in MARKER_CENTERS.values():
        _draw_fiducial_marker(draw, cx, cy, MARKER_OUTER_SIZE)

    odx, ody = ORIENTATION_DOT_CENTER
    r = ORIENTATION_DOT_RADIUS
    draw.ellipse([odx - r, ody - r, odx + r, ody + r], fill=(0, 0, 0))

    # 2. Title & instructions header (placed strictly above the grid)
    title_font = _load_font(44, bold=True)
    sub_font = _load_font(24, bold=False)
    label_font = _load_font(24, bold=True)
    footer_font = _load_font(22, bold=False)

    title = "HANDWRITING CAPTURE TEMPLATE"
    draw.text((PAGE_WIDTH // 2, 130), title, fill=(20, 20, 20), font=title_font, anchor="mm")

    instructions = (
        "Write one character per box in blue or black pen. Keep letters on the pink baseline, "
        "stay inside the box border, and do not mark the 4 corner squares."
    )
    draw.text((PAGE_WIDTH // 2, 200), instructions, fill=(75, 75, 75), font=sub_font, anchor="mm")

    tips = (
        "Boxes marked #2 are extra variants for common letters. "
        "When scanning or photographing, include all 4 corner squares in the frame."
    )
    draw.text((PAGE_WIDTH // 2, 240), tips, fill=(105, 105, 105), font=sub_font, anchor="mm")

    # 3. Draw all 100 cells
    for spec in CELL_SPECS:
        # Label header strip (completely outside glyph extraction ROI)
        draw.rectangle([spec.x0, spec.y0, spec.x1, spec.y0 + LABEL_HEIGHT], fill=HEADER_BG_COLOR)
        draw.rectangle([spec.x0, spec.y0, spec.x1, spec.y0 + LABEL_HEIGHT], outline=CELL_BORDER_COLOR, width=2)
        draw.text(
            ((spec.x0 + spec.x1) // 2, spec.y0 + LABEL_HEIGHT // 2),
            spec.label,
            fill=(45, 45, 55),
            font=label_font,
            anchor="mm",
        )

        # Writable box guides (faint rose so blue & black ink remain untouched)
        _draw_dashed_line(draw, spec.wx0 + 6, spec.wx1 - 6, spec.x_height_y, GUIDE_LINE_COLOR, width=2, dash_len=10, gap_len=10)
        draw.line([(spec.wx0 + 6, spec.baseline_y), (spec.wx1 - 6, spec.baseline_y)], fill=GUIDE_LINE_COLOR, width=2)

        # Writable box border
        draw.rectangle([spec.wx0, spec.wy0, spec.wx1, spec.wy1], outline=CELL_BORDER_COLOR, width=2)

    # 4. Footer
    footer = f"Template {TEMPLATE_VERSION}  |  A4 300 DPI  |  100 slots (82 unique + 18 variants)"
    draw.text((PAGE_WIDTH // 2, PAGE_HEIGHT - 120), footer, fill=(110, 110, 110), font=footer_font, anchor="mm")

    return img


def save_template(
    png_path: str | Path | None = None,
    pdf_path: str | Path | None = None,
) -> Image.Image:
    """Generate and optionally save the template as PNG and/or exact A4 PDF."""
    img = generate_template_image()

    if png_path is not None:
        png_path = Path(png_path)
        png_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(png_path, format="PNG", dpi=(DPI, DPI))

    if pdf_path is not None:
        pdf_path = Path(pdf_path)
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(pdf_path, format="PDF", resolution=float(DPI))

    return img
