"""CLI for generating templates, extracting handwriting profiles, and rendering assignments."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .extractor import extract_profile_from_files
from .profile import HandwritingProfile
from .renderer import RenderOptions, render_text
from .sequence import SEQUENCE_ROWS, extract_sequence_from_file, format_sequence_guide
from .template_gen import save_template, save_v2_template
from .text_loader import load_text_from_file


def _parse_color(value: str) -> tuple[int, int, int]:
    presets = {
        "blue": (22, 42, 118),
        "gel-blue": (16, 62, 168),
        "black": (24, 24, 28),
        "dark-gray": (55, 58, 65),
    }
    key = value.strip().lower()
    if key in presets:
        return presets[key]
    parts = key.split(",")
    if len(parts) == 3:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    raise argparse.ArgumentTypeError(f"Invalid ink color {value!r}; use blue, gel-blue, black, or R,G,B")


def cmd_template(args: argparse.Namespace) -> None:
    out_dir = Path(args.out_dir)
    if args.version == "v1":
        png_path = out_dir / "handwriting_template.png"
        pdf_path = out_dir / "handwriting_template.pdf"
        save_template(png_path=png_path, pdf_path=pdf_path)
        print(f"Saved v1 template PNG: {png_path}")
        print(f"Saved v1 template PDF: {pdf_path}")
    else:
        pdf_path = out_dir / "handwriting_template_v2.pdf"
        save_v2_template(pdf_path=pdf_path, png_dir=out_dir)
        print(f"Saved v2 2-page template PDF: {pdf_path}")
        print(f"Saved v2 PNGs: {out_dir / 'handwriting_template_v2_page1.png'}, {out_dir / 'handwriting_template_v2_page2.png'}")


def cmd_extract(args: argparse.Namespace) -> None:
    report = extract_profile_from_files(args.inputs, profile_name=args.name)
    out_dir = Path(args.out_dir)
    report.profile.save(out_dir)

    sheet_path = out_dir / "contact_sheet.png"
    report.profile.make_contact_sheet().save(sheet_path)

    summary = {
        "profile_dir": str(out_dir),
        "contact_sheet": str(sheet_path),
        "template_version": report.profile.template_version,
        "pages_extracted": report.profile.metadata.get("pages_extracted", []),
        "extracted_count": report.extracted_count,
        "unique_chars": len(report.profile.available_chars()),
        "variant_counts": {ch: len(vs) for ch, vs in sorted(report.profile.glyphs.items())},
        "rotation_applied_deg": report.rotation_applied_deg,
        "empty_cells": report.empty_cells,
        "warning_count": len(report.warning_cells),
        "warnings": [
            {"cell_index": idx, "char": ch, "reasons": reasons}
            for idx, ch, reasons in report.warning_cells
        ],
        "metrics": report.profile.compute_metrics(),
    }
    print(json.dumps(summary, indent=2))


def cmd_sequence_guide(args: argparse.Namespace) -> None:
    print(format_sequence_guide(SEQUENCE_ROWS))


def cmd_extract_sequence(args: argparse.Namespace) -> None:
    rows = args.row if args.row else SEQUENCE_ROWS
    report = extract_sequence_from_file(
        args.input,
        rows=rows,
        profile_name=args.name,
        remove_ruled_lines=not args.keep_lines,
    )
    out_dir = Path(args.out_dir)
    report.profile.save(out_dir)

    sheet_path = out_dir / "contact_sheet.png"
    report.profile.make_contact_sheet().save(sheet_path)

    overlay_path = out_dir / "debug_overlay.png"
    if report.debug_overlay is not None:
        report.debug_overlay.save(overlay_path)

    summary = {
        "profile_dir": str(out_dir),
        "contact_sheet": str(sheet_path),
        "debug_overlay": str(overlay_path),
        "extracted_count": report.extracted_count,
        "expected_count": report.expected_count,
        "unique_chars": len(report.profile.available_chars()),
        "detected_rows": report.detected_row_count,
        "expected_rows": report.expected_row_count,
        "skew_angle_deg": round(report.skew_angle_deg, 2),
        "warnings": report.warnings,
        "rows": [
            {
                "row": rr.row_index + 1,
                "expected": rr.expected_text,
                "raw_boxes": rr.raw_box_count,
                "final_boxes": rr.final_box_count,
                "warnings": rr.warnings,
            }
            for rr in report.row_reports
        ],
        "metrics": report.profile.compute_metrics(),
    }
    print(json.dumps(summary, indent=2))


def cmd_render(args: argparse.Namespace) -> None:
    profile = HandwritingProfile.load(args.profile)
    text = args.text if args.text is not None else load_text_from_file(args.input)

    opts = RenderOptions(
        paper_style=args.paper,
        ink_color=args.ink,
        jitter_amount=args.jitter,
        seed=args.seed,
        char_gap_factor=args.char_gap,
        word_space_factor=args.word_space,
        cursive_connect=args.cursive_connect,
        connection_overlap_px=args.overlap,
        strict_missing_chars=args.strict,
    )
    result = render_text(text, profile, opts)
    out_pdf = result.save_pdf(args.out)

    if args.save_pngs:
        result.save_pngs(Path(args.out).with_suffix("") .as_posix() + "_pages")

    summary = {
        "output_pdf": str(out_pdf),
        "total_pages": result.total_pages,
        "total_words_rendered": result.total_words_rendered,
        "total_chars_rendered": result.total_chars_rendered,
        "missing_chars": result.missing_chars,
        "normalized_chars": result.normalized_chars,
    }
    print(json.dumps(summary, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="handwriting", description="Phase 1 Handwriting Assignment Engine")
    sub = parser.add_subparsers(dest="command", required=True)

    p_tpl = sub.add_parser("template", help="Generate printable A4 capture template (default v2: 2-page multi-variant)")
    p_tpl.add_argument("--out-dir", default="output/template", help="Output directory")
    p_tpl.add_argument("--version", choices=["v2", "v1"], default="v2", help="v2 = 4x lowercase & 2x uppercase (2 pages); v1 = single-page legacy")
    p_tpl.set_defaults(func=cmd_template)

    p_ext = sub.add_parser("extract", help="Extract handwriting profile from filled template(s) (image/PDF/DOCX)")
    p_ext.add_argument("inputs", nargs="+", help="Path(s) to filled template image(s), 2-page PDF, or DOCX")
    p_ext.add_argument("--out-dir", default="output/profile", help="Directory to save extracted profile")
    p_ext.add_argument("--name", default="user", help="Profile name")
    p_ext.set_defaults(func=cmd_extract)

    p_seq_g = sub.add_parser("sequence-guide", help="Show the 9-row blank-paper sequence guide (no printer needed)")
    p_seq_g.set_defaults(func=cmd_sequence_guide)

    p_seq = sub.add_parser("extract-sequence", help="Extract profile from a blank-paper sequence photo (no printer needed)")
    p_seq.add_argument("input", help="Path to blank-paper sequence photo, PDF, or DOCX")
    p_seq.add_argument("--out-dir", default="output/sequence_profile", help="Directory to save extracted profile")
    p_seq.add_argument("--name", default="user_sequence", help="Profile name")
    p_seq.add_argument("--row", action="append", help="Optional custom row string (repeat flag per row)")
    p_seq.add_argument("--keep-lines", action="store_true", help="Disable notebook ruled-line suppression")
    p_seq.set_defaults(func=cmd_extract_sequence)

    p_ren = sub.add_parser("render", help="Render assignment text into a multi-page PDF")
    p_ren.add_argument("--profile", required=True, help="Path to extracted profile directory")
    grp = p_ren.add_mutually_exclusive_group(required=True)
    grp.add_argument("--input", help="Path to input text file (.txt, .md, .pdf, .docx)")
    grp.add_argument("--text", help="Raw text string to render")
    p_ren.add_argument("--out", default="output/assignment.pdf", help="Output PDF path")
    p_ren.add_argument("--paper", choices=["lined", "plain"], default="lined")
    p_ren.add_argument("--ink", type=_parse_color, default=(22, 42, 118))
    p_ren.add_argument("--jitter", type=float, default=0.0, help="0.0 = exact deterministic mode; 0.5-1.0 = subtle variation")
    p_ren.add_argument("--char-gap", type=float, default=1.0, help="Multiplier for spacing between letters inside a word")
    p_ren.add_argument("--word-space", type=float, default=1.0, help="Multiplier for spacing between words")
    p_ren.add_argument("--cursive-connect", action="store_true", help="Connect tail of each letter to head of next letter inside words")
    p_ren.add_argument("--overlap", type=float, default=2.0, help="Pixel overlap/kiss between connected glyphs in cursive mode")
    p_ren.add_argument("--seed", type=int, default=42)
    p_ren.add_argument("--strict", action="store_true", help="Fail if any character is missing from the profile")
    p_ren.add_argument("--save-pngs", action="store_true", help="Also save individual page PNGs")
    p_ren.set_defaults(func=cmd_render)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
