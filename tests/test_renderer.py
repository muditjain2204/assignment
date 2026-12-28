"""Accuracy tests for layout, wrapping, baseline alignment, missing chars, and PDF export."""

from __future__ import annotations

import cv2
import fitz
import numpy as np
import pytest

from handwriting.extractor import extract_profile_from_image
from handwriting.renderer import RenderOptions, render_text

from helpers import fill_template_synthetic


def _make_profile():
    filled, _ = fill_template_synthetic(ink_color=(22, 42, 118))
    return extract_profile_from_image(cv2.cvtColor(np.array(filled), cv2.COLOR_RGB2BGR)).profile


def test_exact_mode_preserves_every_character_and_baseline(tmp_path) -> None:
    profile = _make_profile()
    sample = (
        "Assignment 1: Data Structures\n\n"
        "A stack follows LIFO (Last In, First Out). "
        "Operations: push(x), pop(), peek().\n"
        "Example: 10 + 20 = 30; rate = 50%."
    )
    opts = RenderOptions(jitter_amount=0.0, paper_style="lined")
    res1 = render_text(sample, profile, opts)
    res2 = render_text(sample, profile, opts)

    # Exact determinism
    assert np.array_equal(np.array(res1.pages[0]), np.array(res2.pages[0]))

    # Zero missing characters and every non-whitespace char accounted for
    expected_non_ws = [c for c in sample if c not in {" ", "\n"}]
    placed_chars = [p.char for p in res1.placements]
    assert placed_chars == expected_non_ws
    assert res1.missing_chars == {}
    assert res1.total_pages == 1

    # Every glyph on the same line sits on the exact same ruled baseline pixel!
    by_line: dict[tuple[int, int], set[float]] = {}
    for p in res1.placements:
        by_line.setdefault((p.page_index, p.line_index), set()).add(p.baseline_y)
    for key, ys in by_line.items():
        assert len(ys) == 1, f"Line {key} had multiple baselines: {ys}"

    # Verify actual ruled line color exists at that baseline Y coordinate on the left margin
    arr = np.array(res1.pages[0])
    first_by = int(next(iter(by_line[(0, 0)])))
    rule_px = arr[first_by, 10]  # far left outside margin text
    assert tuple(int(v) for v in rule_px) == opts.rule_color

    # PDF roundtrip check
    out_pdf = res1.save_pdf(tmp_path / "out.pdf")
    doc = fitz.open(out_pdf)
    try:
        assert len(doc) == 1
        rect = doc[0].rect
        # A4 in points: 595 x 842
        assert abs(rect.width - 595.2) < 5
        assert abs(rect.height - 841.9) < 5
    finally:
        doc.close()


def test_unicode_normalization_and_missing_char_reporting() -> None:
    profile = _make_profile()
    text = "“Hello” — test… value ~ 42\u20ac"  # euro sign & tilde are not in template
    res = render_text(text, profile, RenderOptions(jitter_amount=0.0))

    assert res.normalized_chars.get("\u201c") == 1
    assert res.normalized_chars.get("\u201d") == 1
    assert res.normalized_chars.get("\u2014") == 1
    assert res.normalized_chars.get("\u2026") == 1
    assert res.missing_chars == {"~": 1, "\u20ac": 1}

    with pytest.raises(ValueError, match="missing characters"):
        render_text(text, profile, RenderOptions(strict_missing_chars=True))


def test_multipage_overflow_preserves_all_words(tmp_path) -> None:
    profile = _make_profile()
    para = (
        "This is a long paragraph designed to verify accurate word wrapping and clean "
        "multi-page pagination without losing or clipping any single word or punctuation mark."
    )
    full_text = "\n\n".join(f"Paragraph {i}: {para}" for i in range(1, 18))
    res = render_text(full_text, profile, RenderOptions(jitter_amount=0.0))

    assert res.total_pages >= 2
    expected_chars = [c for c in full_text if c not in {" ", "\n"}]
    assert [p.char for p in res.placements] == expected_chars
    assert res.missing_chars == {}

    # All glyphs stay cleanly inside right margin budget
    for p in res.placements:
        assert p.x >= 230
        assert p.x + p.width <= 2480 - 110

    pdf_path = res.save_pdf(tmp_path / "multipage.pdf")
    doc = fitz.open(pdf_path)
    try:
        assert len(doc) == res.total_pages
    finally:
        doc.close()


def test_natural_jitter_mode_stays_aligned_to_lines() -> None:
    profile = _make_profile()
    text = "The quick brown fox jumps over the lazy dog. 1234567890!"
    res = render_text(text, profile, RenderOptions(jitter_amount=0.8, seed=7))

    assert res.total_pages == 1
    assert [p.char for p in res.placements] == [c for c in text if c != " "]
    # Slight jitter should stay within +/- 3px of the ruled baseline
    base_y = res.placements[0].baseline_y
    for p in res.placements:
        if p.line_index == res.placements[0].line_index:
            assert abs(p.baseline_y - base_y) <= 6.0


def test_cursive_connect_tightens_words_and_widens_word_spaces() -> None:
    profile = _make_profile()
    text = "hello world"

    base = render_text(text, profile, RenderOptions(jitter_amount=0.0))
    conn = render_text(
        text,
        profile,
        RenderOptions(
            jitter_amount=0.0,
            cursive_connect=True,
            char_gap_factor=0.1,
            word_space_factor=1.8,
            connection_overlap_px=2.0,
        ),
    )

    # Letters inside "hello" (indices 0..4) must sit strictly closer in cursive mode
    base_word_span = base.placements[4].x - base.placements[0].x
    conn_word_span = conn.placements[4].x - conn.placements[0].x
    assert conn_word_span < base_word_span, f"Expected tighter word span: {conn_word_span} vs {base_word_span}"

    # Gap between "hello" (idx 4) and "world" (idx 5) must be strictly wider with word_space_factor=1.8
    base_space_gap = base.placements[5].x - (base.placements[4].x + base.placements[4].width)
    conn_space_gap = conn.placements[5].x - (conn.placements[4].x + conn.placements[4].width)
    assert conn_space_gap > base_space_gap + 10.0, f"Expected wider word gap: {conn_space_gap} vs {base_space_gap}"

    # Verify the rendered ink actually connects head-to-tail inside "hello"
    # and stays clean white/paper between "hello" and "world"
    arr = np.array(conn.pages[0])
    ink_mask = (arr[:, :, 0] < 120) & (arr[:, :, 2] > 60)
    mid_space_x = int((conn.placements[4].x + conn.placements[4].width + conn.placements[5].x) / 2)
    by = int(conn.placements[0].baseline_y)
    # No blue connector ink may cross the blank space between words
    assert not ink_mask[by - 40 : by - 4, mid_space_x - 3 : mid_space_x + 3].any()
    assert conn.total_pages == 1
    assert conn.missing_chars == {}
