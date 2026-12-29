# Handwriting Assignment Engine (Phase 1)

Accuracy-first Phase 1 engine for capturing a user's handwriting via a guided A4 template, extracting clean glyph masks with exact baseline metadata, and rendering multi-page assignments to PDF.

## Quick Start

```bash
uv sync --extra dev
uv run pytest -v
```

## CLI Usage

### Option 1: Printable Grid Template — 2-Page Multi-Variant (Most Realistic)
1. **Generate the 2-page printable template (`a–z` × 4 variants on Page 1, `A–Z` × 2 variants + digits & punctuation on Page 2):**
   ```bash
   uv run handwriting template --out-dir output/template_v2 --version v2
   ```
   *(Variants loop strictly sequentially `1 → 2 → 3 → 4 → 1` across every paragraph so repeated letters never look identical. Legacy single-page template is still available with `--version v1`.)*
2. **Extract handwriting profile from your 2-page PDF or two separate photos (in any order):**
   ```bash
   uv run handwriting extract page1.jpg page2.jpg --out-dir output/profile --name my_style
   ```
   This writes `output/profile/contact_sheet.png` so you can visually audit every extracted character variant and its baseline alignment.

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

## Web App (Frontend + Backend)

Start the full Handwriting Studio web app with one command:

```bash
uv run uvicorn handwriting.api:app --reload
```

Then open **http://localhost:8000** in your browser.
- **Create Assignment:** Pick a handwriting profile (your real `mudit_cursive` profile is pre-loaded!), paste text or upload `.txt`/`.md`/`.pdf`/`.docx`, adjust ink color, paper style (Ruled / Plain / Warm Cream + grain), head-to-tail cursive connection, letter spacing, word spacing, jitter, preview multi-page output live, and download the 300-DPI PDF.
- **Add Handwriting:** Upload either a **blank-paper sequence photo** (9-row guide shown on screen — no printer needed) or a **printable 10×10 template scan**.
- **Inspect Profile:** View exact character coverage (`a–z`, `A–Z`, `0–9`, punctuation), contact sheets, and detection overlays.

API Endpoints:
- `GET /` (Web UI)
- `GET /health`
- `GET /template?fmt=pdf|png`
- `GET /sequence/guide`
- `GET /profiles`
- `POST /profiles/extract` (multipart: `file`, `name`)
- `POST /profiles/extract-sequence` (multipart: `file`, `name`, `remove_ruled_lines`)
- `GET /profiles/{profile_id}`
- `GET /profiles/{profile_id}/contact-sheet`
- `GET /profiles/{profile_id}/debug-overlay`
- `DELETE /profiles/{profile_id}`
- `POST /render` (returns downloadable PDF directly)
- `POST /render/preview` (returns preview page URLs + PDF URL + missing-char report)
- `GET /billing/plans` (plans, payment mode `sandbox`/`razorpay`, active AI provider)
- `POST /billing/demo-user`, `GET /billing/wallet`, `POST /billing/create-order`, `POST /billing/verify-payment`
- `POST /billing/webhook/razorpay` (verified `X-Razorpay-Signature` HMAC-SHA256, idempotent)
- `POST /render/ai-pro` (credit-gated `402` paywall, atomic debit, automatic refund on error)

## Zero-Cost Sandbox Billing & Going Live Later

By default everything runs for **₹0.00** using local SQLite (`data/billing.db`) in Sandbox mode with no API keys or external database needed. When you are ready to go live, set:

```bash
RAZORPAY_KEY_ID=rzp_test_...        # or rzp_live_...
RAZORPAY_KEY_SECRET=...
RAZORPAY_WEBHOOK_SECRET=...
AI_PROVIDER=sandbox                 # later: local_gpu | remote_gpu | gemini_image
```
