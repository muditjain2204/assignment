"""Tests for text loading from .txt, .md, .pdf, and .docx."""

from __future__ import annotations

import fitz
from docx import Document

from handwriting.text_loader import load_text_from_file


def test_load_txt_and_md(tmp_path) -> None:
    p = tmp_path / "notes.txt"
    p.write_text("Hello World!\nLine 2.", encoding="utf-8")
    assert load_text_from_file(p) == "Hello World!\nLine 2."


def test_load_pdf_text(tmp_path) -> None:
    pdf_path = tmp_path / "assignment.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Question 1: Explain photosynthesis.")
    doc.save(pdf_path)
    doc.close()

    extracted = load_text_from_file(pdf_path)
    assert "Question 1: Explain photosynthesis." in extracted


def test_load_docx_text(tmp_path) -> None:
    docx_path = tmp_path / "assignment.docx"
    doc = Document()
    doc.add_paragraph("Assignment Title")
    doc.add_paragraph("Paragraph two with numbers 123.")
    doc.save(docx_path)

    extracted = load_text_from_file(docx_path)
    assert "Assignment Title" in extracted
    assert "Paragraph two with numbers 123." in extracted
