"""Generate the printable A4 handwriting capture template with fiducial markers."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from .charset import (
    CELL_BORDER_COLOR,
    CELL_SPECS,
    CellSpec,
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
    TEMPLATE_V2_VERSION,
    TEMPLATE_VERSION,
    V2_DOT_CENTERS,
    V2_PAGE1_SPECS,
    V2_PAGE2_SPECS,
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


def _render_template_page(
    specs: list[CellSpec],
    title: str,
    instructions: str,
    tips: str,
    footer: str,
    num_dots: int,
    label_font_size: int = 24,
) -> Image.Image:
    img = Image.new("RGB", (PAGE_WIDTH, PAGE_HEIGHT), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    for cx, cy in MARKER_CENTERS.values():
        _draw_fiducial_marker(draw, cx, cy, MARKER_OUTER_SIZE)

    r = ORIENTATION_DOT_RADIUS
    for dx, dy in V2_DOT_CENTERS[:num_dots]:
        draw.ellipse([dx - r, dy - r, dx + r, dy + r], fill=(0, 0, 0))

    title_font = _load_font(42, bold=True)
    sub_font = _load_font(23, bold=False)
    label_font = _load_font(label_font_size, bold=True)
    footer_font = _load_font(21, bold=False)

    draw.text((PAGE_WIDTH // 2 + 40, 128), title, fill=(20, 20, 20), font=title_font, anchor="mm")
    draw.text((PAGE_WIDTH // 2, 198), instructions, fill=(75, 75, 75), font=sub_font, anchor="mm")
    draw.text((PAGE_WIDTH // 2, 238), tips, fill=(105, 105, 105), font=sub_font, anchor="mm")

    for spec in specs:
        label_h = spec.wy0 - spec.y0
        draw.rectangle([spec.x0, spec.y0, spec.x1, spec.wy0], fill=HEADER_BG_COLOR)
        draw.rectangle([spec.x0, spec.y0, spec.x1, spec.wy0], outline=CELL_BORDER_COLOR, width=2)
        draw.text(
            ((spec.x0 + spec.x1) // 2, spec.y0 + label_h // 2),
            spec.label,
            fill=(45, 45, 55),
            font=label_font,
            anchor="mm",
        )

        _draw_dashed_line(
            draw, spec.wx0 + 6, spec.wx1 - 6, spec.x_height_y, GUIDE_LINE_COLOR, width=2, dash_len=10, gap_len=10
        )
        draw.line([(spec.wx0 + 6, spec.baseline_y), (spec.wx1 - 6, spec.baseline_y)], fill=GUIDE_LINE_COLOR, width=2)
        draw.rectangle([spec.wx0, spec.wy0, spec.wx1, spec.wy1], outline=CELL_BORDER_COLOR, width=2)

    draw.text((PAGE_WIDTH // 2, PAGE_HEIGHT - 120), footer, fill=(110, 110, 110), font=footer_font, anchor="mm")
    return img


def generate_template_image() -> Image.Image:
    """Render the legacy single-page v1 300-DPI A4 template (100 cells)."""
    return _render_template_page(
        specs=CELL_SPECS,
        title="HANDWRITING CAPTURE TEMPLATE",
        instructions=(
            "Write one character per box in blue or black pen. Keep letters on the pink baseline, "
            "stay inside the box border, and do not mark the 4 corner squares."
        ),
        tips=(
            "Boxes marked #2 are extra variants for common letters. "
            "When scanning or photographing, include all 4 corner squares in the frame."
        ),
        footer=f"Template {TEMPLATE_VERSION}  |  A4 300 DPI  |  100 slots (82 unique + 18 variants)",
        num_dots=1,
        label_font_size=24,
    )


def generate_v2_template_pages() -> list[Image.Image]:
    """Render the 2-page v2 multi-variant template (4x lowercase, 2x uppercase, digits & punctuation)."""
    page1 = _render_template_page(
        specs=V2_PAGE1_SPECS,
        title="HANDWRITING TEMPLATE (PAGE 1 OF 2)",
        instructions=(
            "Write 4 slightly different natural versions of each lowercase letter (a-z). "
            "Keep letters on the pink baseline and stay inside each box."
        ),
        tips=(
            "Your app loops through variants 1 -> 2 -> 3 -> 4 -> 1 across every paragraph so repeated letters look real."
        ),
        footer=f"Template {TEMPLATE_V2_VERSION} Page 1/2  |  Lowercase a-z x 4 variants (104 cells)  |  A4 300 DPI",
        num_dots=2,
        label_font_size=21,
    )
    page2 = _render_template_page(
        specs=V2_PAGE2_SPECS,
        title="HANDWRITING TEMPLATE (PAGE 2 OF 2)",
        instructions=(
            "Write 2 slightly different versions of each uppercase letter (A-Z), plus digits (0-9) "
            "and punctuation marks."
        ),
        tips=(
            "Include all 4 corner squares when scanning or photographing. "
            "Upload both pages together as a 2-page PDF or two photos."
        ),
        footer=f"Template {TEMPLATE_V2_VERSION} Page 2/2  |  Uppercase A-Z x 2 + 0-9 + punctuation (82 cells)  |  A4 300 DPI",
        num_dots=3,
        label_font_size=23,
    )
    return [page1, page2]


def save_template(
    png_path: str | Path | None = None,
    pdf_path: str | Path | None = None,
) -> Image.Image:
    """Generate and optionally save the legacy v1 template as PNG and/or A4 PDF."""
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


def save_v2_template(
    pdf_path: str | Path | None = None,
    png_dir: str | Path | None = None,
) -> list[Image.Image]:
    """Generate and optionally save the 2-page v2 multi-variant template as PDF and/or PNGs."""
    pages = generate_v2_template_pages()

    if png_dir is not None:
        out_dir = Path(png_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        for idx, page in enumerate(pages, start=1):
            page.save(out_dir / f"handwriting_template_v2_page{idx}.png", format="PNG", dpi=(DPI, DPI))

    if pdf_path is not None:
        pdf_path = Path(pdf_path)
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pages[0].save(
            pdf_path,
            format="PDF",
            resolution=float(DPI),
            save_all=True,
            append_images=pages[1:],
        )

    return pages
