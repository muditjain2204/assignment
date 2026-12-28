"""Accuracy tests for blank-paper sequence capture (no printer required)."""

from __future__ import annotations

import io
from typing import List, Tuple

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from handwriting import api
from handwriting.renderer import RenderOptions, render_text
from handwriting.sequence import SEQUENCE_ROWS, extract_sequence_from_image, format_sequence_guide

FONT_PATH = "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"


def _make_blank_paper_sheet(
    rows: List[str] = SEQUENCE_ROWS,
    ink_color: Tuple[int, int, int] = (24, 48, 145),
    add_ruled_lines: bool = False,
    add_bleed_through: bool = False,
    skew_deg: float = 0.0,
    shadow_strength: float = 0.0,
    noise_sigma: float = 0.0,
    jpeg_quality: int | None = None,
    char_step: int = 155,
    row_step: int = 225,
    font_size: int = 112,
    touch_pair: Tuple[int, int] | None = None,  # (row_idx, char_idx) drawn closer to touch neighbor
) -> Image.Image:
    width = 2000
    height = 2400
    img = Image.new("RGB", (width, height), (252, 250, 246))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT_PATH, size=font_size)

    if add_bleed_through:
        # Faint mirrored text simulating ink soaking through from back of page
        ghost = Image.new("RGB", (width, height), (252, 250, 246))
        gd = ImageDraw.Draw(ghost)
        for r in range(6):
            gd.text((180, 220 + r * 320), "Back side notes bleed through page 12345", fill=(215, 212, 210), font=font)
        ghost = ghost.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        img = Image.blend(img, ghost, alpha=0.65)
        draw = ImageDraw.Draw(img)

    if add_ruled_lines:
        for r_idx in range(len(rows)):
            baseline_y = 260 + r_idx * row_step
            draw.line([(40, baseline_y), (width - 40, baseline_y)], fill=(175, 190, 210), width=3)

    for r_idx, row_text in enumerate(rows):
        baseline_y = 260 + r_idx * row_step
        x = 200
        for c_idx, ch in enumerate(row_text):
            draw.text((x, baseline_y), ch, fill=ink_color, font=font, anchor="ms")
            if touch_pair == (r_idx, c_idx):
                x += 58  # force characters to touch slightly
            else:
                x += char_step

    if abs(skew_deg) > 0.01:
        img = img.rotate(skew_deg, resample=Image.Resampling.BICUBIC, fillcolor=(245, 242, 236))

    arr = np.array(img).astype(np.float32)
    if shadow_strength > 0:
        yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
        grad = 1.0 - shadow_strength * (0.6 * (xx / width) + 0.4 * (yy / height))
        arr = np.clip(arr * grad[:, :, None], 0, 255)

    if noise_sigma > 0:
        rng = np.random.default_rng(77)
        arr = np.clip(arr + rng.normal(0.0, noise_sigma, arr.shape), 0, 255)

    out = Image.fromarray(arr.astype(np.uint8))
    if jpeg_quality is not None:
        buf = io.BytesIO()
        out.save(buf, format="JPEG", quality=jpeg_quality)
        buf.seek(0)
        out = Image.open(buf).convert("RGB")
    return out


def test_sequence_guide_covers_all_82_unique_chars() -> None:
    joined = "".join(SEQUENCE_ROWS)
    assert len(joined) == 82
    assert len(set(joined)) == 82
    guide = format_sequence_guide()
    assert "No Printer Needed" in guide
    assert "Row 1" in guide and "Row 9" in guide


def test_clean_blank_paper_black_and_blue_ink() -> None:
    for ink in [(20, 20, 24), (36, 68, 168)]:
        sheet = _make_blank_paper_sheet(ink_color=ink)
        bgr = cv2.cvtColor(np.array(sheet), cv2.COLOR_RGB2BGR)
        report = extract_sequence_from_image(bgr)

        assert report.detected_row_count == 9
        assert report.extracted_count == 82
        assert len(report.profile.available_chars()) == 82
        for rr in report.row_reports:
            assert rr.final_box_count == rr.expected_count, f"Row {rr.row_index}: {rr.warnings}"

        # Verify baseline ordering sanity: 'p' descends well below baseline, 'A' sits near it
        p_g = report.profile.get_variants("p")[0]
        a_g = report.profile.get_variants("A")[0]
        assert (p_g.height - p_g.baseline_offset) > (a_g.height - a_g.baseline_offset) + 12


def test_notebook_ruled_lines_bleed_through_shadow_and_tilt() -> None:
    sheet = _make_blank_paper_sheet(
        ink_color=(24, 48, 145),
        add_ruled_lines=True,
        add_bleed_through=True,
        skew_deg=3.5,
        shadow_strength=0.35,
        noise_sigma=4.0,
        jpeg_quality=78,
    )
    bgr = cv2.cvtColor(np.array(sheet), cv2.COLOR_RGB2BGR)
    report = extract_sequence_from_image(bgr)

    assert report.detected_row_count == 9
    assert report.extracted_count == 82
    assert abs(report.skew_angle_deg + 3.5) <= 1.25  # rotation cancels +3.5° tilt
    assert len(report.profile.available_chars()) == 82
    for rr in report.row_reports:
        assert rr.final_box_count == rr.expected_count, f"Row {rr.row_index + 1} ({rr.expected_text}) got {rr.final_box_count} expected {rr.expected_count}: {rr.warnings}"
        # Only Row 8 may merge the two separate tick strokes of '"' into one box
        if '"' in rr.expected_text:
            assert rr.raw_box_count in (rr.expected_count, rr.expected_count + 1)
        else:
            assert rr.raw_box_count == rr.expected_count, f"Row {rr.row_index + 1} ({rr.expected_text}) had unexpected raw={rr.raw_box_count}: {rr.warnings}"
        # Verify every extracted character sits right on the expected ~155px sequence pitch (no merged neighbors / edge slivers!)
        xs = [b.cx for b in rr.boxes]
        for i in range(len(xs) - 1):
            step = xs[i + 1] - xs[i]
            assert 125 <= step <= 185, f"Row {rr.row_index + 1} ({rr.expected_text}) char gap drift at idx {i}: {step:.1f}px"


def test_touching_character_split_and_end_to_end_render(tmp_path) -> None:
    # Force 'a' and 'b' in Row 1 to sit close together / touch
    sheet = _make_blank_paper_sheet(ink_color=(22, 42, 118), touch_pair=(0, 0))
    bgr = cv2.cvtColor(np.array(sheet), cv2.COLOR_RGB2BGR)
    report = extract_sequence_from_image(bgr)

    assert report.extracted_count == 82
    assert len(report.profile.available_chars()) == 82

    # Render real assignment text with the sequence-extracted profile
    sample = (
        "No-Printer Test: Hello, World! 123 + 456 = 579.\n"
        "Quotes: \"great\" & 'exact' (100% @ #1) * done_ok?"
    )
    res = render_text(sample, report.profile, RenderOptions(jitter_amount=0.0))
    assert res.missing_chars == {}
    assert res.total_pages == 1
    assert res.save_pdf(tmp_path / "seq_assignment.pdf").exists()


def test_sequence_api_endpoints(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(api, "PROFILES_ROOT", tmp_path / "profiles")
    client = TestClient(api.app)

    g = client.get("/sequence/guide")
    assert g.status_code == 200
    assert g.json()["total_chars"] == 82

    sheet = _make_blank_paper_sheet(ink_color=(22, 42, 118))
    buf = io.BytesIO()
    sheet.save(buf, format="PNG")
    r = client.post(
        "/profiles/extract-sequence",
        files={"file": ("seq.png", buf.getvalue(), "image/png")},
        data={"name": "blank_sheet_user"},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["mode"] == "blank_paper_sequence"
    assert data["extracted_count"] == 82
    assert data["unique_chars"] == 82

    pdf_r = client.post(
        "/render",
        data={
            "profile_id": data["profile_id"],
            "text": "Blank paper works! A + B = 100%.",
            "paper": "lined",
            "ink": "blue",
        },
    )
    assert pdf_r.status_code == 200
    assert pdf_r.headers["x-missing-chars"] == "0"
