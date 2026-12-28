# Handwriting Assignment Engine (Phase 1)

Accuracy-first Phase 1 engine for capturing a user's handwriting via a guided A4 template, extracting clean glyph masks with exact baseline metadata, and rendering multi-page assignments to PDF.

## Quick Start

```bash
uv sync --extra dev
uv run pytest -v
```

## CLI Usage

### Option 1: Printable Grid Template (Highest Precision)
1. **Generate printable template (PNG + PDF):**
   ```bash
   uv run handwriting template --out-dir output/template
   ```
2. **Extract handwriting profile from filled template (PNG / JPG / PDF / DOCX):**
   ```bash
   uv run handwriting extract path/to/filled_template.jpg --out-dir output/profile --name my_style
   ```
   This writes `output/profile/contact_sheet.png` so you can visually audit every extracted character and its baseline alignment.

### Option 2: Blank-Paper Sequence Mode (No Printer Needed)
1. **Show the 9-row guide to copy onto any plain or lightly ruled sheet:**
   ```bash
   uv run handwriting sequence-guide
   ```
2. **Extract profile from your photo (saves `contact_sheet.png` and `debug_overlay.png`):**
   ```bash
   uv run handwriting extract-sequence path/to/blank_page.jpg --out-dir output/seq_profile --name my_style
   ```

### Render Assignment (Works with Either Profile)
```bash
uv run handwriting render --profile output/profile --input notes.docx --out output/assignment.pdf --paper lined --ink blue --jitter 0.0 --save-pngs
```

## FastAPI Server (Optional)

```bash
uv run uvicorn handwriting.api:app --reload
```

Endpoints:
- `GET /health`
- `GET /template?fmt=pdf|png`
- `GET /sequence/guide`
- `POST /profiles/extract` (multipart: `file`, `name`)
- `POST /profiles/extract-sequence` (multipart: `file`, `name`, `remove_ruled_lines`)
- `GET /profiles/{profile_id}`
- `POST /render` (multipart: `profile_id`, `text` or `file`, `paper`, `ink`, `jitter`, `seed`)
