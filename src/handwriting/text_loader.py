"""Load assignment text from plain text, PDF, or DOCX files."""

from __future__ import annotations

from pathlib import Path


def load_text_from_file(path: str | Path) -> str:
    """Read text content from a .txt, .md, .pdf, or .docx file."""
    file_path = Path(path)
    suffix = file_path.suffix.lower()

    if suffix in {".txt", ".md", ".csv"}:
        return file_path.read_text(encoding="utf-8-sig")

    if suffix == ".pdf":
        import fitz  # PyMuPDF

        doc = fitz.open(file_path)
        try:
            pages = [page.get_text("text") for page in doc]
        finally:
            doc.close()
        return "\n".join(pages).strip()

    if suffix == ".docx":
        from docx import Document

        doc = Document(file_path)
        blocks: list[str] = []
        for para in doc.paragraphs:
            blocks.append(para.text)
        # Preserve table rows as simple tab-separated lines if present
        for table in doc.tables:
            for row in table.rows:
                blocks.append("   ".join(cell.text.strip() for cell in row.cells))
        return "\n".join(blocks).strip()

    raise ValueError(f"Unsupported text input format: {suffix!r} (expected .txt, .md, .pdf, or .docx)")
