"""FastAPI backend for the Handwriting Assignment Studio (API + static Web UI)."""

from __future__ import annotations

import io
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Dict, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .extractor import extract_profile_from_file, extract_profile_from_files
from .profile import HandwritingProfile
from .renderer import RenderOptions, RenderResult, render_text
from .sequence import SEQUENCE_ROWS, extract_sequence_from_file, format_sequence_guide
from .template_gen import save_template, save_v2_template
from .text_loader import load_text_from_file

app = FastAPI(title="Handwriting Assignment Studio", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

PROFILES_ROOT = Path("data/profiles")
STATIC_DIR = Path(__file__).resolve().parent / "static"

_BUILTIN_PROFILE_DIRS: Dict[str, Path] = {
    "mudit_cursive": Path("output/mudit_cursive/profile"),
    "mudit_sheet2": Path("output/mudit_sheet2/profile_spotless"),
    "mudit_sheet1": Path("output/mudit_real/profile_final"),
}

_RENDER_CACHE: Dict[str, dict] = {}
_MAX_CACHED_RENDERS = 24

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _resolve_profile_dir(profile_id: str) -> Optional[Path]:
    candidate = PROFILES_ROOT / profile_id
    if (candidate / "profile.json").exists():
        return candidate
    if PROFILES_ROOT == Path("data/profiles") and profile_id in _BUILTIN_PROFILE_DIRS:
        bdir = _BUILTIN_PROFILE_DIRS[profile_id]
        if (bdir / "profile.json").exists():
            return bdir
    return None


def _parse_color_value(value: str, field_name: str = "color") -> tuple[int, int, int]:
    presets = {
        "blue": (22, 46, 132),
        "gel-blue": (16, 62, 168),
        "charcoal": (92, 86, 82),
        "black": (24, 24, 28),
        "dark-gray": (62, 62, 66),
        "white": (255, 255, 255),
        "cream": (240, 236, 228),
        "warm": (238, 235, 228),
    }
    key = value.strip().lower()
    if key in presets:
        return presets[key]
    if key.startswith("#") and len(key) == 7:
        try:
            return (int(key[1:3], 16), int(key[3:5], 16), int(key[5:7], 16))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid hex {field_name}: {value!r}") from exc
    parts = key.split(",")
    if len(parts) == 3:
        try:
            return (int(parts[0]), int(parts[1]), int(parts[2]))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid RGB {field_name}: {value!r}") from exc
    raise HTTPException(status_code=400, detail=f"Invalid {field_name}: {value!r}")


def _cache_render(render_id: str, result: RenderResult, dpi: int) -> None:
    if len(_RENDER_CACHE) >= _MAX_CACHED_RENDERS:
        oldest_key = next(iter(_RENDER_CACHE))
        del _RENDER_CACHE[oldest_key]

    pdf_buf = io.BytesIO()
    first, rest = result.pages[0], result.pages[1:]
    first.save(pdf_buf, format="PDF", resolution=float(dpi), save_all=True, append_images=rest)

    page_pngs: list[bytes] = []
    for p in result.pages:
        preview = p.resize((1240, 1754)) if p.width > 1240 else p
        b = io.BytesIO()
        preview.save(b, format="PNG", optimize=True)
        page_pngs.append(b.getvalue())

    _RENDER_CACHE[render_id] = {
        "pdf": pdf_buf.getvalue(),
        "pages": page_pngs,
    }


def _profile_summary(profile_id: str, profile_dir: Path, is_builtin: bool = False) -> dict:
    profile = HandwritingProfile.load(profile_dir)
    return {
        "profile_id": profile_id,
        "name": profile.name,
        "mode": profile.metadata.get("mode", profile.template_version),
        "total_glyphs": profile.total_glyphs(),
        "unique_chars": len(profile.available_chars()),
        "available_chars": profile.available_chars(),
        "variant_counts": {ch: len(vs) for ch, vs in sorted(profile.glyphs.items())},
        "has_contact_sheet": (profile_dir / "contact_sheet.png").exists(),
        "has_debug_overlay": (profile_dir / "debug_overlay.png").exists(),
        "is_builtin": is_builtin,
        "metrics": profile.compute_metrics(),
    }


@app.get("/")
def index() -> Response:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return Response(content="Frontend static files not found.", media_type="text/plain", status_code=404)
    return FileResponse(index_file, media_type="text/html")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": "0.2.0"}


@app.get("/template")
def download_template(fmt: str = "pdf", version: str = "v2", page: int = 1) -> Response:
    fmt = fmt.lower()
    version = version.lower()
    if fmt not in {"pdf", "png"}:
        raise HTTPException(status_code=400, detail="fmt must be 'pdf' or 'png'")
    if version not in {"v1", "v2"}:
        raise HTTPException(status_code=400, detail="version must be 'v1' or 'v2'")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        if version == "v1":
            target = tmp_dir / f"handwriting_template_v1.{fmt}"
            if fmt == "pdf":
                save_template(pdf_path=target)
                media = "application/pdf"
            else:
                save_template(png_path=target)
                media = "image/png"
            filename = target.name
            data = target.read_bytes()
        else:
            if fmt == "pdf":
                target = tmp_dir / "handwriting_template_v2.pdf"
                save_v2_template(pdf_path=target)
                media = "application/pdf"
                filename = target.name
                data = target.read_bytes()
            else:
                if page not in (1, 2):
                    raise HTTPException(status_code=400, detail="page must be 1 or 2 for v2 PNG")
                save_v2_template(png_dir=tmp_dir)
                target = tmp_dir / f"handwriting_template_v2_page{page}.png"
                media = "image/png"
                filename = target.name
                data = target.read_bytes()

    return Response(
        content=data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/sequence/guide")
def get_sequence_guide() -> dict:
    return {
        "rows": SEQUENCE_ROWS,
        "total_chars": sum(len(r) for r in SEQUENCE_ROWS),
        "instructions": format_sequence_guide(SEQUENCE_ROWS),
    }


@app.get("/profiles")
def list_profiles() -> dict:
    items = []
    seen = set()

    if PROFILES_ROOT.exists():
        for pdir in sorted(PROFILES_ROOT.iterdir()):
            if pdir.is_dir() and (pdir / "profile.json").exists():
                try:
                    items.append(_profile_summary(pdir.name, pdir, is_builtin=False))
                    seen.add(pdir.name)
                except Exception:
                    continue

    if PROFILES_ROOT == Path("data/profiles"):
        for pid, pdir in _BUILTIN_PROFILE_DIRS.items():
            if pid not in seen and (pdir / "profile.json").exists():
                try:
                    items.append(_profile_summary(pid, pdir, is_builtin=True))
                except Exception:
                    continue

    return {"profiles": items}


@app.post("/profiles/extract")
async def extract_profile(
    file: Optional[UploadFile] = File(None),
    files: Optional[list[UploadFile]] = File(None),
    name: str = Form("user"),
) -> dict:
    uploads: list[UploadFile] = []
    if files:
        uploads.extend(files)
    if file is not None:
        uploads.append(file)
    if not uploads:
        raise HTTPException(status_code=400, detail="Upload at least one template file (image, PDF, or DOCX)")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_paths: list[Path] = []
        for idx, up in enumerate(uploads):
            suffix = Path(up.filename or "upload.png").suffix.lower() or ".png"
            tmp_path = Path(tmp) / f"template_{idx}{suffix}"
            tmp_path.write_bytes(await up.read())
            tmp_paths.append(tmp_path)
        try:
            report = extract_profile_from_files(tmp_paths, profile_name=name)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    profile_id = uuid.uuid4().hex[:12]
    profile_dir = PROFILES_ROOT / profile_id
    report.profile.save(profile_dir)
    report.profile.make_contact_sheet().save(profile_dir / "contact_sheet.png")

    return {
        "profile_id": profile_id,
        "name": name,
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
        "has_contact_sheet": True,
        "has_debug_overlay": False,
        "metrics": report.profile.compute_metrics(),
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
        "has_contact_sheet": True,
        "has_debug_overlay": report.debug_overlay is not None,
        "metrics": report.profile.compute_metrics(),
    }


@app.get("/profiles/{profile_id}")
def get_profile(profile_id: str) -> dict:
    profile_dir = _resolve_profile_dir(profile_id)
    if profile_dir is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    is_builtin = (PROFILES_ROOT == Path("data/profiles") and profile_id in _BUILTIN_PROFILE_DIRS and not (PROFILES_ROOT / profile_id).exists())
    return _profile_summary(profile_id, profile_dir, is_builtin=is_builtin)


@app.get("/profiles/{profile_id}/contact-sheet")
def get_profile_contact_sheet(profile_id: str) -> Response:
    profile_dir = _resolve_profile_dir(profile_id)
    if profile_dir is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    sheet = profile_dir / "contact_sheet.png"
    if not sheet.exists():
        profile = HandwritingProfile.load(profile_dir)
        profile.make_contact_sheet().save(sheet)
    return FileResponse(sheet, media_type="image/png")


@app.get("/profiles/{profile_id}/debug-overlay")
def get_profile_debug_overlay(profile_id: str) -> Response:
    profile_dir = _resolve_profile_dir(profile_id)
    if profile_dir is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    dbg = profile_dir / "debug_overlay.png"
    if not dbg.exists():
        raise HTTPException(status_code=404, detail="No debug overlay available for this profile")
    return FileResponse(dbg, media_type="image/png")


@app.delete("/profiles/{profile_id}")
def delete_profile(profile_id: str) -> dict:
    target = PROFILES_ROOT / profile_id
    if not target.exists():
        raise HTTPException(status_code=404, detail="Profile not found (built-in demo profiles cannot be deleted)")
    shutil.rmtree(target)
    return {"deleted": True, "profile_id": profile_id}


async def _prepare_render(
    profile_id: str,
    text: Optional[str],
    file: Optional[UploadFile],
    paper: str,
    paper_color: str,
    paper_grain: bool,
    ink: str,
    jitter: float,
    char_gap: float,
    word_space: float,
    cursive_connect: bool,
    overlap: float,
    text_size: float,
    line_spacing: int,
    draw_missing_placeholder: bool,
    seed: int,
) -> tuple[RenderResult, RenderOptions]:
    profile_dir = _resolve_profile_dir(profile_id)
    if profile_dir is None:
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

    paper_style = "plain" if paper in {"plain", "cream", "warm"} else "lined"
    resolved_paper_color = (
        (238, 235, 228) if paper in {"cream", "warm"} and paper_color == "white" else _parse_color_value(paper_color, "paper_color")
    )

    profile = HandwritingProfile.load(profile_dir)
    opts = RenderOptions(
        paper_style=paper_style,
        paper_color=resolved_paper_color,
        paper_grain=paper_grain,
        ink_color=_parse_color_value(ink, "ink"),
        jitter_amount=jitter,
        char_gap_factor=char_gap,
        word_space_factor=word_space,
        cursive_connect=cursive_connect,
        connection_overlap_px=overlap,
        target_x_height_px=max(18.0, min(72.0, text_size)),
        line_spacing_px=max(64, min(180, line_spacing)),
        draw_missing_placeholder=draw_missing_placeholder,
        seed=seed,
    )
    result = render_text(content, profile, opts)
    return result, opts


@app.post("/render")
async def render_assignment(
    profile_id: str = Form(...),
    text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    paper: str = Form("lined"),
    paper_color: str = Form("white"),
    paper_grain: bool = Form(False),
    ink: str = Form("blue"),
    jitter: float = Form(0.0),
    char_gap: float = Form(1.0),
    word_space: float = Form(1.0),
    cursive_connect: bool = Form(False),
    overlap: float = Form(2.0),
    text_size: float = Form(34.0),
    line_spacing: int = Form(108),
    draw_missing_placeholder: bool = Form(True),
    seed: int = Form(42),
) -> StreamingResponse:
    result, opts = await _prepare_render(
        profile_id=profile_id,
        text=text,
        file=file,
        paper=paper,
        paper_color=paper_color,
        paper_grain=paper_grain,
        ink=ink,
        jitter=jitter,
        char_gap=char_gap,
        word_space=word_space,
        cursive_connect=cursive_connect,
        overlap=overlap,
        text_size=text_size,
        line_spacing=line_spacing,
        draw_missing_placeholder=draw_missing_placeholder,
        seed=seed,
    )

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


@app.post("/render/preview")
async def render_assignment_preview(
    profile_id: str = Form(...),
    text: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    paper: str = Form("lined"),
    paper_color: str = Form("white"),
    paper_grain: bool = Form(False),
    ink: str = Form("blue"),
    jitter: float = Form(0.18),
    char_gap: float = Form(0.35),
    word_space: float = Form(2.1),
    cursive_connect: bool = Form(True),
    overlap: float = Form(0.0),
    text_size: float = Form(36.0),
    line_spacing: int = Form(108),
    draw_missing_placeholder: bool = Form(False),
    seed: int = Form(15),
) -> dict:
    result, opts = await _prepare_render(
        profile_id=profile_id,
        text=text,
        file=file,
        paper=paper,
        paper_color=paper_color,
        paper_grain=paper_grain,
        ink=ink,
        jitter=jitter,
        char_gap=char_gap,
        word_space=word_space,
        cursive_connect=cursive_connect,
        overlap=overlap,
        text_size=text_size,
        line_spacing=line_spacing,
        draw_missing_placeholder=draw_missing_placeholder,
        seed=seed,
    )

    render_id = uuid.uuid4().hex[:12]
    _cache_render(render_id, result, opts.dpi)

    return {
        "render_id": render_id,
        "total_pages": result.total_pages,
        "total_words_rendered": result.total_words_rendered,
        "total_chars_rendered": result.total_chars_rendered,
        "missing_chars": result.missing_chars,
        "normalized_chars": result.normalized_chars,
        "page_urls": [f"/renders/{render_id}/page/{i}" for i in range(1, result.total_pages + 1)],
        "pdf_url": f"/renders/{render_id}/pdf",
    }


@app.get("/renders/{render_id}/page/{page_num}")
def get_rendered_page(render_id: str, page_num: int) -> Response:
    item = _RENDER_CACHE.get(render_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Render expired or not found")
    if page_num < 1 or page_num > len(item["pages"]):
        raise HTTPException(status_code=404, detail="Page not found")
    return Response(content=item["pages"][page_num - 1], media_type="image/png")


@app.get("/renders/{render_id}/pdf")
def get_rendered_pdf(render_id: str) -> Response:
    item = _RENDER_CACHE.get(render_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Render expired or not found")
    return Response(
        content=item["pdf"],
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="handwriting_assignment.pdf"'},
    )
