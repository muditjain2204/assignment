"""Minimal FastAPI backend for testing Phase 1 template, extraction, and rendering."""

from __future__ import annotations

import io
import tempfile
import uuid
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse

from .extractor import extract_profile_from_file
from .profile import HandwritingProfile
from .renderer import RenderOptions, render_text
from .sequence import SEQUENCE_ROWS, extract_sequence_from_file, format_sequence_guide
from .template_gen import save_template
from .text_loader import load_text_from_file

app = FastAPI(title="Handwriting Assignment Engine (Phase 1)", version="0.1.0")

# Local profile store (can be swapped for DB/object storage later)
PROFILES_ROOT = Path("data/profiles")


def _parse_ink(ink: str) -> tuple[int, int, int]:
    presets = {
        "blue": (22, 42, 118),
        "gel-blue": (16, 62, 168),
        "black": (24, 24, 28),
        "dark-gray": (55, 58, 65),
    }
    key = ink.strip().lower()
    if key in presets:
        return presets[key]
    parts = key.split(",")
    if len(parts) == 3:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    raise HTTPException(status_code=400, detail=f"Invalid ink color: {ink!r}")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": "0.1.0"}


@app.get("/template")
def download_template(fmt: str = "pdf") -> Response:
    fmt = fmt.lower()
    if fmt not in {"pdf", "png"}:
        raise HTTPException(status_code=400, detail="fmt must be 'pdf' or 'png'")

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / f"handwriting_template.{fmt}"
        if fmt == "pdf":
            save_template(pdf_path=target)
            media = "application/pdf"
        else:
            save_template(png_path=target)
            media = "image/png"
        data = target.read_bytes()

    return Response(
        content=data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="handwriting_template.{fmt}"'},
    )


@app.post("/profiles/extract")
async def extract_profile(
    file: UploadFile = File(...),
    name: str = Form("user"),
) -> dict:
    suffix = Path(file.filename or "upload.png").suffix.lower() or ".png"
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / f"template{suffix}"
        tmp_path.write_bytes(await file.read())
        try:
            report = extract_profile_from_file(tmp_path, profile_name=name)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    profile_id = uuid.uuid4().hex[:12]
    profile_dir = PROFILES_ROOT / profile_id
    report.profile.save(profile_dir)
    report.profile.make_contact_sheet().save(profile_dir / "contact_sheet.png")

    return {
        "profile_id": profile_id,
        "name": name,
        "extracted_count": report.extracted_count,
        "unique_chars": len(report.profile.available_chars()),
        "rotation_applied_deg": report.rotation_applied_deg,
        "empty_cells": report.empty_cells,
        "warning_count": len(report.warning_cells),
        "warnings": [
            {"cell_index": idx, "char": ch, "reasons": reasons}
            for idx, ch, reasons in report.warning_cells
        ],
        "metrics": report.profile.compute_metrics(),
    }


@app.get("/sequence/guide")
def get_sequence_guide() -> dict:
    return {
        "rows": SEQUENCE_ROWS,
        "total_chars": sum(len(r) for r in SEQUENCE_ROWS),
        "instructions": format_sequence_guide(SEQUENCE_ROWS),
    }


@app.post("/profiles/extract-sequence")
async def extract_sequence_profile(
    file: UploadFile = File(...),
    name: str = Form("user_sequence"),
    remove_ruled_lines: bool = Form(True),
) -> dict:
    suffix = Path(file.filename or "upload.png").suffix.lower() or ".png"
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / f"sequence{suffix}"
        tmp_path.write_bytes(await file.read())
        try:
            report = extract_sequence_from_file(
                tmp_path,
                rows=SEQUENCE_ROWS,
                profile_name=name,
                remove_ruled_lines=remove_ruled_lines,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    profile_id = uuid.uuid4().hex[:12]
    profile_dir = PROFILES_ROOT / profile_id
    report.profile.save(profile_dir)
    report.profile.make_contact_sheet().save(profile_dir / "contact_sheet.png")
    if report.debug_overlay is not None:
        report.debug_overlay.save(profile_dir / "debug_overlay.png")

    return {
        "profile_id": profile_id,
        "name": name,
        "mode": "blank_paper_sequence",
        "extracted_count": report.extracted_count,
        "expected_count": report.expected_count,
        "unique_chars": len(report.profile.available_chars()),
        "detected_rows": report.detected_row_count,
        "expected_rows": report.expected_row_count,
        "skew_angle_deg": round(report.skew_angle_deg, 2),
        "warnings": report.warnings,
        "metrics": report.profile.compute_metrics(),
    }


@app.get("/profiles/{profile_id}")
def get_profile(profile_id: str) -> dict:
    profile_dir = PROFILES_ROOT / profile_id
    if not (profile_dir / "profile.json").exists():
        raise HTTPException(status_code=404, detail="Profile not found")
    profile = HandwritingProfile.load(profile_dir)
    return {
        "profile_id": profile_id,
        "name": profile.name,
        "total_glyphs": profile.total_glyphs(),
        "unique_chars": len(profile.available_chars()),
        "available_chars": profile.available_chars(),
        "metrics": profile.compute_metrics(),
    }


@app.post("/render")
async def render_assignment(
    profile_id: str = Form(...),
    text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    paper: str = Form("lined"),
    ink: str = Form("blue"),
    jitter: float = Form(0.0),
    char_gap: float = Form(1.0),
    word_space: float = Form(1.0),
    cursive_connect: bool = Form(False),
    overlap: float = Form(2.0),
    seed: int = Form(42),
) -> StreamingResponse:
    profile_dir = PROFILES_ROOT / profile_id
    if not (profile_dir / "profile.json").exists():
        raise HTTPException(status_code=404, detail="Profile not found")

    if text is None and file is None:
        raise HTTPException(status_code=400, detail="Provide either 'text' or 'file'")

    if file is not None:
        suffix = Path(file.filename or "input.txt").suffix.lower() or ".txt"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp) / f"input{suffix}"
            tmp_path.write_bytes(await file.read())
            try:
                content = load_text_from_file(tmp_path)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        content = text or ""

    profile = HandwritingProfile.load(profile_dir)
    opts = RenderOptions(
        paper_style="plain" if paper == "plain" else "lined",
        ink_color=_parse_ink(ink),
        jitter_amount=jitter,
        char_gap_factor=char_gap,
        word_space_factor=word_space,
        cursive_connect=cursive_connect,
        connection_overlap_px=overlap,
        seed=seed,
    )
    result = render_text(content, profile, opts)

    buf = io.BytesIO()
    first, rest = result.pages[0], result.pages[1:]
    first.save(buf, format="PDF", resolution=float(opts.dpi), save_all=True, append_images=rest)
    buf.seek(0)

    headers = {
        "Content-Disposition": 'attachment; filename="assignment.pdf"',
        "X-Total-Pages": str(result.total_pages),
        "X-Total-Chars": str(result.total_chars_rendered),
        "X-Missing-Chars": str(len(result.missing_chars)),
    }
    return StreamingResponse(buf, media_type="application/pdf", headers=headers)
