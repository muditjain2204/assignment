"""Blank-paper sequence handwriting extractor (no printer or grid template needed).

Users copy 9 short, easy-to-remember character rows onto any plain (or lightly ruled)
sheet of paper, leaving small spaces between characters, and snap a photo. This module:
  1. Removes uneven shadows, paper tint, faint bleed-through, and optional ruled lines.
  2. Auto-deskews the page via horizontal ink-projection variance.
  3. Segments rows and merges multi-part characters (i, j, :, ;, !, ?, ", =, %).
  4. Uses known expected character counts per row to resolve close/touching strokes.
  5. Estimates each row's true baseline from non-descender characters so glyphs land
     accurately on lined assignment pages.
  6. Generates a debug overlay image showing every detected row, baseline, and char box.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .extractor import _load_images_from_file
from .profile import GlyphEntry, HandwritingProfile

# 9 clean, human-friendly rows covering all 82 essential characters (no printer required).
SEQUENCE_ROWS: List[str] = [
    "abcdefghij",   # Row 1 (10): lowercase a-j
    "klmnopqrst",   # Row 2 (10): lowercase k-t
    "uvwxyz",       # Row 3 (6):  lowercase u-z
    "ABCDEFGHIJ",   # Row 4 (10): uppercase A-J
    "KLMNOPQRST",   # Row 5 (10): uppercase K-T
    "UVWXYZ",       # Row 6 (6):  uppercase U-Z
    "0123456789",   # Row 7 (10): digits 0-9
    ".,?!:;'\"-_",  # Row 8 (10): punctuation
    "()/&+=%@#*",   # Row 9 (10): symbols
]

# Characters whose ink naturally ends BELOW the writing baseline.
DESCENDER_CHARS = set("gjpqy,;()[]/{}")
# Characters that naturally float ABOVE the baseline (used only when estimating row baselines).
FLOATING_CHARS = set("'\"-*=")


@dataclass
class CharBox:
    """Single segmented character bounding box in deskewed page coordinates."""

    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass
class SequenceRowReport:
    row_index: int
    expected_text: str
    expected_count: int
    raw_box_count: int
    final_box_count: int
    baseline_y: float
    band_y0: int
    band_y1: int
    boxes: List[CharBox] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class SequenceExtractionReport:
    profile: HandwritingProfile
    extracted_count: int
    expected_count: int
    skew_angle_deg: float
    detected_row_count: int
    expected_row_count: int
    row_reports: List[SequenceRowReport] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    debug_overlay: Optional[Image.Image] = None


def format_sequence_guide(rows: Sequence[str] = SEQUENCE_ROWS) -> str:
    """Return a clear, screen-friendly guide of what to write on blank paper."""
    lines = [
        "BLANK-PAPER HANDWRITING CAPTURE GUIDE (No Printer Needed)",
        "---------------------------------------------------------",
        "1. Use plain white paper (or light notebook paper) with a dark blue or black pen.",
        "2. Copy each row below onto its own line, keeping small spaces between characters.",
        "3. Don't let letters touch. Keep dots on i/j and punctuation marks clearly aligned.",
        "4. Take a flat, well-lit photo with all 9 rows fully visible.",
        "",
    ]
    for i, row in enumerate(rows, start=1):
        spaced = "   ".join(row)
        lines.append(f"Row {i} ({len(row):2d} chars):   {spaced}")
    return "\n".join(lines)


def _normalize_size(img_bgr: np.ndarray, max_dim: int = 2600) -> np.ndarray:
    h, w = img_bgr.shape[:2]
    m = max(h, w)
    if m > max_dim:
        scale = max_dim / float(m)
        return cv2.resize(img_bgr, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    return img_bgr


def _estimate_page_background(img_bgr: np.ndarray) -> np.ndarray:
    """Estimate smooth local paper background to flatten shadows & tint."""
    h, w = img_bgr.shape[:2]
    scale = 0.25
    sw, sh = max(32, round(w * scale)), max(32, round(h * scale))
    small = cv2.resize(img_bgr, (sw, sh), interpolation=cv2.INTER_AREA)
    k = max(15, (min(sw, sh) // 18) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    dilated = cv2.dilate(small, kernel)
    blur_k = max(15, (k + 4) | 1)
    smoothed = cv2.GaussianBlur(dilated, (blur_k, blur_k), 0)
    bg = cv2.resize(smoothed, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.maximum(bg.astype(np.float32), 45.0)


def _compute_ink_maps(img_bgr: np.ndarray, remove_ruled_lines: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Return (ink_darkness_float32_0_1, clean_ink_binary_uint8_0_255).

    Suppresses shadows, warm tint, faint back-page bleed-through, and optional ruled lines.
    """
    bg = _estimate_page_background(img_bgr)
    norm_rgb = np.clip(img_bgr.astype(np.float32) / bg, 0.0, 1.0)[:, :, ::-1]

    # Ink darkness = drop in darkest channel (captures both black and blue ballpoint pens strongly)
    darkness = np.clip(1.0 - np.min(norm_rgb, axis=2), 0.0, 1.0)

    # Adaptive threshold floor to kill faint back-page bleed-through & paper grain
    # Estimate ink foreground level using Otsu on 8-bit darkness map, clamped safely
    dark_u8 = np.round(darkness * 255.0).astype(np.uint8)
    otsu_t, _ = cv2.threshold(dark_u8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # Bleed-through tends to sit around darkness 20-55; real ink is usually >= 85
    bin_thresh = int(np.clip(otsu_t, 58, 128))
    ink_bin = (dark_u8 >= bin_thresh).astype(np.uint8) * 255

    if remove_ruled_lines:
        ink_bin = _suppress_long_ruled_lines(ink_bin, dark_u8)

    # Remove tiny dust speckles (area < 10 px), preserving dots on i/j and punctuation.
    # Also drop large dark desk/spiral-ring border blobs hugging the outer edges of the crop.
    h, w = ink_bin.shape
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats((ink_bin > 0).astype(np.uint8), connectivity=8)
    cleaned = np.zeros_like(ink_bin)
    max_border_blob_h = int(h * 0.28)
    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < 10:
            continue
        bx = int(stats[lbl, cv2.CC_STAT_LEFT])
        by = int(stats[lbl, cv2.CC_STAT_TOP])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        touches_border = bx <= 3 or by <= 3 or (bx + bw) >= (w - 3) or (by + bh) >= (h - 3)
        # Huge blobs or wide edge strips touching the photo frame are desk/background/wires, not letters.
        if touches_border and (bh > max_border_blob_h or bw > int(w * 0.35) or area > int(h * w * 0.015)):
            continue
        # Narrow dark spiral-ring loops clinging strictly to the far left/right edge
        if (bx <= 4 or (bx + bw) >= (w - 4)) and bw <= int(w * 0.04) and area >= 40 and bh >= 12:
            # Check if it is mostly detached at the very border (common spiral-edge sliver)
            if (bx <= 1) or (bx + bw >= w - 1):
                continue
        cleaned[labels == lbl] = 255

    # Soft alpha map restricted near verified ink pixels so bleed-through never leaks into glyphs
    keep_zone = cv2.dilate((cleaned > 0).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    low_f = max(0.14, (bin_thresh - 26) / 255.0)
    high_f = max(low_f + 0.20, min(0.72, (bin_thresh + 75) / 255.0))
    alpha_f = np.clip((darkness - low_f) / (high_f - low_f), 0.0, 1.0)
    alpha_f[~keep_zone] = 0.0

    return alpha_f, cleaned


def _suppress_long_ruled_lines(ink_bin: np.ndarray, dark_u8: np.ndarray) -> np.ndarray:
    """Remove long thin horizontal notebook rules while preserving strokes crossing them."""
    h, w = ink_bin.shape
    # First bridge small breaks caused by characters, noise, or uneven shadows along the rule.
    bridge_k = cv2.getStructuringElement(cv2.MORPH_RECT, (max(25, int(w * 0.03)), 1))
    bridged = cv2.morphologyEx(ink_bin, cv2.MORPH_CLOSE, bridge_k)

    # Any surviving run spanning >= 30% of page width is a ruled line, not a character stroke.
    line_len = max(120, int(w * 0.30))
    horiz_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (line_len, 1))
    detected_lines = cv2.morphologyEx(bridged, cv2.MORPH_OPEN, horiz_kernel)
    if not detected_lines.any():
        return ink_bin

    # Also catch any ruled-line row detected anywhere across the horizontal span (>= 30% width)
    row_has_rule = (detected_lines > 0).sum(axis=1) >= int(w * 0.25)
    line_band = np.zeros_like(ink_bin)
    for y in np.where(row_has_rule)[0]:
        y0 = max(0, y - 5)
        y1 = min(h, y + 6)
        line_band[y0:y1, :] = 255

    vert_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 13))
    vert_strokes = cv2.morphologyEx(ink_bin, cv2.MORPH_OPEN, vert_kernel)
    vert_keep = cv2.dilate(vert_strokes, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 11)))

    # Keep short real horizontal strokes (like '_', '-', '=') that are NOT touching the page edge,
    # only if they are thicker than a ruled line or outside the thin rule band.
    out = ink_bin.copy()
    remove_mask = (line_band > 0) & (vert_keep == 0)
    out[remove_mask] = 0
    return out


def _estimate_skew_angle(ink_bin: np.ndarray, max_deg: float = 8.0, step_deg: float = 0.25) -> float:
    """Find rotation angle that maximizes horizontal row-projection variance.

    Uses the interior region so desk borders, spiral rings, and shadows never bias skew.
    """
    h, w = ink_bin.shape
    ix0, ix1 = int(w * 0.06), int(w * 0.94)
    iy0, iy1 = int(h * 0.04), int(h * 0.96)
    interior = ink_bin[iy0:iy1, ix0:ix1] if (iy1 > iy0 + 20 and ix1 > ix0 + 20) else ink_bin

    ih, iw = interior.shape
    scale = min(1.0, 900.0 / float(max(ih, iw)))
    small = cv2.resize(interior, (max(1, round(iw * scale)), max(1, round(ih * scale))), interpolation=cv2.INTER_AREA)
    sh, sw = small.shape
    center = (sw / 2.0, sh / 2.0)

    best_angle = 0.0
    best_score = -1.0
    angles = np.arange(-max_deg, max_deg + 1e-6, step_deg)
    for angle in angles:
        mat = cv2.getRotationMatrix2D(center, float(angle), 1.0)
        rot = cv2.warpAffine(small, mat, (sw, sh), flags=cv2.INTER_NEAREST, borderValue=0)
        proj = rot.sum(axis=1).astype(np.float64)
        score = float(np.var(proj))
        if score > best_score:
            best_score = score
            best_angle = float(angle)

    return best_angle


def _rotate_image(arr: np.ndarray, angle_deg: float, border_value) -> np.ndarray:
    if abs(angle_deg) < 0.05:
        return arr
    h, w = arr.shape[:2]
    mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle_deg, 1.0)
    interp = cv2.INTER_CUBIC if arr.ndim == 3 else cv2.INTER_LINEAR
    return cv2.warpAffine(arr, mat, (w, h), flags=interp, borderMode=cv2.BORDER_CONSTANT, borderValue=border_value)


def _find_row_bands(ink_bin: np.ndarray, expected_rows: int) -> List[tuple[int, int]]:
    """Segment horizontal text rows and attach detached dot bands (i/j/:) cleanly.

    Ignores the outer 2% horizontal margin during projection so stray edge marks never fuse rows,
    and falls back to valley-splitting when handwritten ascenders/descenders slightly touch.
    """
    h, w = ink_bin.shape
    pad_x = max(0, int(w * 0.02))
    inner = ink_bin[:, pad_x : w - pad_x] if w - 2 * pad_x > 100 else ink_bin
    proj = (inner > 0).sum(axis=1).astype(np.float32)

    # Ignore stray 1-2px noise in projection
    min_row_ink = max(3, int(inner.shape[1] * 0.0012))
    active = proj >= min_row_ink

    raw_bands: List[tuple[int, int]] = []
    in_band = False
    start = 0
    for y, is_on in enumerate(active):
        if is_on and not in_band:
            start = y
            in_band = True
        elif not is_on and in_band:
            if y - start >= 3:
                raw_bands.append((start, y))
            in_band = False
    if in_band and h - start >= 3:
        raw_bands.append((start, h))

    if not raw_bands:
        return []

    # Merge bands separated by tiny gaps (<= 6 px)
    merged: List[tuple[int, int]] = [raw_bands[0]]
    for y0, y1 in raw_bands[1:]:
        py0, py1 = merged[-1]
        if y0 - py1 <= 6:
            merged[-1] = (py0, y1)
        else:
            merged.append((y0, y1))

    # Drop tiny stray edge noise slivers (e.g., 6-12px cropped bottom/top dust bands with tiny ink)
    if len(merged) > 2:
        ink_totals = [float(proj[a:b].sum()) for a, b in merged]
        med_ink = float(statistics.median(ink_totals)) if ink_totals else 0.0
        merged = [
            band for band, ink_t in zip(merged, ink_totals)
            if not ((band[1] - band[0]) < 18 and ink_t < med_ink * 0.08)
        ]

    # If natural handwriting caused two+ rows to fuse vertically (len(merged) < expected_rows),
    # split the tallest band(s) at the lowest smoothed ink-projection valley between peaks!
    if len(merged) < expected_rows:
        win = max(7, (h // (expected_rows * 12)) | 1)
        kernel = np.ones(win, dtype=np.float32) / float(win)
        smooth_proj = np.convolve(proj, kernel, mode="same")

        while len(merged) < expected_rows:
            heights = [y1 - y0 for y0, y1 in merged]
            tallest_i = int(np.argmax(heights))
            y0, y1 = merged[tallest_i]
            bh = y1 - y0
            if bh < 36:
                break

            s_lo = y0 + int(bh * 0.22)
            s_hi = y1 - int(bh * 0.22)
            if s_hi <= s_lo + 4:
                break
            sub = smooth_proj[s_lo:s_hi]
            min_rel = int(np.argmin(sub))
            split_y = s_lo + min_rel
            merged[tallest_i : tallest_i + 1] = [(y0, split_y), (split_y, y1)]

        merged = [(a, b) for a, b in merged if (b - a) >= 6 and proj[a:b].sum() >= 12]

    def _horizontal_cluster_count(y0: int, y1: int) -> int:
        band = (ink_bin[y0:y1, :] > 0).astype(np.uint8)
        dil = cv2.dilate(band, np.ones((max(3, y1 - y0), 15), np.uint8))
        n_lbl, _, stats, _ = cv2.connectedComponentsWithStats(dil, connectivity=8)
        return sum(1 for lbl in range(1, n_lbl) if int(stats[lbl, cv2.CC_STAT_AREA]) >= 20)

    # If we already have more bands than expected, merge thin "dot" bands (e.g., i/j dots)
    # into their nearest major band — but NEVER swallow a genuine full punctuation row.
    heights = [y1 - y0 for y0, y1 in merged]
    med_h = float(statistics.median(heights)) if heights else 40.0

    while len(merged) > expected_rows:
        candidate_idx = None
        candidate_score = float("inf")
        for idx, (y0, y1) in enumerate(merged):
            bh = y1 - y0
            n_clusters = _horizontal_cluster_count(y0, y1)
            is_dot_like = bh < med_h * 0.45 and n_clusters <= 4
            if not is_dot_like:
                continue
            gap_up = (y0 - merged[idx - 1][1]) if idx > 0 else float("inf")
            gap_dn = (merged[idx + 1][0] - y1) if idx < len(merged) - 1 else float("inf")
            best_gap = min(gap_up, gap_dn)
            if best_gap <= med_h * 1.1:
                score = best_gap + bh * 0.5
                if score < candidate_score:
                    candidate_score = score
                    candidate_idx = idx

        if candidate_idx is None:
            break

        y0, y1 = merged[candidate_idx]
        gap_up = (y0 - merged[candidate_idx - 1][1]) if candidate_idx > 0 else float("inf")
        gap_dn = (merged[candidate_idx + 1][0] - y1) if candidate_idx < len(merged) - 1 else float("inf")
        if gap_dn <= gap_up * 1.35 and candidate_idx < len(merged) - 1:
            ny0, ny1 = merged[candidate_idx + 1]
            merged[candidate_idx + 1] = (y0, ny1)
            del merged[candidate_idx]
        elif candidate_idx > 0:
            py0, py1 = merged[candidate_idx - 1]
            merged[candidate_idx - 1] = (py0, y1)
            del merged[candidate_idx]
        else:
            break

    while len(merged) > expected_rows:
        gaps = [merged[i + 1][0] - merged[i][1] for i in range(len(merged) - 1)]
        min_i = int(np.argmin(gaps))
        merged[min_i] = (merged[min_i][0], merged[min_i + 1][1])
        del merged[min_i + 1]

    return merged


def _merge_boxes(a: CharBox, b: CharBox) -> CharBox:
    return CharBox(
        x0=min(a.x0, b.x0),
        y0=min(a.y0, b.y0),
        x1=max(a.x1, b.x1),
        y1=max(a.y1, b.y1),
    )


def _split_box_at_valley(ink_bin: np.ndarray, box: CharBox) -> tuple[CharBox, CharBox]:
    """Split a wide touching-character box at the minimum ink-density column near center."""
    sub = (ink_bin[box.y0 : box.y1, box.x0 : box.x1] > 0)
    bw = box.width
    lo = max(2, int(bw * 0.28))
    hi = min(bw - 2, int(bw * 0.72))
    if lo >= hi:
        mid = box.x0 + bw // 2
        return (
            CharBox(box.x0, box.y0, mid, box.y1),
            CharBox(mid, box.y0, box.x1, box.y1),
        )

    col_sums = sub[:, lo:hi].sum(axis=0).astype(np.float32)
    # Slight smoothing + tiny preference toward the geometric center when tied
    center = (hi - lo) / 2.0
    penalty = np.abs(np.arange(len(col_sums)) - center) * 0.05
    best_rel = int(np.argmin(col_sums + penalty))
    split_x = box.x0 + lo + best_rel

    def _tight_bounds(x0: int, x1: int) -> CharBox:
        piece = ink_bin[box.y0 : box.y1, x0:x1] > 0
        ys, xs = np.where(piece)
        if len(xs) == 0:
            return CharBox(x0, box.y0, x1, box.y1)
        return CharBox(x0 + int(xs.min()), box.y0 + int(ys.min()), x0 + int(xs.max()) + 1, box.y0 + int(ys.max()) + 1)

    return _tight_bounds(box.x0, split_x), _tight_bounds(split_x, box.x1)


def _segment_row_characters(
    ink_bin: np.ndarray,
    band_y0: int,
    band_y1: int,
    expected_count: int,
    expected_text: str,
) -> tuple[List[CharBox], int, List[str]]:
    """Extract sorted character boxes for a single row band, guided by `expected_count`."""
    warnings: List[str] = []
    band = (ink_bin[band_y0:band_y1, :] > 0).astype(np.uint8)
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(band, connectivity=8)

    raw_boxes: List[CharBox] = []
    band_w = ink_bin.shape[1]
    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < 12:
            continue
        x = int(stats[lbl, cv2.CC_STAT_LEFT])
        y = int(stats[lbl, cv2.CC_STAT_TOP]) + band_y0
        w = int(stats[lbl, cv2.CC_STAT_WIDTH])
        h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        # Drop razor-thin horizontal margin/rule slivers hugging the outer page edge
        near_page_edge = (x <= int(band_w * 0.04)) or (x + w >= int(band_w * 0.96))
        if near_page_edge and h <= 6 and w >= 10:
            continue
        # Drop ultra-thin line slivers (ruled-line residue) on rows without standalone dashes/underscores
        if h <= 5 and w / max(1, h) >= 4.0 and "_" not in expected_text and "-" not in expected_text and "=" not in expected_text:
            continue
        raw_boxes.append(CharBox(x, y, x + w, y + h))

    if not raw_boxes:
        return [], 0, ["empty_row"]

    raw_boxes.sort(key=lambda b: b.x0)

    # Step 1: Always merge vertically overlapping components (dots on i/j, :, ;, !, ?, =).
    # Two components belong to the same column if horizontal overlap >= 15% of narrower width
    # OR if one sits directly above/below the other with center gap <= 4px.
    boxes: List[CharBox] = []
    for b in raw_boxes:
        merged_any = False
        for idx in range(len(boxes) - 1, -1, -1):
            a = boxes[idx]
            overlap = min(a.x1, b.x1) - max(a.x0, b.x0)
            min_w = max(1, min(a.width, b.width))
            vertical_pair = (overlap >= 0.15 * min_w) or (
                abs(a.cx - b.cx) <= max(4.0, 0.35 * min_w)
                and (a.y1 <= b.y0 + 8 or b.y1 <= a.y0 + 8)
            )
            if vertical_pair:
                boxes[idx] = _merge_boxes(a, b)
                merged_any = True
                break
        if not merged_any:
            boxes.append(b)

    # Re-run transitive vertical merges in case a third piece bridged two earlier pieces
    changed = True
    while changed:
        changed = False
        boxes.sort(key=lambda b: b.x0)
        new_boxes: List[CharBox] = []
        for b in boxes:
            if new_boxes:
                a = new_boxes[-1]
                overlap = min(a.x1, b.x1) - max(a.x0, b.x0)
                min_w = max(1, min(a.width, b.width))
                if overlap >= 0.15 * min_w:
                    new_boxes[-1] = _merge_boxes(a, b)
                    changed = True
                    continue
            new_boxes.append(b)
        boxes = new_boxes

    # Drop tiny standalone stray pen dots sitting alone in open space (NOT aligned with i/j/: stems
    # and NOT expected punctuation like '.' or ','). Real human pages often have accidental pen dots!
    has_period_or_comma = any(c in ".,:;'\"" for c in expected_text)
    if not has_period_or_comma and len(boxes) > expected_count:
        heights = [b.height for b in boxes]
        med_bh = float(statistics.median(heights)) if heights else 40.0
        # Never drop boxes that are part of a 2-dot symbol like '%' or '?' — only isolated tiny specks
        filtered = [b for b in boxes if b.height >= max(18, int(med_bh * 0.30)) or b.width >= max(18, int(med_bh * 0.30))]
        if len(filtered) >= expected_count:
            boxes = filtered

    raw_count = len(boxes)

    # Step 2: Count-guided merge if multi-part side-by-side glyphs (", %, broken strokes) split apart
    band_h = max(1, band_y1 - band_y0)
    if len(boxes) > expected_count:
        while len(boxes) > expected_count and len(boxes) >= 2:
            # Score adjacent pairs: smaller horizontal gap + upper-quote bonus + small-piece bonus
            best_i = 0
            best_cost = float("inf")
            for i in range(len(boxes) - 1):
                a, b = boxes[i], boxes[i + 1]
                gap = b.x0 - a.x1
                combined_w = max(a.x1, b.x1) - min(a.x0, b.x0)
                # Prefer merging tiny side-by-side pieces (like " or broken strokes)
                both_small = a.height < band_h * 0.55 and b.height < band_h * 0.55
                both_upper = (a.y1 - band_y0) < band_h * 0.58 and (b.y1 - band_y0) < band_h * 0.58
                cost = float(gap) + combined_w * 0.25
                if both_upper:
                    cost -= 28.0
                if both_small:
                    cost -= 16.0
                if cost < best_cost:
                    best_cost = cost
                    best_i = i
            boxes[best_i] = _merge_boxes(boxes[best_i], boxes[best_i + 1])
            del boxes[best_i + 1]
        if raw_count != expected_count:
            warnings.append(f"merged_from_{raw_count}_to_{expected_count}")

    # Step 3: Count-guided split if two characters slightly kissed/touched
    if len(boxes) < expected_count:
        split_applied = 0
        while len(boxes) < expected_count:
            widths = [b.width for b in boxes]
            max_i = int(np.argmax(widths))
            target = boxes[max_i]
            if target.width < 18:
                break
            left, right = _split_box_at_valley(ink_bin, target)
            boxes[max_i : max_i + 1] = [left, right]
            split_applied += 1
        if split_applied:
            warnings.append(f"split_from_{raw_count}_to_{len(boxes)}")

    if len(boxes) != expected_count:
        warnings.append(f"count_mismatch_expected_{expected_count}_got_{len(boxes)}")

    boxes.sort(key=lambda b: b.x0)
    return boxes, raw_count, warnings


def _estimate_row_baseline(
    boxes: List[CharBox],
    chars: str,
    band_y0: int,
    band_y1: int,
) -> float:
    """Estimate the true baseline Y coordinate for a row using known character identities."""
    band_h = max(1.0, float(band_y1 - band_y0))

    # 1. Best signal: bottom Y of non-descender, non-floating characters (e.g. a, c, e, A-Z, 0-9, ., ?, !)
    anchors: List[float] = []
    for box, ch in zip(boxes, chars):
        if ch in DESCENDER_CHARS or ch in FLOATING_CHARS:
            continue
        # '_' sits slightly below normal baseline in many fonts/hands; exclude if alternatives exist
        if ch == "_":
            continue
        # For ':' and ';', bottom dot sits on baseline for ':' only
        if ch in {";", ","}:
            continue
        anchors.append(float(box.y1))

    if anchors:
        return float(statistics.median(anchors))

    # 2. Fallback for symbol-only rows (e.g. "()/&+=%@#*" without plain letters)
    sym_anchors = [float(b.y1) for b, ch in zip(boxes, chars) if ch in {"&", "%", "@", "#", "*"}]
    if sym_anchors:
        return float(statistics.median(sym_anchors))

    # 3. Last-resort geometric baseline fraction within the band
    return float(band_y0) + band_h * 0.80


def _render_debug_overlay(
    deskewed_bgr: np.ndarray,
    row_reports: List[SequenceRowReport],
) -> Image.Image:
    """Draw detected row bands, red baselines, green boxes, and mapped labels for quick QA."""
    rgb = cv2.cvtColor(deskewed_bgr, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb)
    draw = ImageDraw.Draw(img)
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font = ImageFont.truetype(font_path, 20) if Path(font_path).exists() else ImageFont.load_default()

    for rr in row_reports:
        # Row band edges (soft blue)
        draw.rectangle([12, rr.band_y0, img.width - 12, rr.band_y1], outline=(80, 140, 240), width=2)
        # Estimated baseline (red)
        by = round(rr.baseline_y)
        draw.line([(12, by), (img.width - 12, by)], fill=(235, 65, 65), width=2)

        for idx, box in enumerate(rr.boxes):
            ch = rr.expected_text[idx] if idx < len(rr.expected_text) else "?"
            color = (22, 165, 75) if not rr.warnings else (225, 145, 25)
            draw.rectangle([box.x0, box.y0, box.x1, box.y1], outline=color, width=2)
            draw.text((box.x0, max(0, box.y0 - 24)), ch, fill=(18, 95, 45), font=font)

    return img


def extract_sequence_from_image(
    img_bgr: np.ndarray,
    rows: Sequence[str] = SEQUENCE_ROWS,
    profile_name: str = "user_sequence",
    remove_ruled_lines: bool = True,
) -> SequenceExtractionReport:
    """Extract a HandwritingProfile from a blank-paper sequence photo."""
    work_bgr = _normalize_size(img_bgr, max_dim=2600)
    alpha_f, ink_bin = _compute_ink_maps(work_bgr, remove_ruled_lines=remove_ruled_lines)

    skew_deg = _estimate_skew_angle(ink_bin)
    if abs(skew_deg) >= 0.25:
        work_bgr = _rotate_image(work_bgr, skew_deg, (255, 255, 255))
        alpha_f, ink_bin = _compute_ink_maps(work_bgr, remove_ruled_lines=remove_ruled_lines)

    row_bands = _find_row_bands(ink_bin, expected_rows=len(rows))
    warnings: List[str] = []
    if len(row_bands) != len(rows):
        warnings.append(f"Detected {len(row_bands)} rows, expected {len(rows)}.")

    profile = HandwritingProfile(
        name=profile_name,
        template_version="sequence-v1",
        metadata={
            "mode": "blank_paper_sequence",
            "skew_angle_deg": round(skew_deg, 2),
            "expected_rows": len(rows),
            "detected_rows": len(row_bands),
        },
    )

    row_reports: List[SequenceRowReport] = []
    extracted_count = 0
    expected_total = sum(len(r) for r in rows)

    for r_idx, (band, expected_text) in enumerate(zip(row_bands, rows)):
        by0, by1 = band
        boxes, raw_count, row_warns = _segment_row_characters(
            ink_bin, by0, by1, expected_count=len(expected_text), expected_text=expected_text
        )
        baseline_y = _estimate_row_baseline(boxes, expected_text, by0, by1)

        report = SequenceRowReport(
            row_index=r_idx,
            expected_text=expected_text,
            expected_count=len(expected_text),
            raw_box_count=raw_count,
            final_box_count=len(boxes),
            baseline_y=baseline_y,
            band_y0=by0,
            band_y1=by1,
            boxes=boxes,
            warnings=row_warns,
        )
        row_reports.append(report)
        if row_warns:
            warnings.extend([f"Row {r_idx + 1} ({expected_text}): {w}" for w in row_warns])

        # Extract alpha glyph crop for each matched character
        h_img, w_img = alpha_f.shape
        for ch, box in zip(expected_text, boxes):
            px0 = max(0, box.x0 - 2)
            py0 = max(0, box.y0 - 2)
            px1 = min(w_img, box.x1 + 2)
            py1 = min(h_img, box.y1 + 2)

            crop_f = alpha_f[py0:py1, px0:px1]
            crop_u8 = np.round(crop_f * 255.0).astype(np.uint8)
            ink_cov = float((crop_u8 > 20).mean())
            if ink_cov == 0.0:
                warnings.append(f"Row {r_idx + 1} char {ch!r}: empty crop")
                continue

            baseline_offset = float(baseline_y - py0)
            entry = GlyphEntry(
                char=ch,
                variant=0,
                image=Image.fromarray(crop_u8, mode="L"),
                baseline_offset=baseline_offset,
                ink_coverage=ink_cov,
                cell_index=r_idx * 100 + boxes.index(box),
                warnings=list(row_warns),
            )
            profile.add_glyph(entry)
            extracted_count += 1

    debug_img = _render_debug_overlay(work_bgr, row_reports)
    return SequenceExtractionReport(
        profile=profile,
        extracted_count=extracted_count,
        expected_count=expected_total,
        skew_angle_deg=skew_deg,
        detected_row_count=len(row_bands),
        expected_row_count=len(rows),
        row_reports=row_reports,
        warnings=warnings,
        debug_overlay=debug_img,
    )


def extract_sequence_from_file(
    path: str | Path,
    rows: Sequence[str] = SEQUENCE_ROWS,
    profile_name: str = "user_sequence",
    remove_ruled_lines: bool = True,
) -> SequenceExtractionReport:
    """Extract a HandwritingProfile from a blank-paper sequence image, PDF, or DOCX."""
    images = _load_images_from_file(Path(path))
    first = extract_sequence_from_image(
        images[0],
        rows=rows,
        profile_name=profile_name,
        remove_ruled_lines=remove_ruled_lines,
    )
    for extra in images[1:]:
        rep = extract_sequence_from_image(
            extra,
            rows=rows,
            profile_name=profile_name,
            remove_ruled_lines=remove_ruled_lines,
        )
        first.profile.merge(rep.profile)
        first.extracted_count += rep.extracted_count
        first.expected_count += rep.expected_count
        first.warnings.extend(rep.warnings)
    return first
