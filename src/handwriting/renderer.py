"""Accurate A4 assignment page renderer with exact baseline alignment and PDF export."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

from .charset import DPI, PAGE_HEIGHT, PAGE_WIDTH, UNICODE_NORMALIZATION_MAP
from .profile import GlyphEntry, HandwritingProfile


@dataclass
class RenderOptions:
    """Rendering controls — default is accurate/deterministic mode for verification."""

    page_width: int = PAGE_WIDTH
    page_height: int = PAGE_HEIGHT
    dpi: int = DPI

    # Margins in pixels (at 300 DPI: ~210px = ~18mm)
    margin_left: int = 230
    margin_right: int = 170
    margin_top: int = 260
    margin_bottom: int = 190

    # Paper styling
    paper_style: str = "lined"  # "lined" or "plain"
    paper_color: Tuple[int, int, int] = (255, 255, 255)
    paper_grain: bool = False  # subtle real-paper texture
    rule_color: Tuple[int, int, int] = (198, 214, 232)
    margin_line_color: Tuple[int, int, int] = (232, 180, 180)
    show_margin_line: bool = True

    # Typography & ink
    line_spacing_px: int = 108  # distance between ruled lines (~9.1mm at 300 DPI)
    target_x_height_px: float = 34.0  # scales user's glyphs uniformly to fit line spacing accurately
    ink_color: Tuple[int, int, int] = (22, 42, 118)  # realistic dark blue ballpoint pen
    tab_spaces: int = 4

    # Spacing & cursive head-to-tail connection controls
    char_gap_factor: float = 1.0  # < 1.0 brings letters closer inside a word; 0.0 = tight touch
    word_space_factor: float = 1.0  # > 1.0 adds wider gaps between words
    cursive_connect: bool = False  # True = connect each letter's tail point to the next letter's head point
    connection_overlap_px: float = 2.0  # slight kiss/overlap between head & tail in cursive mode
    connector_thickness_px: float = 0.0  # 0.0 = auto-estimate from user's stroke thickness
    max_connector_len_px: float = 26.0  # safety cap so awkward jumps never draw ugly long slashes

    # Accuracy vs natural variation
    jitter_amount: float = 0.0  # 0.0 = exact deterministic baseline mode; 0.5-1.0 = subtle human variation
    seed: int = 42
    strict_missing_chars: bool = False  # if True, raise ValueError on any character missing from profile
    draw_missing_placeholder: bool = True


@dataclass
class PlacedGlyph:
    """Exact placement record for accuracy auditing and automated verification."""

    char: str
    page_index: int
    line_index: int
    x: float
    baseline_y: float
    draw_y: float
    width: int
    height: int
    is_missing: bool = False


@dataclass
class PageLayoutMetrics:
    page_index: int
    line_count: int
    word_count: int
    char_count: int


@dataclass
class RenderResult:
    pages: List[Image.Image]
    total_pages: int
    total_chars_rendered: int
    total_words_rendered: int
    missing_chars: Dict[str, int] = field(default_factory=dict)
    normalized_chars: Dict[str, int] = field(default_factory=dict)
    page_metrics: List[PageLayoutMetrics] = field(default_factory=list)
    placements: List[PlacedGlyph] = field(default_factory=list)

    def save_pdf(self, path: str | Path, dpi: int = DPI) -> Path:
        out_path = Path(path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.pages:
            raise ValueError("No pages to save")
        first, rest = self.pages[0], self.pages[1:]
        first.save(out_path, format="PDF", resolution=float(dpi), save_all=True, append_images=rest)
        return out_path

    def save_pngs(self, directory: str | Path, prefix: str = "page") -> List[Path]:
        out_dir = Path(directory)
        out_dir.mkdir(parents=True, exist_ok=True)
        paths: List[Path] = []
        for idx, page in enumerate(self.pages, start=1):
            p = out_dir / f"{prefix}_{idx:03d}.png"
            page.save(p, format="PNG", dpi=(DPI, DPI))
            paths.append(p)
        return paths


def normalize_text(text: str, tab_spaces: int = 4) -> tuple[str, Dict[str, int]]:
    """Normalize line endings, tabs, and smart Unicode punctuation while tracking replacements."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " " * tab_spaces)
    normalized_counts: Dict[str, int] = {}
    out_chars: List[str] = []
    for ch in text:
        if ch in UNICODE_NORMALIZATION_MAP:
            repl = UNICODE_NORMALIZATION_MAP[ch]
            normalized_counts[ch] = normalized_counts.get(ch, 0) + 1
            out_chars.append(repl)
        else:
            out_chars.append(ch)
    return "".join(out_chars), normalized_counts


def _make_blank_page(options: RenderOptions, page_seed: int = 0) -> tuple[Image.Image, List[int]]:
    """Create a blank or ruled A4 page and return (image, baseline_y_positions)."""
    if options.paper_grain:
        rng = np.random.default_rng(options.seed + page_seed * 101)
        noise = rng.normal(0.0, 2.2, (options.page_height, options.page_width, 1))
        arr = np.full((options.page_height, options.page_width, 3), options.paper_color, dtype=np.float32) + noise
        page = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    else:
        page = Image.new("RGB", (options.page_width, options.page_height), options.paper_color)
    draw = ImageDraw.Draw(page)

    baselines: List[int] = []
    y = options.margin_top + options.line_spacing_px
    max_y = options.page_height - options.margin_bottom
    while y <= max_y:
        baselines.append(y)
        if options.paper_style == "lined":
            draw.line([(0, y), (options.page_width, y)], fill=options.rule_color, width=2)
        y += options.line_spacing_px

    if options.paper_style == "lined" and options.show_margin_line:
        # Top header double rule
        header_y = options.margin_top
        draw.line([(0, header_y), (options.page_width, header_y)], fill=options.margin_line_color, width=3)
        draw.line([(0, header_y + 10), (options.page_width, header_y + 10)], fill=options.margin_line_color, width=2)
        # Left vertical margin line
        mx = options.margin_left - 24
        draw.line([(mx, 0), (mx, options.page_height)], fill=options.margin_line_color, width=3)

    return page, baselines


def _compute_scale_factor(profile: HandwritingProfile, options: RenderOptions) -> float:
    """Compute a uniform scale factor so the user's handwriting fits the line spacing accurately."""
    metrics = profile.compute_metrics()
    ref_x_h = metrics["median_x_height"]
    if ref_x_h <= 0:
        return 0.45
    scale = options.target_x_height_px / ref_x_h
    # Guard against extreme outliers (e.g., if only punctuation was extracted)
    return max(0.18, min(1.2, scale))


@dataclass
class AnchorMetrics:
    """Head (left entry) and tail (right exit) ink anchors in scaled glyph coordinates."""

    head_x: float
    head_y: float  # relative to top of scaled glyph image
    tail_x: float
    tail_y: float  # relative to top of scaled glyph image
    stroke_width: float


def _find_head_tail_anchors(alpha_img: Image.Image, scaled_baseline: float, target_x_h: float) -> AnchorMetrics:
    """Locate the left entry (head) and right exit (tail) stroke endpoints of a glyph.

    Searches primarily inside the lowercase body band around the baseline so detached
    dots on 'i'/'j' or tall descender loops on 'g'/'y' never hijack the connection point.
    """
    arr = np.array(alpha_img)
    h, w = arr.shape
    mask = arr > 45
    if not mask.any():
        return AnchorMetrics(0.0, scaled_baseline * 0.7, float(w), scaled_baseline * 0.7, 2.5)

    # Focus on body zone around baseline: [baseline - 1.05 * x_h, baseline + 0.15 * x_h]
    y_lo = max(0, int(round(scaled_baseline - target_x_h * 1.05)))
    y_hi = min(h, int(round(scaled_baseline + target_x_h * 0.18)))
    body = mask[y_lo:y_hi, :]
    if not body.any():
        body = mask
        y_lo = 0

    ys, xs = np.where(body)
    x_min = int(xs.min())
    x_max = int(xs.max())
    span_w = max(1, x_max - x_min + 1)
    band = max(2, min(6, int(round(span_w * 0.14))))

    left_ys = ys[xs <= x_min + band] + y_lo
    right_ys = ys[xs >= x_max - band] + y_lo

    head_y = float(np.median(left_ys)) if len(left_ys) else float(scaled_baseline - target_x_h * 0.35)
    tail_y = float(np.median(right_ys)) if len(right_ys) else float(scaled_baseline - target_x_h * 0.25)

    # Estimate typical stroke thickness from vertical run lengths along occupied columns
    col_counts = mask.sum(axis=0)
    occ = col_counts[col_counts > 0]
    # Vertical cross-section thickness is roughly the lower-quartile run density per column
    stroke_est = float(np.clip(np.percentile(occ, 25) * 0.75, 2.0, 4.8)) if len(occ) else 2.6

    return AnchorMetrics(
        head_x=float(x_min),
        head_y=head_y,
        tail_x=float(x_max),
        tail_y=tail_y,
        stroke_width=stroke_est,
    )


def _draw_bezier_connector(
    page: Image.Image,
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    ink_color: Tuple[int, int, int],
    width: float,
    baseline_y: float,
) -> None:
    """Draw a smooth anti-aliased quadratic Bezier ligature from tail p0 to head p1."""
    x0, y0 = p0
    x1, y1 = p1
    dist = float(np.hypot(x1 - x0, y1 - y0))
    if dist < 0.8:
        return

    # Slight downward cursive curve toward baseline so joins look hand-drawn instead of rigid
    mid_x = (x0 + x1) / 2.0
    mid_y = (y0 + y1) / 2.0
    sag = min(4.5, dist * 0.18)
    # Bias sag slightly toward baseline if midpoint floats above it
    ctrl_y = mid_y + (sag if mid_y < baseline_y - 2.0 else sag * 0.35)
    ctrl_x = mid_x

    # Supersample 2x inside a tight local RGBA patch for razor-smooth anti-aliased curve
    pad = max(6, int(np.ceil(width)) + 4)
    bx0 = max(0, int(np.floor(min(x0, x1, ctrl_x))) - pad)
    by0 = max(0, int(np.floor(min(y0, y1, ctrl_y))) - pad)
    bx1 = min(page.width, int(np.ceil(max(x0, x1, ctrl_x))) + pad)
    by1 = min(page.height, int(np.ceil(max(y0, y1, ctrl_y))) + pad)
    pw, ph = bx1 - bx0, by1 - by0
    if pw <= 0 or ph <= 0:
        return

    ss = 2
    alpha_patch = Image.new("L", (pw * ss, ph * ss), 0)
    ad = ImageDraw.Draw(alpha_patch)

    steps = max(12, int(dist * 1.5))
    pts = []
    for i in range(steps + 1):
        t = i / float(steps)
        inv = 1.0 - t
        px = inv * inv * x0 + 2 * inv * t * ctrl_x + t * t * x1
        py = inv * inv * y0 + 2 * inv * t * ctrl_y + t * t * y1
        pts.append(((px - bx0) * ss, (py - by0) * ss))

    w_px = max(2, int(round(width * ss)))
    ad.line(pts, fill=235, width=w_px, joint="curve")
    r = max(1, w_px // 2)
    for ex, ey in (pts[0], pts[-1]):
        ad.ellipse([ex - r, ey - r, ex + r, ey + r], fill=235)

    alpha_smooth = alpha_patch.resize((pw, ph), Image.Resampling.LANCZOS)
    ink_layer = Image.new("RGB", (pw, ph), ink_color)
    page.paste(ink_layer, (bx0, by0), alpha_smooth)


def _should_connect_pair(prev_ch: Optional[str], cur_ch: str) -> bool:
    """Only draw cursive ligature bridges between naturally connected letter pairs."""
    if prev_ch is None:
        return False
    # Always connect lowercase -> lowercase inside a word
    if prev_ch.islower() and cur_ch.islower():
        return True
    # Select capitals that naturally flow out of their bottom-right stroke into lowercase
    flow_caps = set("ABCDEFGHKLMNQRU")
    if prev_ch in flow_caps and cur_ch.islower():
        return True
    return False


def _choose_glyph(
    profile: HandwritingProfile,
    ch: str,
    last_variant: Dict[str, int],
    rng: random.Random,
    jitter_amount: float,
) -> Optional[GlyphEntry]:
    variants = profile.get_variants(ch)
    if not variants:
        return None
    if len(variants) == 1:
        return variants[0]
    if jitter_amount > 0:
        prev = last_variant.get(ch, -1)
        choices = [i for i in range(len(variants)) if i != prev]
        pick = rng.choice(choices) if choices else 0
    else:
        # Deterministic round-robin cycling so tests remain reproducible while still using variants
        pick = (last_variant.get(ch, -1) + 1) % len(variants)
    last_variant[ch] = pick
    return variants[pick]


def _measure_char_advance(
    ch: str,
    glyph: Optional[GlyphEntry],
    scale: float,
    space_w: float,
    char_gap: float,
    missing_w: float,
) -> float:
    if ch == " ":
        return space_w
    if glyph is None:
        return missing_w + char_gap
    return glyph.width * scale + char_gap


def _wrap_paragraph_to_lines(
    paragraph: str,
    profile: HandwritingProfile,
    max_line_width: float,
    scale: float,
    space_w: float,
    char_gap: float,
    missing_w: float,
) -> List[str]:
    """Wrap a paragraph strictly preserving every token and space structure."""
    if not paragraph:
        return [""]

    # Preserve leading indentation
    leading_spaces = len(paragraph) - len(paragraph.lstrip(" "))
    prefix = " " * leading_spaces
    content = paragraph[leading_spaces:]
    if not content:
        return [prefix]

    def text_width(s: str) -> float:
        total = 0.0
        for ch in s:
            if ch == " ":
                total += space_w
            else:
                vs = profile.get_variants(ch)
                if not vs:
                    total += missing_w + char_gap
                else:
                    avg_w = sum(v.width for v in vs) / len(vs)
                    total += avg_w * scale + char_gap
        return total

    words = content.split(" ")
    lines: List[str] = []
    cur = prefix

    for word in words:
        if word == "":
            # Preserve intentional double spaces inside a line
            candidate = cur + " "
            if text_width(candidate) <= max_line_width:
                cur = candidate
            continue

        candidate = word if (cur == "" or cur == prefix) else f"{cur} {word}"
        if text_width(candidate) <= max_line_width:
            cur = candidate
            continue

        # Flush current line if it has actual content
        if cur.strip():
            lines.append(cur)
            cur = ""

        # If a single word is wider than a full line, split it cleanly by character
        if text_width(word) > max_line_width:
            chunk = ""
            for ch in word:
                if chunk and text_width(chunk + ch) > max_line_width:
                    lines.append(chunk)
                    chunk = ch
                else:
                    chunk += ch
            cur = chunk
        else:
            cur = word

    if cur or not lines:
        lines.append(cur)

    return lines


def render_text(
    text: str,
    profile: HandwritingProfile,
    options: Optional[RenderOptions] = None,
) -> RenderResult:
    """Render assignment text onto one or more A4 pages using the user's extracted glyphs."""
    opts = options or RenderOptions()
    rng = random.Random(opts.seed)

    clean_text, normalized_chars = normalize_text(text, tab_spaces=opts.tab_spaces)
    scale = _compute_scale_factor(profile, opts)
    metrics = profile.compute_metrics()

    space_w = metrics["recommended_space_width"] * scale * opts.word_space_factor
    if opts.cursive_connect and opts.char_gap_factor == 1.0:
        # Tight natural touch inside words when cursive mode is enabled
        char_gap = -opts.connection_overlap_px
    else:
        char_gap = metrics["recommended_char_gap"] * scale * opts.char_gap_factor
        if opts.cursive_connect:
            char_gap -= opts.connection_overlap_px
    missing_w = max(opts.target_x_height_px * 0.65, 18.0)
    max_line_w = float(opts.page_width - opts.margin_left - opts.margin_right)

    # Check missing chars ahead of time if strict mode is enabled
    missing_chars: Dict[str, int] = {}
    for ch in clean_text:
        if ch in {" ", "\n"}:
            continue
        if not profile.has_char(ch):
            missing_chars[ch] = missing_chars.get(ch, 0) + 1

    if opts.strict_missing_chars and missing_chars:
        raise ValueError(f"Profile is missing characters: {sorted(missing_chars.keys())}")

    # Wrap all paragraphs into lines
    wrapped_lines: List[str] = []
    for para in clean_text.split("\n"):
        wrapped_lines.extend(
            _wrap_paragraph_to_lines(para, profile, max_line_w, scale, space_w, char_gap, missing_w)
        )

    pages: List[Image.Image] = []
    page_metrics: List[PageLayoutMetrics] = []
    placements: List[PlacedGlyph] = []
    last_variant: Dict[str, int] = {}

    cur_page, baselines = _make_blank_page(opts)
    if not baselines:
        raise ValueError("Page margins and line_spacing_px leave zero lines per page.")
    cur_draw = ImageDraw.Draw(cur_page)
    lines_per_page = len(baselines)

    page_idx = 0
    line_in_page = 0
    cur_page_words = 0
    cur_page_chars = 0
    cur_page_lines = 0
    total_words = 0
    total_chars = 0

    for line in wrapped_lines:
        if line_in_page >= lines_per_page:
            pages.append(cur_page)
            page_metrics.append(
                PageLayoutMetrics(
                    page_index=page_idx,
                    line_count=cur_page_lines,
                    word_count=cur_page_words,
                    char_count=cur_page_chars,
                )
            )
            page_idx += 1
            cur_page, baselines = _make_blank_page(opts, page_seed=page_idx)
            cur_draw = ImageDraw.Draw(cur_page)
            line_in_page = 0
            cur_page_words = 0
            cur_page_chars = 0
            cur_page_lines = 0

        baseline_y = float(baselines[line_in_page])
        x = float(opts.margin_left)
        if opts.jitter_amount > 0:
            x += rng.uniform(-6.0, 6.0) * opts.jitter_amount

        if line.strip():
            line_words = len(line.split())
            cur_page_words += line_words
            total_words += line_words
            cur_page_lines += 1

        prev_char: Optional[str] = None
        prev_tail_abs: Optional[Tuple[float, float]] = None
        prev_stroke_w: float = 2.6

        for ch in line:
            if ch == " ":
                step = space_w
                if opts.jitter_amount > 0:
                    step *= 1.0 + rng.uniform(-0.08, 0.10) * opts.jitter_amount
                x += step
                prev_char = None
                prev_tail_abs = None
                continue

            glyph = _choose_glyph(profile, ch, last_variant, rng, opts.jitter_amount)
            if glyph is None:
                if opts.draw_missing_placeholder:
                    bx0 = round(x)
                    bx1 = round(x + missing_w)
                    by0 = round(baseline_y - opts.target_x_height_px)
                    by1 = round(baseline_y)
                    cur_draw.rectangle([bx0, by0, bx1, by1], outline=(220, 60, 60), width=2)
                placements.append(
                    PlacedGlyph(
                        char=ch,
                        page_index=page_idx,
                        line_index=line_in_page,
                        x=x,
                        baseline_y=baseline_y,
                        draw_y=baseline_y - opts.target_x_height_px,
                        width=round(missing_w),
                        height=round(opts.target_x_height_px),
                        is_missing=True,
                    )
                )
                x += missing_w + max(0.0, char_gap)
                cur_page_chars += 1
                total_chars += 1
                prev_char = None
                prev_tail_abs = None
                continue

            # Uniform scale + optional subtle human jitter
            local_scale = scale
            dy = 0.0
            angle = 0.0
            gap_extra = 0.0
            if opts.jitter_amount > 0:
                local_scale *= 1.0 + rng.uniform(-0.035, 0.035) * opts.jitter_amount
                dy = rng.uniform(-1.8, 1.8) * opts.jitter_amount
                angle = rng.uniform(-1.8, 1.8) * opts.jitter_amount
                gap_extra = rng.uniform(-0.8, 1.2) * opts.jitter_amount if not opts.cursive_connect else rng.uniform(-0.6, 0.6) * opts.jitter_amount

            nw = max(1, round(glyph.width * local_scale))
            nh = max(1, round(glyph.height * local_scale))
            alpha_img = glyph.image.resize((nw, nh), Image.Resampling.LANCZOS)

            scaled_baseline = glyph.baseline_offset * local_scale
            if angle != 0.0:
                alpha_img = alpha_img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
                height_growth = (alpha_img.height - nh) / 2.0
                width_growth = (alpha_img.width - nw) / 2.0
                draw_x = round(x - width_growth)
                draw_y = round(baseline_y + dy - scaled_baseline - height_growth)
            else:
                draw_x = round(x)
                draw_y = round(baseline_y + dy - scaled_baseline)

            anchors: Optional[AnchorMetrics] = None
            if opts.cursive_connect:
                # Measure anchors in the final rendered alpha patch (accounting for rotation/scale)
                eff_baseline = (baseline_y + dy) - draw_y
                anchors = _find_head_tail_anchors(alpha_img, eff_baseline, opts.target_x_height_px)
                cur_head_abs = (draw_x + anchors.head_x, draw_y + anchors.head_y)

                # Head-to-tail alignment: pull glyph left so its head kisses previous glyph's tail!
                if _should_connect_pair(prev_char, ch) and prev_tail_abs is not None:
                    target_head_x = prev_tail_abs[0] - opts.connection_overlap_px
                    shift_x = target_head_x - cur_head_abs[0]
                    # Clamp shift to keep tight spacing natural without smashing wide letters together
                    shift_x = max(-max(8.0, nw * 0.35), min(shift_x, 12.0))
                    draw_x = round(draw_x + shift_x)
                    x += shift_x
                    cur_head_abs = (draw_x + anchors.head_x, draw_y + anchors.head_y)

                    bridge_len = float(np.hypot(cur_head_abs[0] - prev_tail_abs[0], cur_head_abs[1] - prev_tail_abs[1]))
                    if bridge_len <= opts.max_connector_len_px:
                        bridge_w = (
                            opts.connector_thickness_px
                            if opts.connector_thickness_px > 0
                            else (prev_stroke_w + anchors.stroke_width) / 2.0
                        )
                        _draw_bezier_connector(
                            cur_page,
                            prev_tail_abs,
                            cur_head_abs,
                            opts.ink_color,
                            bridge_w,
                            baseline_y,
                        )

            # Composite tinted ink using glyph alpha mask
            ink_layer = Image.new("RGB", alpha_img.size, opts.ink_color)
            cur_page.paste(ink_layer, (draw_x, draw_y), alpha_img)

            placements.append(
                PlacedGlyph(
                    char=ch,
                    page_index=page_idx,
                    line_index=line_in_page,
                    x=x,
                    baseline_y=baseline_y + dy,
                    draw_y=float(draw_y),
                    width=nw,
                    height=nh,
                    is_missing=False,
                )
            )

            if opts.cursive_connect and anchors is not None:
                prev_tail_abs = (draw_x + anchors.tail_x, draw_y + anchors.tail_y)
                prev_stroke_w = anchors.stroke_width
                # Advance x directly from the actual placed tail endpoint for tight consistent rhythm
                x = draw_x + anchors.tail_x + max(0.0, char_gap + opts.connection_overlap_px) + gap_extra
                prev_char = ch
            else:
                x += nw + char_gap + gap_extra
                prev_char = ch
                prev_tail_abs = None

            cur_page_chars += 1
            total_chars += 1

        line_in_page += 1

    # Flush final page
    pages.append(cur_page)
    page_metrics.append(
        PageLayoutMetrics(
            page_index=page_idx,
            line_count=cur_page_lines,
            word_count=cur_page_words,
            char_count=cur_page_chars,
        )
    )

    return RenderResult(
        pages=pages,
        total_pages=len(pages),
        total_chars_rendered=total_chars,
        total_words_rendered=total_words,
        missing_chars=missing_chars,
        normalized_chars=normalized_chars,
        page_metrics=page_metrics,
        placements=placements,
    )
