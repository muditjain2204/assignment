"""Canonical character set and exact A4 template geometry specification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

# A4 at 300 DPI (ISO 216: 210mm x 297mm)
PAGE_WIDTH = 2480
PAGE_HEIGHT = 3508
DPI = 300

# Template grid dimensions
GRID_COLS = 10
GRID_ROWS = 10
TOTAL_CELLS = GRID_COLS * GRID_ROWS  # 100

# Corner fiducial markers (nested concentric square finder patterns)
# Centers are placed symmetrically inside the page margin.
MARKER_MARGIN = 120
MARKER_OUTER_SIZE = 120  # Outer black square width/height in pixels

MARKER_CENTERS: dict[str, tuple[int, int]] = {
    "tl": (MARKER_MARGIN, MARKER_MARGIN),
    "tr": (PAGE_WIDTH - MARKER_MARGIN, MARKER_MARGIN),
    "br": (PAGE_WIDTH - MARKER_MARGIN, PAGE_HEIGHT - MARKER_MARGIN),
    "bl": (MARKER_MARGIN, PAGE_HEIGHT - MARKER_MARGIN),
}

# Small solid orientation dot near the top-left marker ONLY, inside the page.
# Used to detect 90/180/270 degree rotations unambiguously.
ORIENTATION_DOT_OFFSET = (108, 0)  # relative to TL marker center -> (228, 120)
ORIENTATION_DOT_RADIUS = 20
ORIENTATION_DOT_CENTER = (
    MARKER_CENTERS["tl"][0] + ORIENTATION_DOT_OFFSET[0],
    MARKER_CENTERS["tl"][1] + ORIENTATION_DOT_OFFSET[1],
)

# Grid outer bounding box (strictly inside markers and header/footer)
GRID_LEFT = 140
GRID_TOP = 310
GRID_RIGHT = PAGE_WIDTH - 140  # 2340 -> width 2200
GRID_BOTTOM = PAGE_HEIGHT - 190  # 3318 -> height 3008

CELL_GAP_X = 20
CELL_GAP_Y = 22

CELL_WIDTH = (GRID_RIGHT - GRID_LEFT - CELL_GAP_X * (GRID_COLS - 1)) // GRID_COLS  # 202
CELL_HEIGHT = (GRID_BOTTOM - GRID_TOP - CELL_GAP_Y * (GRID_ROWS - 1)) // GRID_ROWS  # 281

# Inside each cell:
#   [0 .. LABEL_HEIGHT)              -> printed label strip (excluded from glyph ROI)
#   [LABEL_HEIGHT .. CELL_HEIGHT)    -> writable box (border drawn here)
LABEL_HEIGHT = 48
WRITE_BORDER_INSET = 6  # crop strictly inside border line to guarantee zero border leakage
GUIDE_LINE_COLOR = (232, 200, 200)  # Soft pale rose: visible to human eye, easy to suppress without hurting blue or black pen ink
CELL_BORDER_COLOR = (195, 195, 195)
HEADER_BG_COLOR = (245, 245, 248)

# Baseline & x-height positions expressed as fraction of writable height
# (writable box = [LABEL_HEIGHT, CELL_HEIGHT))
BASELINE_FRACTION = 0.72
X_HEIGHT_FRACTION = 0.40
ASCENDER_FRACTION = 0.14
DESCENDER_FRACTION = 0.92

# Template version identifier (embedded in footer/metadata)
TEMPLATE_VERSION = "v1"

LOWERCASE = list("abcdefghijklmnopqrstuvwxyz")
UPPERCASE = list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
DIGITS = list("0123456789")
PUNCTUATION = [".", ",", "?", "!", ":", ";", "'", '"', "-", "(", ")", "/", "&", "+", "=", "%", "@", "#", "*", "_"]
# Extra 2nd-variant slots for the 18 most common English letters (fills 100 cells neatly)
EXTRA_VARIANTS = list("etaoinshrdlcumwfgy")

ALL_SLOTS: List[str] = LOWERCASE + UPPERCASE + DIGITS + PUNCTUATION + EXTRA_VARIANTS
assert len(ALL_SLOTS) == TOTAL_CELLS, f"Expected {TOTAL_CELLS} slots, got {len(ALL_SLOTS)}"


@dataclass(frozen=True)
class CellSpec:
    index: int
    row: int
    col: int
    char: str
    variant: int  # 0-based variant index within this template sheet
    # Outer cell rectangle (including label strip)
    x0: int
    y0: int
    x1: int
    y1: int
    # Writable box rectangle (excluding label strip)
    wx0: int
    wy0: int
    wx1: int
    wy1: int
    # Exact ROI cropped for ink extraction (strictly inside borders)
    rx0: int
    ry0: int
    rx1: int
    ry1: int
    # Baseline & x-height Y coordinates in full-page canonical coordinates
    baseline_y: int
    x_height_y: int
    # Baseline & x-height Y coordinates relative to the cropped ROI (ry0)
    roi_baseline_y: int
    roi_x_height_y: int

    @property
    def label(self) -> str:
        """Human-friendly label printed in the cell header."""
        special = {
            " ": "sp",
            ".": ". (dot)",
            ",": ", (comma)",
            "'": "' (apos)",
            '"': '" (quote)',
            "-": "- (dash)",
            "_": "_ (under)",
            ":": ": (colon)",
            ";": "; (semi)",
        }
        base = special.get(self.char, self.char)
        if self.variant > 0:
            return f"{base} #{self.variant + 1}"
        return base


def build_cell_specs() -> List[CellSpec]:
    """Return exact geometry specs for all 100 template cells."""
    specs: List[CellSpec] = []
    seen_counts: dict[str, int] = {}

    for idx, ch in enumerate(ALL_SLOTS):
        row = idx // GRID_COLS
        col = idx % GRID_COLS
        variant = seen_counts.get(ch, 0)
        seen_counts[ch] = variant + 1

        x0 = GRID_LEFT + col * (CELL_WIDTH + CELL_GAP_X)
        y0 = GRID_TOP + row * (CELL_HEIGHT + CELL_GAP_Y)
        x1 = x0 + CELL_WIDTH
        y1 = y0 + CELL_HEIGHT

        wx0 = x0
        wy0 = y0 + LABEL_HEIGHT
        wx1 = x1
        wy1 = y1
        wh = wy1 - wy0

        rx0 = wx0 + WRITE_BORDER_INSET
        ry0 = wy0 + WRITE_BORDER_INSET
        rx1 = wx1 - WRITE_BORDER_INSET
        ry1 = wy1 - WRITE_BORDER_INSET

        baseline_y = wy0 + round(wh * BASELINE_FRACTION)
        x_height_y = wy0 + round(wh * X_HEIGHT_FRACTION)

        specs.append(
            CellSpec(
                index=idx,
                row=row,
                col=col,
                char=ch,
                variant=variant,
                x0=x0,
                y0=y0,
                x1=x1,
                y1=y1,
                wx0=wx0,
                wy0=wy0,
                wx1=wx1,
                wy1=wy1,
                rx0=rx0,
                ry0=ry0,
                rx1=rx1,
                ry1=ry1,
                baseline_y=baseline_y,
                x_height_y=x_height_y,
                roi_baseline_y=baseline_y - ry0,
                roi_x_height_y=x_height_y - ry0,
            )
        )

    return specs


CELL_SPECS: List[CellSpec] = build_cell_specs()


# Safe filename mapping for glyphs (avoids /, ., \, :, *, ?, etc.)
def char_to_slug(ch: str) -> str:
    if len(ch) != 1:
        raise ValueError(f"Expected single character, got {ch!r}")
    if "a" <= ch <= "z":
        return f"lower_{ch}"
    if "A" <= ch <= "Z":
        return f"upper_{ch}"
    if "0" <= ch <= "9":
        return f"digit_{ch}"
    return f"u{ord(ch):04x}"


# Canonical Unicode punctuation normalization map
UNICODE_NORMALIZATION_MAP: dict[str, str] = {
    "\u2018": "'",  # ‘
    "\u2019": "'",  # ’
    "\u201a": "'",  # ‚
    "\u2032": "'",  # ′
    "\u201c": '"',  # “
    "\u201d": '"',  # ”
    "\u201e": '"',  # „
    "\u2033": '"',  # ″
    "\u2013": "-",  # – en dash
    "\u2014": "-",  # — em dash
    "\u2212": "-",  # − minus
    "\u2026": "...",  # … ellipsis
    "\u00a0": " ",  # non-breaking space
    "\u2009": " ",  # thin space
    "\u2002": " ",  # en space
    "\u2003": " ",  # em space
    "\u2022": "*",  # bullet •
    "\u00d7": "x",  # multiplication sign ×
}
