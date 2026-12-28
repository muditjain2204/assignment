"""Handwriting assignment engine (Phase 1: accurate template, extraction & rendering)."""

from .charset import (
    ALL_SLOTS,
    CELL_SPECS,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    TEMPLATE_V2_VERSION,
    TEMPLATE_VERSION,
    V2_PAGE1_SPECS,
    V2_PAGE2_SPECS,
)
from .extractor import (
    ExtractionReport,
    extract_profile_from_file,
    extract_profile_from_files,
    extract_profile_from_image,
)
from .profile import GlyphEntry, HandwritingProfile
from .renderer import PageLayoutMetrics, RenderOptions, RenderResult, render_text
from .sequence import (
    SEQUENCE_ROWS,
    SequenceExtractionReport,
    SequenceRowReport,
    extract_sequence_from_file,
    extract_sequence_from_image,
    format_sequence_guide,
)
from .template_gen import generate_template_image, generate_v2_template_pages, save_template, save_v2_template
from .text_loader import load_text_from_file

__all__ = [
    "ALL_SLOTS",
    "CELL_SPECS",
    "PAGE_HEIGHT",
    "PAGE_WIDTH",
    "SEQUENCE_ROWS",
    "TEMPLATE_V2_VERSION",
    "TEMPLATE_VERSION",
    "V2_PAGE1_SPECS",
    "V2_PAGE2_SPECS",
    "ExtractionReport",
    "GlyphEntry",
    "HandwritingProfile",
    "PageLayoutMetrics",
    "RenderOptions",
    "RenderResult",
    "SequenceExtractionReport",
    "SequenceRowReport",
    "extract_profile_from_file",
    "extract_profile_from_files",
    "extract_profile_from_image",
    "extract_sequence_from_file",
    "extract_sequence_from_image",
    "format_sequence_guide",
    "generate_template_image",
    "generate_v2_template_pages",
    "load_text_from_file",
    "render_text",
    "save_template",
    "save_v2_template",
]
