"""Accuracy tests for template geometry, marker detection, and glyph extraction."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from handwriting.charset import ALL_SLOTS, CELL_SPECS, PAGE_HEIGHT, PAGE_WIDTH
from handwriting.extractor import extract_profile_from_file, extract_profile_from_image
from handwriting.profile import HandwritingProfile
from handwriting.template_gen import generate_template_image

from helpers import apply_phone_photo_distortion, fill_template_synthetic, save_image_inside_docx


def _bbox_aligned_iou(gt_mask: np.ndarray, extracted_alpha: np.ndarray) -> float:
    """Compute IoU between ground-truth binary ink mask and extracted glyph alpha mask."""
    ext_bin = extracted_alpha > 40
    ys, xs = np.where(gt_mask)
    if len(xs) == 0:
        return 1.0 if not ext_bin.any() else 0.0
    # Match the extractor's 2px safety margin (clamped to ROI bounds) so strokes align pixel-for-pixel.
    rh, rw = gt_mask.shape
    x0 = max(0, int(xs.min()) - 2)
    y0 = max(0, int(ys.min()) - 2)
    x1 = min(rw, int(xs.max()) + 3)
    y1 = min(rh, int(ys.max()) + 3)
    gt_crop = gt_mask[y0:y1, x0:x1]

    # Align extracted crop onto same canvas size for comparison
    th = max(gt_crop.shape[0], ext_bin.shape[0])
    tw = max(gt_crop.shape[1], ext_bin.shape[1])
    a = np.zeros((th, tw), dtype=bool)
    b = np.zeros((th, tw), dtype=bool)
    a[: gt_crop.shape[0], : gt_crop.shape[1]] = gt_crop
    b[: ext_bin.shape[0], : ext_bin.shape[1]] = ext_bin

    union = np.logical_or(a, b).sum()
    if union == 0:
        return 1.0
    return float(np.logical_and(a, b).sum()) / float(union)


def _baseline_error(gt_mask: np.ndarray, roi_baseline_y: int, extracted_baseline_offset: float) -> float:
    ys, _ = np.where(gt_mask)
    if len(ys) == 0:
        return 0.0
    gt_y0 = max(0, int(ys.min()) - 2)
    gt_baseline_offset = float(roi_baseline_y - gt_y0)
    return abs(extracted_baseline_offset - gt_baseline_offset)


def test_template_geometry_is_clean_and_non_overlapping() -> None:
    assert len(CELL_SPECS) == 100
    assert len(ALL_SLOTS) == 100
    for i, a in enumerate(CELL_SPECS):
        assert 0 <= a.x0 < a.x1 <= PAGE_WIDTH
        assert 0 <= a.y0 < a.y1 <= PAGE_HEIGHT
        # Label strip strictly above write ROI
        assert a.y0 + 48 <= a.ry0 < a.ry1 < a.y1
        assert a.rx0 > a.wx0 and a.rx1 < a.wx1
        for b in CELL_SPECS[i + 1 :]:
            overlaps = not (a.x1 <= b.x0 or b.x1 <= a.x0 or a.y1 <= b.y0 or b.y1 <= a.y0)
            assert not overlaps, f"Cells {a.index} and {b.index} overlap"


def test_blank_template_extracts_zero_false_positives() -> None:
    tpl = generate_template_image()
    bgr = cv2.cvtColor(np.array(tpl), cv2.COLOR_RGB2BGR)
    report = extract_profile_from_image(bgr)
    assert report.extracted_count == 0, f"Unexpected ink extracted from blank cells: {report.profile.available_chars()}"
    assert len(report.empty_cells) == 100
    assert report.rotation_applied_deg == 0


def test_clean_black_ink_extraction_accuracy() -> None:
    filled, gt_masks = fill_template_synthetic(ink_color=(20, 20, 24))
    bgr = cv2.cvtColor(np.array(filled), cv2.COLOR_RGB2BGR)
    report = extract_profile_from_image(bgr, profile_name="black_test")

    assert report.extracted_count == 100
    assert report.empty_cells == []
    assert report.rotation_applied_deg == 0

    ious = []
    baseline_errs = []
    for spec in CELL_SPECS:
        variants = report.profile.get_variants(spec.char)
        entry = next(v for v in variants if v.cell_index == spec.index)
        ext_arr = np.array(entry.image)
        ious.append(_bbox_aligned_iou(gt_masks[spec.index], ext_arr))
        baseline_errs.append(_baseline_error(gt_masks[spec.index], spec.roi_baseline_y, entry.baseline_offset))

    assert np.median(ious) >= 0.90, f"Median IoU too low: {np.median(ious):.3f}"
    assert np.min(ious) >= 0.72, f"Min IoU too low: {np.min(ious):.3f}"
    assert max(baseline_errs) <= 2.5, f"Max baseline error too high: {max(baseline_errs):.2f}px"


def test_blue_ballpoint_ink_survives_guide_suppression() -> None:
    # Realistic medium-light blue ballpoint pen (high B channel, lower R/G)
    filled, gt_masks = fill_template_synthetic(ink_color=(48, 78, 178))
    bgr = cv2.cvtColor(np.array(filled), cv2.COLOR_RGB2BGR)
    report = extract_profile_from_image(bgr, profile_name="blue_test")

    assert report.extracted_count == 100
    assert report.empty_cells == []

    ious = []
    for spec in CELL_SPECS:
        entry = next(v for v in report.profile.get_variants(spec.char) if v.cell_index == spec.index)
        ious.append(_bbox_aligned_iou(gt_masks[spec.index], np.array(entry.image)))

    assert np.median(ious) >= 0.85, f"Blue pen median IoU too low: {np.median(ious):.3f}"
    assert np.min(ious) >= 0.65, f"Blue pen min IoU too low: {np.min(ious):.3f}"


def test_upside_down_and_90_degree_rotation_auto_orient() -> None:
    filled, _ = fill_template_synthetic(ink_color=(24, 48, 145))

    for deg in (90, 180, 270):
        rotated = filled.rotate(deg, expand=True, fillcolor=(255, 255, 255))
        bgr = cv2.cvtColor(np.array(rotated), cv2.COLOR_RGB2BGR)
        report = extract_profile_from_image(bgr)
        assert report.extracted_count == 100, f"Rotation {deg}° extracted {report.extracted_count}/100"
        assert report.empty_cells == []
        # Spot-check 'A' vs 'V' vertical center / height ratio sanity
        a_glyph = report.profile.get_variants("A")[0]
        p_glyph = report.profile.get_variants("p")[0]
        # 'p' must descend noticeably below the baseline, while 'A' must sit near it
        p_descender = p_glyph.height - p_glyph.baseline_offset
        a_descender = a_glyph.height - a_glyph.baseline_offset
        assert p_descender > a_descender + 10, f"Rotation {deg}° looks mis-oriented: p={p_descender}, A={a_descender}"


def test_phone_photo_distortion_shadow_and_jpeg() -> None:
    filled, gt_masks = fill_template_synthetic(ink_color=(28, 52, 138))
    distorted = apply_phone_photo_distortion(filled, jpeg_quality=75, shadow_strength=0.40, noise_sigma=4.0)
    bgr = cv2.cvtColor(np.array(distorted), cv2.COLOR_RGB2BGR)
    report = extract_profile_from_image(bgr)

    assert report.extracted_count == 100, f"Distorted photo extracted {report.extracted_count}/100"
    assert report.empty_cells == []

    ious = []
    for spec in CELL_SPECS:
        entry = next(v for v in report.profile.get_variants(spec.char) if v.cell_index == spec.index)
        # Measure recall (ink preservation) and bounding-box closeness against ground truth
        gt = gt_masks[spec.index]
        ys, xs = np.where(gt)
        gt_h = int(ys.max() - ys.min()) + 1
        gt_w = int(xs.max() - xs.min()) + 1
        assert abs(entry.height - gt_h) <= 18, f"Char {spec.char!r} height drift: {entry.height} vs {gt_h}"
        assert abs(entry.width - gt_w) <= 18, f"Char {spec.char!r} width drift: {entry.width} vs {gt_w}"
        ious.append(_bbox_aligned_iou(gt, np.array(entry.image)))

    assert np.median(ious) >= 0.70, f"Distorted photo median IoU too low: {np.median(ious):.3f}"


def test_pdf_and_docx_roundtrip_extraction(tmp_path) -> None:
    filled, _ = fill_template_synthetic(ink_color=(22, 42, 118))

    pdf_path = tmp_path / "sample.pdf"
    filled.save(pdf_path, format="PDF", resolution=300.0)
    pdf_report = extract_profile_from_file(pdf_path)
    assert pdf_report.extracted_count == 100

    docx_path = save_image_inside_docx(filled, tmp_path / "sample.docx")
    docx_report = extract_profile_from_file(docx_path)
    assert docx_report.extracted_count == 100


def test_profile_save_load_and_merge_variants(tmp_path) -> None:
    filled_1, _ = fill_template_synthetic(ink_color=(20, 20, 24), variant_offset=0)
    filled_2, _ = fill_template_synthetic(ink_color=(20, 45, 130), variant_offset=1)

    r1 = extract_profile_from_image(cv2.cvtColor(np.array(filled_1), cv2.COLOR_RGB2BGR), profile_name="p1")
    r2 = extract_profile_from_image(cv2.cvtColor(np.array(filled_2), cv2.COLOR_RGB2BGR), profile_name="p2")

    p_dir = tmp_path / "profile"
    r1.profile.save(p_dir)
    loaded = HandwritingProfile.load(p_dir)

    assert loaded.total_glyphs() == 100
    assert len(loaded.get_variants("e")) == 2
    assert len(loaded.get_variants("q")) == 1

    loaded.merge(r2.profile)
    assert loaded.total_glyphs() == 200
    assert len(loaded.get_variants("e")) == 4
    assert len(loaded.get_variants("q")) == 2
