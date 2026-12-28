"""Tests for the 2-page v2 multi-variant template (4x lowercase, 2x uppercase) and sequential looping."""

from __future__ import annotations

import io
import string

import cv2
import fitz
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from handwriting import api
from handwriting.charset import (
    PAGE_HEIGHT,
    PAGE_WIDTH,
    V2_PAGE1_SPECS,
    V2_PAGE2_SPECS,
)
from handwriting.extractor import extract_profile_from_files, extract_profile_from_image
from handwriting.renderer import RenderOptions, render_text
from handwriting.template_gen import generate_v2_template_pages, save_v2_template

FONT_PATH = "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"


def _fill_v2_pages_synthetic(ink_color=(22, 42, 118)) -> list[Image.Image]:
    """Fill both v2 template pages with slightly shifted distinct variants per slot."""
    pages = generate_v2_template_pages()
    font = ImageFont.truetype(FONT_PATH, size=106)

    for page, specs in zip(pages, (V2_PAGE1_SPECS, V2_PAGE2_SPECS)):
        draw = ImageDraw.Draw(page)
        for spec in specs:
            # Make each variant visually slightly offset/distinct
            dx = (spec.variant - 1) * 5
            cx = (spec.rx0 + spec.rx1) // 2 + dx
            by = spec.baseline_y
            draw.text((cx, by), spec.char, fill=ink_color, font=font, anchor="ms")
    return pages


def test_v2_template_geometry_and_exact_variant_counts() -> None:
    assert len(V2_PAGE1_SPECS) == 104
    assert len(V2_PAGE2_SPECS) == 82

    # Every lowercase letter appears exactly 4 times on page 1
    p1_counts: dict[str, int] = {}
    for s in V2_PAGE1_SPECS:
        p1_counts[s.char] = p1_counts.get(s.char, 0) + 1
    for ch in string.ascii_lowercase:
        assert p1_counts[ch] == 4, f"Lowercase {ch!r} expected 4 variants, got {p1_counts.get(ch)}"

    # Every uppercase letter appears exactly 2 times on page 2
    p2_counts: dict[str, int] = {}
    for s in V2_PAGE2_SPECS:
        p2_counts[s.char] = p2_counts.get(s.char, 0) + 1
    for ch in string.ascii_uppercase:
        assert p2_counts[ch] == 2, f"Uppercase {ch!r} expected 2 variants, got {p2_counts.get(ch)}"
    for ch in string.digits:
        assert p2_counts[ch] == 1

    # No cell overlaps on either page and all fit inside A4 canvas
    for specs in (V2_PAGE1_SPECS, V2_PAGE2_SPECS):
        for i, a in enumerate(specs):
            assert 0 <= a.x0 < a.x1 <= PAGE_WIDTH
            assert 0 <= a.y0 < a.y1 <= PAGE_HEIGHT
            assert a.ry0 >= a.wy0 and a.ry1 <= a.wy1
            for b in specs[i + 1 :]:
                overlaps = not (a.x1 <= b.x0 or b.x1 <= a.x0 or a.y1 <= b.y0 or b.y1 <= a.y0)
                assert not overlaps, f"Overlap between cell {a.index} and {b.index}"


def test_v2_blank_pages_extract_zero_false_positives() -> None:
    pages = generate_v2_template_pages()
    for page_idx, page in enumerate(pages, start=1):
        rep = extract_profile_from_image(cv2.cvtColor(np.array(page), cv2.COLOR_RGB2BGR))
        expected_layout = f"v2-p{page_idx}"
        assert rep.profile.metadata["pages_extracted"] == [expected_layout]
        assert rep.extracted_count == 0
        assert rep.rotation_applied_deg == 0


def test_v2_extraction_out_of_order_and_rotated_180(tmp_path) -> None:
    p1, p2 = _fill_v2_pages_synthetic(ink_color=(24, 48, 145))

    # Save Page 2 rotated 180° and pass Page 2 BEFORE Page 1 to test auto-ordering & auto-orientation!
    p2_rot = p2.rotate(180, expand=True, fillcolor=(255, 255, 255))
    path1 = tmp_path / "page1.png"
    path2 = tmp_path / "page2_upside_down.png"
    p1.save(path1)
    p2_rot.save(path2)

    report = extract_profile_from_files([path2, path1], profile_name="v2_user")
    assert report.profile.template_version == "v2"
    assert report.profile.metadata["pages_extracted"] == ["v2-p1", "v2-p2"]
    assert report.extracted_count == 186
    assert report.empty_cells == []

    for ch in string.ascii_lowercase:
        assert len(report.profile.get_variants(ch)) == 4
    for ch in string.ascii_uppercase:
        assert len(report.profile.get_variants(ch)) == 2
    for ch in string.digits:
        assert len(report.profile.get_variants(ch)) == 1


def test_v2_pdf_roundtrip_and_strict_sequential_variant_loop(tmp_path) -> None:
    # Build filled 2-page PDF and extract directly
    p1, p2 = _fill_v2_pages_synthetic(ink_color=(20, 20, 24))
    pdf_path = tmp_path / "filled_v2.pdf"
    p1.save(pdf_path, format="PDF", resolution=300.0, save_all=True, append_images=[p2])

    report = extract_profile_from_files([pdf_path], profile_name="seq_loop_test")
    assert report.extracted_count == 186
    profile = report.profile

    # Test EXACT sequential cycling even when jitter_amount > 0!
    sample = "character. i am a good boy, ok go and All Apples Are Awesome!"
    for jitter in (0.0, 0.45):
        res = render_text(
            sample,
            profile,
            RenderOptions(jitter_amount=jitter, cursive_connect=True, seed=99),
        )
        assert res.missing_chars == {}

        # Verify 'o' across the ENTIRE paragraph loops 0 -> 1 -> 2 -> 3 -> 0 -> 1 (good, boy, ok, go, Awesome)
        o_variants = [pg.variant_index for pg in res.placements if pg.char == "o"]
        assert o_variants == [0, 1, 2, 3, 0, 1], f"jitter={jitter}: 'o' sequence was {o_variants}"

        # Verify 'a' in "character" (first 2 occurrences) uses DIFFERENT variants 0 and 1
        a_variants = [pg.variant_index for pg in res.placements if pg.char == "a"]
        assert a_variants[:4] == [0, 1, 2, 3], f"jitter={jitter}: 'a' sequence was {a_variants}"
        assert a_variants[4] == 0

        # Verify uppercase 'A' loops 0 -> 1 -> 0 -> 1
        A_variants = [pg.variant_index for pg in res.placements if pg.char == "A"]
        assert A_variants == [0, 1, 0, 1], f"jitter={jitter}: 'A' sequence was {A_variants}"


def test_v2_api_download_and_multi_file_upload(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(api, "PROFILES_ROOT", tmp_path / "profiles")
    client = TestClient(api.app)

    # Default /template?fmt=pdf serves the 2-page v2 PDF
    r_tpl = client.get("/template?fmt=pdf")
    assert r_tpl.status_code == 200
    doc = fitz.open(stream=r_tpl.content, filetype="pdf")
    assert len(doc) == 2
    doc.close()

    # Individual v2 PNG pages
    assert client.get("/template?fmt=png&version=v2&page=1").status_code == 200
    assert client.get("/template?fmt=png&version=v2&page=2").status_code == 200

    # Upload Page 1 and Page 2 separately via multi-file field 'files'
    p1, p2 = _fill_v2_pages_synthetic(ink_color=(22, 42, 118))
    b1, b2 = io.BytesIO(), io.BytesIO()
    p1.save(b1, format="PNG")
    p2.save(b2, format="PNG")

    r_up = client.post(
        "/profiles/extract",
        files=[
            ("files", ("p2.png", b2.getvalue(), "image/png")),
            ("files", ("p1.png", b1.getvalue(), "image/png")),
        ],
        data={"name": "multi_v2"},
    )
    assert r_up.status_code == 200, r_up.text
    payload = r_up.json()
    assert payload["template_version"] == "v2"
    assert payload["extracted_count"] == 186
    assert payload["variant_counts"]["a"] == 4
    assert payload["variant_counts"]["A"] == 2
    assert payload["variant_counts"]["0"] == 1
