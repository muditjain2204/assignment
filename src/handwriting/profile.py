"""Handwriting profile storage (extracted glyph masks + baseline & sizing metrics)."""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from PIL import Image

from .charset import char_to_slug


@dataclass
class GlyphEntry:
    """Single extracted character variant stored as a grayscale alpha mask image."""

    char: str
    variant: int
    image: Image.Image  # Mode 'L': 0=transparent paper, 255=solid ink
    baseline_offset: float  # px from top of `image` down to the template baseline line
    ink_coverage: float  # fraction of pixels containing ink (0..1)
    cell_index: int = -1
    warnings: List[str] = field(default_factory=list)
    filename: str = ""

    @property
    def width(self) -> int:
        return self.image.width

    @property
    def height(self) -> int:
        return self.image.height

    def to_metadata(self) -> dict:
        return {
            "char": self.char,
            "variant": self.variant,
            "filename": self.filename,
            "width": self.width,
            "height": self.height,
            "baseline_offset": round(self.baseline_offset, 2),
            "ink_coverage": round(self.ink_coverage, 5),
            "cell_index": self.cell_index,
            "warnings": list(self.warnings),
        }


@dataclass
class HandwritingProfile:
    """Collection of extracted glyph variants plus reference typographic metrics."""

    name: str = "default"
    template_version: str = "v1"
    glyphs: Dict[str, List[GlyphEntry]] = field(default_factory=dict)
    x_height_px: float = 0.0  # estimated cap/lowercase reference height from template
    baseline_span_px: float = 0.0  # distance from x_height to baseline in template px
    metadata: dict = field(default_factory=dict)

    def add_glyph(self, entry: GlyphEntry) -> None:
        bucket = self.glyphs.setdefault(entry.char, [])
        entry.variant = len(bucket)
        if not entry.filename:
            entry.filename = f"{char_to_slug(entry.char)}_v{entry.variant}.png"
        bucket.append(entry)

    def has_char(self, ch: str) -> bool:
        return bool(self.glyphs.get(ch))

    def get_variants(self, ch: str) -> List[GlyphEntry]:
        return self.glyphs.get(ch, [])

    def available_chars(self) -> List[str]:
        return sorted(self.glyphs.keys())

    def total_glyphs(self) -> int:
        return sum(len(v) for v in self.glyphs.values())

    def compute_metrics(self) -> dict:
        """Compute robust typographic metrics directly from extracted glyphs."""
        lower_widths = [
            g.width
            for ch in "acemnorsuvwxz"
            for g in self.glyphs.get(ch, [])
            if g.width > 0
        ]
        all_widths = [g.width for vs in self.glyphs.values() for g in vs if g.width > 0]
        lower_heights = [
            g.baseline_offset
            for ch in "acemnorsuvwxz"
            for g in self.glyphs.get(ch, [])
            if g.baseline_offset > 0
        ]
        cap_heights = [
            g.baseline_offset
            for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            for g in self.glyphs.get(ch, [])
            if g.baseline_offset > 0
        ]

        median_lower_w = float(statistics.median(lower_widths)) if lower_widths else (
            float(statistics.median(all_widths)) if all_widths else 55.0
        )
        median_x_h = float(statistics.median(lower_heights)) if lower_heights else (
            self.baseline_span_px if self.baseline_span_px > 0 else 72.0
        )
        median_cap_h = float(statistics.median(cap_heights)) if cap_heights else median_x_h * 1.45

        return {
            "median_lower_width": round(median_lower_w, 2),
            "median_x_height": round(median_x_h, 2),
            "median_cap_height": round(median_cap_h, 2),
            "recommended_space_width": round(max(median_lower_w * 0.72, 24.0), 2),
            "recommended_char_gap": round(max(median_lower_w * 0.14, 4.0), 2),
        }

    def save(self, directory: str | Path) -> Path:
        """Persist profile metadata and glyph alpha PNGs to a folder."""
        out_dir = Path(directory)
        glyphs_dir = out_dir / "glyphs"
        glyphs_dir.mkdir(parents=True, exist_ok=True)

        entries_meta = []
        for ch in sorted(self.glyphs.keys()):
            for idx, entry in enumerate(self.glyphs[ch]):
                entry.variant = idx
                entry.filename = f"{char_to_slug(ch)}_v{idx}.png"
                entry.image.save(glyphs_dir / entry.filename, format="PNG")
                entries_meta.append(entry.to_metadata())

        payload = {
            "name": self.name,
            "template_version": self.template_version,
            "x_height_px": round(self.x_height_px, 2),
            "baseline_span_px": round(self.baseline_span_px, 2),
            "total_unique_chars": len(self.glyphs),
            "total_glyphs": len(entries_meta),
            "metrics": self.compute_metrics(),
            "metadata": self.metadata,
            "glyphs": entries_meta,
        }
        (out_dir / "profile.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return out_dir

    @classmethod
    def load(cls, directory: str | Path) -> "HandwritingProfile":
        """Load a previously saved profile from disk."""
        src_dir = Path(directory)
        payload = json.loads((src_dir / "profile.json").read_text(encoding="utf-8"))
        profile = cls(
            name=payload.get("name", "default"),
            template_version=payload.get("template_version", "v1"),
            x_height_px=float(payload.get("x_height_px", 0.0)),
            baseline_span_px=float(payload.get("baseline_span_px", 0.0)),
            metadata=payload.get("metadata", {}),
        )
        glyphs_dir = src_dir / "glyphs"
        for item in payload.get("glyphs", []):
            img_path = glyphs_dir / item["filename"]
            img = Image.open(img_path).convert("L")
            entry = GlyphEntry(
                char=item["char"],
                variant=int(item["variant"]),
                image=img,
                baseline_offset=float(item["baseline_offset"]),
                ink_coverage=float(item["ink_coverage"]),
                cell_index=int(item.get("cell_index", -1)),
                warnings=list(item.get("warnings", [])),
                filename=item["filename"],
            )
            profile.glyphs.setdefault(entry.char, []).append(entry)
        return profile

    def merge(self, other: "HandwritingProfile") -> None:
        """Append glyph variants from another extracted sheet into this profile."""
        for ch, variants in other.glyphs.items():
            for entry in variants:
                cloned = GlyphEntry(
                    char=ch,
                    variant=0,
                    image=entry.image.copy(),
                    baseline_offset=entry.baseline_offset,
                    ink_coverage=entry.ink_coverage,
                    cell_index=entry.cell_index,
                    warnings=list(entry.warnings),
                )
                self.add_glyph(cloned)
        if self.baseline_span_px <= 0 and other.baseline_span_px > 0:
            self.baseline_span_px = other.baseline_span_px

    def make_contact_sheet(self, cols: int = 10, cell_w: int = 110, cell_h: int = 130) -> Image.Image:
        """Render a visual audit sheet showing every extracted glyph & its baseline."""
        from PIL import ImageDraw

        items = [g for ch in sorted(self.glyphs.keys()) for g in self.glyphs[ch]]
        if not items:
            return Image.new("RGB", (400, 120), (255, 255, 255))

        rows = (len(items) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * cell_w + 20, rows * cell_h + 20), (255, 255, 255))
        draw = ImageDraw.Draw(sheet)

        for idx, g in enumerate(items):
            r, c = divmod(idx, cols)
            x0 = 10 + c * cell_w
            y0 = 10 + r * cell_h
            baseline_y = y0 + int(cell_h * 0.76)

            draw.rectangle([x0 + 2, y0 + 2, x0 + cell_w - 2, y0 + cell_h - 2], outline=(215, 215, 215), width=1)
            draw.line([(x0 + 6, baseline_y), (x0 + cell_w - 6, baseline_y)], fill=(235, 195, 195), width=1)
            lbl = g.char if g.variant == 0 else f"{g.char}#{g.variant + 1}"
            draw.text((x0 + 7, y0 + 5), lbl, fill=(90, 90, 100))

            # Fit glyph proportionally while preserving baseline alignment
            max_w = cell_w - 18
            max_h = cell_h - 32
            scale = min(0.5, max_w / max(g.width, 1), max_h / max(g.height, 1))
            nw = max(1, round(g.width * scale))
            nh = max(1, round(g.height * scale))
            resized = g.image.resize((nw, nh), Image.Resampling.LANCZOS)
            px = x0 + (cell_w - nw) // 2
            py = baseline_y - round(g.baseline_offset * scale)

            ink = Image.new("RGB", (nw, nh), (25, 45, 120))
            sheet.paste(ink, (px, py), resized)

        return sheet
