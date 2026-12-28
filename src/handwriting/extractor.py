"""Accurate OpenCV template rectification and glyph extractor."""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageOps

from .charset import (
    ALL_SLOTS,
    CELL_SPECS,
    CellSpec,
    DPI,
    MARKER_CENTERS,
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
from .profile import GlyphEntry, HandwritingProfile


@dataclass
class ExtractionReport:
    profile: HandwritingProfile
    extracted_count: int
    empty_cells: List[tuple[int, str]] = field(default_factory=list)
    warning_cells: List[tuple[int, str, List[str]]] = field(default_factory=list)
    marker_centers_detected: List[tuple[float, float]] = field(default_factory=list)
    rotation_applied_deg: int = 0
    rectified_image: Optional[np.ndarray] = None  # BGR uint8 canonical image


def _contour_center(contour: np.ndarray) -> tuple[float, float]:
    m = cv2.moments(contour)
    if m["m00"] == 0:
        x, y, w, h = cv2.boundingRect(contour)
        return (x + w / 2.0, y + h / 2.0)
    return (m["m10"] / m["m00"], m["m01"] / m["m00"])


def _is_square_like(contour: np.ndarray, min_area: float, max_area: float) -> bool:
    area = cv2.contourArea(contour)
    if area < min_area or area > max_area:
        return False
    x, y, w, h = cv2.boundingRect(contour)
    if w == 0 or h == 0:
        return False
    aspect = w / float(h)
    if not (0.55 <= aspect <= 1.8):
        return False
    extent = area / float(w * h)
    if extent < 0.62:
        return False
    peri = cv2.arcLength(contour, True)
    approx = cv2.approxPolyDP(contour, 0.06 * peri, True)
    return 4 <= len(approx) <= 8


def _detect_finder_candidates(binary_inv: np.ndarray) -> List[tuple[float, float, float]]:
    """Find concentric 3-layer square finder markers: (cx, cy, outer_area)."""
    h_img, w_img = binary_inv.shape
    img_area = float(h_img * w_img)
    min_outer = max(200.0, img_area * 0.00015)
    max_outer = img_area * 0.02

    contours, hierarchy = cv2.findContours(binary_inv, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None or len(contours) == 0:
        return []
    hier = hierarchy[0]

    candidates: List[tuple[float, float, float]] = []
    for i, cnt in enumerate(contours):
        # Level 0: outer dark square
        if not _is_square_like(cnt, min_outer, max_outer):
            continue
        outer_area = cv2.contourArea(cnt)
        child_idx = hier[i][2]
        if child_idx < 0:
            continue

        # Walk direct children looking for the middle white square
        c = child_idx
        while c >= 0:
            mid_cnt = contours[c]
            mid_area = cv2.contourArea(mid_cnt)
            if 0.22 <= (mid_area / outer_area) <= 0.68 and _is_square_like(mid_cnt, min_outer * 0.2, max_outer * 0.7):
                grandchild_idx = hier[c][2]
                g = grandchild_idx
                found_inner = False
                while g >= 0:
                    in_cnt = contours[g]
                    in_area = cv2.contourArea(in_cnt)
                    if 0.08 <= (in_area / mid_area) <= 0.55 and _is_square_like(in_cnt, min_outer * 0.03, max_outer * 0.4):
                        ocx, ocy = _contour_center(cnt)
                        icx, icy = _contour_center(in_cnt)
                        outer_side = np.sqrt(outer_area)
                        if np.hypot(ocx - icx, ocy - icy) < outer_side * 0.20:
                            candidates.append((ocx, ocy, outer_area))
                            found_inner = True
                            break
                    g = hier[g][0]
                if found_inner:
                    break
            c = hier[c][0]

    # Deduplicate overlapping detections (keep the one closest to the median candidate area)
    deduped: List[tuple[float, float, float]] = []
    for cx, cy, area in sorted(candidates, key=lambda t: -t[2]):
        if all(np.hypot(cx - dx, cy - dy) > np.sqrt(max(area, da)) * 0.8 for dx, dy, da in deduped):
            deduped.append((cx, cy, area))
    return deduped


def _pick_four_corners(candidates: List[tuple[float, float, float]]) -> Optional[np.ndarray]:
    """Select the 4 corner finder markers and order them [TL, TR, BR, BL]."""
    if len(candidates) < 4:
        return None
    if len(candidates) > 4:
        # Filter to the 4 most mutually consistent areas first, or extreme quad corners
        pts = np.array([[c[0], c[1]] for c in candidates], dtype=np.float32)
        s = pts.sum(axis=1)
        d = np.diff(pts, axis=1).ravel()
        chosen_idx = [int(np.argmin(s)), int(np.argmin(d)), int(np.argmax(s)), int(np.argmax(d))]
        if len(set(chosen_idx)) != 4:
            # Fall back to top 4 by area
            top4 = sorted(candidates, key=lambda t: -t[2])[:4]
            pts = np.array([[c[0], c[1]] for c in top4], dtype=np.float32)
        else:
            pts = pts[chosen_idx]
    else:
        pts = np.array([[c[0], c[1]] for c in candidates], dtype=np.float32)

    return _order_quad_points(pts)


def _order_quad_points(pts: np.ndarray) -> np.ndarray:
    """Order 4 points clockwise starting from top-left."""
    centroid = pts.mean(axis=0)
    angles = np.arctan2(pts[:, 1] - centroid[1], pts[:, 0] - centroid[0])
    # arctan2 ordering: TL (~-3pi/4), TR (~-pi/4), BR (~+pi/4), BL (~+3pi/4)
    order = np.argsort(angles)
    ordered = pts[order]
    # Rotate list so index 0 has minimum x + y (top-left in image coords)
    sums = ordered.sum(axis=1)
    start = int(np.argmin(sums))
    return np.roll(ordered, -start, axis=0).astype(np.float32)


def find_corner_markers(gray: np.ndarray) -> np.ndarray:
    """Locate the 4 corner fiducial markers across varying lighting conditions."""
    h, w = gray.shape
    # Work at a manageable resolution for speed if huge, then scale coords back
    scale = 1.0
    max_dim = max(h, w)
    if max_dim > 2600:
        scale = 2600.0 / max_dim
        work = cv2.resize(gray, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    else:
        work = gray

    # Try multiple binarization strategies to survive shadows & low contrast
    blur = cv2.GaussianBlur(work, (5, 5), 0)
    binarizations = [
        cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 51, 15),
        cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 81, 18),
        cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1],
    ]

    best_candidates: List[tuple[float, float, float]] = []
    for b in binarizations:
        cands = _detect_finder_candidates(b)
        if len(cands) == 4:
            quad = _pick_four_corners(cands)
            if quad is not None:
                return quad / scale
        if len(cands) > len(best_candidates):
            best_candidates = cands

    if len(best_candidates) >= 4:
        quad = _pick_four_corners(best_candidates)
        if quad is not None:
            return quad / scale

    raise ValueError(
        f"Could not detect all 4 corner fiducial markers (found {len(best_candidates)}). "
        "Please ensure all 4 corner squares are clearly visible and unobstructed."
    )


def _rectify_and_orient(img_bgr: np.ndarray, src_quad: np.ndarray) -> tuple[np.ndarray, int]:
    """Warp template to canonical A4 300-DPI coordinates and auto-fix 90/180/270 rotations."""
    dst_quad = np.array(
        [
            MARKER_CENTERS["tl"],
            MARKER_CENTERS["tr"],
            MARKER_CENTERS["br"],
            MARKER_CENTERS["bl"],
        ],
        dtype=np.float32,
    )

    # First check whether the detected quad is landscape (rotated 90°/270°)
    w_est = float(np.linalg.norm(src_quad[1] - src_quad[0]))
    h_est = float(np.linalg.norm(src_quad[3] - src_quad[0]))

    rotation_deg = 0
    best_score = -1.0
    best_warped: Optional[np.ndarray] = None

    # Test all 4 cyclic assignments of src_quad -> dst_quad and pick the one where
    # the top-left orientation dot is darkest (normalized against local paper).
    for shift in range(4):
        cand_src = np.roll(src_quad, -shift, axis=0)
        # Skip orientations whose aspect clearly conflicts with portrait A4
        edge_top = float(np.linalg.norm(cand_src[1] - cand_src[0]))
        edge_left = float(np.linalg.norm(cand_src[3] - cand_src[0]))
        if edge_top > edge_left * 1.15 and max(w_est, h_est) > 0:
            continue

        mat = cv2.getPerspectiveTransform(cand_src, dst_quad)
        warped = cv2.warpPerspective(
            img_bgr,
            mat,
            (PAGE_WIDTH, PAGE_HEIGHT),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )

        # Sample the orientation dot area vs symmetric empty areas at the other 3 corners
        gray_w = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
        ox, oy = ORIENTATION_DOT_CENTER
        r = max(8, ORIENTATION_DOT_RADIUS - 6)
        dot_mean = float(gray_w[oy - r : oy + r, ox - r : ox + r].mean())

        # Control samples at mirrored positions relative to TR, BR, BL markers
        controls = [
            (MARKER_CENTERS["tr"][0] - 108, MARKER_CENTERS["tr"][1]),
            (MARKER_CENTERS["br"][0] - 108, MARKER_CENTERS["br"][1]),
            (MARKER_CENTERS["bl"][0] + 108, MARKER_CENTERS["bl"][1]),
        ]
        ctrl_mean = float(np.mean([gray_w[cy - r : cy + r, cx - r : cx + r].mean() for cx, cy in controls]))
        score = ctrl_mean - dot_mean

        if score > best_score:
            best_score = score
            best_warped = warped
            rotation_deg = shift * 90

    if best_warped is None:
        mat = cv2.getPerspectiveTransform(src_quad, dst_quad)
        best_warped = cv2.warpPerspective(
            img_bgr,
            mat,
            (PAGE_WIDTH, PAGE_HEIGHT),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        )

    return best_warped, rotation_deg


def _estimate_paper_background(img_bgr: np.ndarray) -> np.ndarray:
    """Estimate smooth local paper illumination to remove shadows and gradients."""
    # Downsample for fast morphological closing + blur
    small = cv2.resize(img_bgr, (PAGE_WIDTH // 4, PAGE_HEIGHT // 4), interpolation=cv2.INTER_AREA)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))
    dilated = cv2.dilate(small, kernel)
    smoothed = cv2.GaussianBlur(dilated, (35, 35), 0)
    bg = cv2.resize(smoothed, (PAGE_WIDTH, PAGE_HEIGHT), interpolation=cv2.INTER_LINEAR)
    return np.maximum(bg.astype(np.float32), 40.0)


def _extract_cell_glyph(
    norm_rgb: np.ndarray,
    spec: CellSpec,
) -> tuple[Optional[GlyphEntry], List[str]]:
    """Extract a clean grayscale alpha glyph mask from a single cell ROI.

    `norm_rgb` is float32 in [0, 1], already divided by the estimated local paper background.
    """
    roi = norm_rgb[spec.ry0 : spec.ry1, spec.rx0 : spec.rx1]  # (H, W, 3) RGB
    rh, rw, _ = roi.shape

    r_ch = roi[:, :, 0]
    g_ch = roi[:, :, 1]
    b_ch = roi[:, :, 2]

    # Ink darkness = drop in the darkest channel.
    # Strongly captures black ink (R,G,B all low) AND blue pen ink (R,G low, B high)!
    darkness = np.clip(1.0 - np.minimum(np.minimum(r_ch, g_ch), b_ch), 0.0, 1.0)

    # Identify pixels sitting on the faint pale-rose guide lines.
    # Real guide lines are faint (darkness ~0.18-0.32) and slightly reddish/neutral
    # after JPEG chroma subsampling. Blue ink has strong (B - R); black ink has high darkness.
    guide_mask = np.zeros((rh, rw), dtype=bool)
    for gy in (spec.roi_baseline_y, spec.roi_x_height_y):
        y0 = max(0, gy - 5)
        y1 = min(rh, gy + 6)
        guide_mask[y0:y1, :] = True

    is_guide_color = (r_ch - g_ch > 0.02) & (darkness < 0.42) & (b_ch - r_ch < 0.08)
    is_faint_neutral_guide = (darkness < 0.34) & (b_ch - r_ch < 0.06) & (r_ch >= g_ch - 0.02)
    suppress = guide_mask & (is_guide_color | is_faint_neutral_guide)

    cleaned_dark = darkness.copy()
    cleaned_dark[suppress] = 0.0

    # Also suppress pale rose anywhere slightly offset due to slight warp residuals
    global_rose_guide = (r_ch - g_ch > 0.05) & (r_ch - b_ch > 0.05) & (darkness < 0.32)
    cleaned_dark[global_rose_guide] = 0.0

    # Binary ink candidate mask for connected-component dust filtering
    ink_bin = (cleaned_dark >= 0.20).astype(np.uint8)

    # Remove tiny isolated dust specks (< 10 px), but preserve punctuation dots (which are >= 12 px at 300 DPI).
    # Also drop razor-thin horizontal slivers left behind by JPEG-compressed guide lines inside a guide band
    # (unless the target character itself is a horizontal dash/underscore/equals).
    allow_thin_horiz = spec.char in {"-", "_", "="}
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(ink_bin, connectivity=8)
    keep_mask = np.zeros((rh, rw), dtype=bool)
    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < 10:
            continue
        if not allow_thin_horiz:
            cy0 = int(stats[lbl, cv2.CC_STAT_TOP])
            ch_px = int(stats[lbl, cv2.CC_STAT_HEIGHT])
            cw_px = int(stats[lbl, cv2.CC_STAT_WIDTH])
            cy_mid = cy0 + ch_px / 2.0
            in_guide_band = any(abs(cy_mid - gy) <= 5.5 for gy in (spec.roi_baseline_y, spec.roi_x_height_y))
            if in_guide_band and ch_px <= 3 and cw_px >= 4:
                continue
        keep_mask[labels == lbl] = True

    # Soft dilation of keep mask by 2px preserves smooth anti-aliased stroke edges
    soft_keep = cv2.dilate(keep_mask.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0

    # Map cleaned darkness smoothly to 0..255 alpha (preserves pen pressure & edges)
    alpha_f = np.clip((cleaned_dark - 0.14) / (0.62 - 0.14), 0.0, 1.0)
    alpha_f[~soft_keep] = 0.0
    alpha = np.round(alpha_f * 255.0).astype(np.uint8)

    ys, xs = np.where(alpha > 20)
    if len(xs) == 0:
        return None, ["empty_cell"]

    # Tight bounding box around the ink with a 2px safety margin
    x0 = max(0, int(xs.min()) - 2)
    y0 = max(0, int(ys.min()) - 2)
    x1 = min(rw, int(xs.max()) + 3)
    y1 = min(rh, int(ys.max()) + 3)

    crop_alpha = alpha[y0:y1, x0:x1]
    ink_coverage = float((crop_alpha > 20).mean())
    total_ink_px = int((alpha > 20).sum())

    warnings: List[str] = []
    if total_ink_px < 25 and spec.char not in {".", ",", "'", ":"}:
        warnings.append("very_low_ink")
    if xs.min() <= 2 or xs.max() >= rw - 3 or ys.min() <= 2 or ys.max() >= rh - 3:
        warnings.append("touches_border")

    baseline_offset = float(spec.roi_baseline_y - y0)
    glyph_img = Image.fromarray(crop_alpha, mode="L")
    entry = GlyphEntry(
        char=spec.char,
        variant=spec.variant,
        image=glyph_img,
        baseline_offset=baseline_offset,
        ink_coverage=ink_coverage,
        cell_index=spec.index,
        warnings=warnings,
    )
    return entry, warnings


def _detect_template_layout(warped_bgr: np.ndarray) -> tuple[str, List[CellSpec]]:
    """Identify template layout from the top-left dot count (1=v1, 2=v2-p1, 3=v2-p2)."""
    gray = cv2.cvtColor(warped_bgr, cv2.COLOR_BGR2GRAY)
    r = max(8, ORIENTATION_DOT_RADIUS - 6)

    # Sample nearby blank paper above/below the dot strip as adaptive local reference
    ref_samples = []
    for dx, dy in V2_DOT_CENTERS:
        ref_samples.append(float(gray[dy + 34 : dy + 54, dx - r : dx + r].mean()))
        ref_samples.append(float(gray[max(0, dy - 54) : max(1, dy - 34), dx - r : dx + r].mean()))
    local_paper = float(np.median(ref_samples)) if ref_samples else 245.0

    def _is_dot_dark(cx: int, cy: int) -> bool:
        val = float(gray[cy - r : cy + r, cx - r : cx + r].mean())
        return (local_paper - val) >= 55.0

    dot2 = _is_dot_dark(*V2_DOT_CENTERS[1])
    dot3 = _is_dot_dark(*V2_DOT_CENTERS[2])

    if dot2 and dot3:
        return "v2-p2", V2_PAGE2_SPECS
    if dot2:
        return "v2-p1", V2_PAGE1_SPECS
    return TEMPLATE_VERSION, CELL_SPECS


def extract_profile_from_image(
    img_bgr: np.ndarray,
    profile_name: str = "user",
) -> ExtractionReport:
    """Detect template corners, perspective-rectify, auto-identify v1/v2 page, and extract all glyphs."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    src_quad = find_corner_markers(gray)
    warped_bgr, rotation_deg = _rectify_and_orient(img_bgr, src_quad)
    layout_id, specs = _detect_template_layout(warped_bgr)

    bg_bgr = _estimate_paper_background(warped_bgr)
    norm_bgr = np.clip(warped_bgr.astype(np.float32) / bg_bgr, 0.0, 1.0)
    norm_rgb = norm_bgr[:, :, ::-1]  # BGR -> RGB

    # Canonical baseline span in template pixels (x-height to baseline)
    sample_spec = specs[0]
    baseline_span_px = float(sample_spec.baseline_y - sample_spec.x_height_y)

    profile = HandwritingProfile(
        name=profile_name,
        template_version=TEMPLATE_V2_VERSION if layout_id.startswith("v2") else TEMPLATE_VERSION,
        baseline_span_px=baseline_span_px,
        metadata={"rotation_applied_deg": rotation_deg, "pages_extracted": [layout_id]},
    )

    empty_cells: List[tuple[int, str]] = []
    warning_cells: List[tuple[int, str, List[str]]] = []
    extracted_count = 0

    for spec in specs:
        entry, warnings = _extract_cell_glyph(norm_rgb, spec)
        if entry is None:
            empty_cells.append((spec.index, spec.char))
            continue
        profile.add_glyph(entry)
        extracted_count += 1
        if warnings:
            warning_cells.append((spec.index, spec.char, warnings))

    return ExtractionReport(
        profile=profile,
        extracted_count=extracted_count,
        empty_cells=empty_cells,
        warning_cells=warning_cells,
        marker_centers_detected=[(float(p[0]), float(p[1])) for p in src_quad],
        rotation_applied_deg=rotation_deg,
        rectified_image=warped_bgr,
    )


def _load_images_from_file(path: Path) -> List[np.ndarray]:
    """Load one or more BGR images from PNG/JPG/WEBP/TIFF/PDF/DOCX."""
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        import fitz  # PyMuPDF

        doc = fitz.open(path)
        images: List[np.ndarray] = []
        try:
            for page in doc:
                pix = page.get_pixmap(dpi=DPI, alpha=False)
                arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                images.append(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR))
        finally:
            doc.close()
        if not images:
            raise ValueError(f"PDF has no pages: {path}")
        return images

    if suffix == ".docx":
        images = []
        with zipfile.ZipFile(path, "r") as zf:
            media_names = sorted(
                n for n in zf.namelist()
                if n.startswith("word/media/") and Path(n).suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
            )
            for name in media_names:
                raw = zf.read(name)
                pil = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
                images.append(cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR))
        if not images:
            raise ValueError(f"No embedded images found inside DOCX: {path}")
        return images

    pil = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    return [cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)]


def extract_profile_from_file(
    path: str | Path,
    profile_name: str = "user",
) -> ExtractionReport:
    """Extract a HandwritingProfile from an image, PDF, or DOCX template upload.

    If a PDF/DOCX contains multiple filled template sheets (e.g., v2 page 1 + page 2),
    all pages are merged cleanly into one profile in variant order.
    """
    return extract_profile_from_files([path], profile_name=profile_name)


def extract_profile_from_files(
    paths: List[str | Path],
    profile_name: str = "user",
) -> ExtractionReport:
    """Extract and merge one or more template uploads (e.g., separate Page 1 & Page 2 photos)."""
    if not paths:
        raise ValueError("Provide at least one template file")

    all_images: List[np.ndarray] = []
    for p in paths:
        all_images.extend(_load_images_from_file(Path(p)))

    reports = [extract_profile_from_image(img, profile_name=profile_name) for img in all_images]
    # Keep deterministic variant ordering: v2-p1 before v2-p2 if uploaded out of order
    def _page_sort_key(rep: ExtractionReport) -> tuple[int, str]:
        pages = rep.profile.metadata.get("pages_extracted", [""])
        lid = pages[0] if pages else ""
        order = {"v2-p1": 0, "v2-p2": 1, "v1": 2}
        return (order.get(lid, 9), lid)

    reports.sort(key=_page_sort_key)
    combined = reports[0]
    pages_seen = list(combined.profile.metadata.get("pages_extracted", []))

    for extra_report in reports[1:]:
        combined.profile.merge(extra_report.profile)
        combined.extracted_count += extra_report.extracted_count
        combined.empty_cells.extend(extra_report.empty_cells)
        combined.warning_cells.extend(extra_report.warning_cells)
        pages_seen.extend(extra_report.profile.metadata.get("pages_extracted", []))

    combined.profile.metadata["pages_extracted"] = pages_seen
    return combined
