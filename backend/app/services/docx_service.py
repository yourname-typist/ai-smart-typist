"""
DOCX generation service — Mode 2 (Professional A4).

Uses python-docx to build clean, professional A4 documents from OCR structured blocks.
"""
from io import BytesIO
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn


ALIGN_MAP = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}


def _detect_language_from_text(text: str) -> str:
    """Simple Hindi/Devanagari detector."""
    if not text:
        return "en"
    # Devanagari Unicode range
    devanagari = sum(1 for c in text if '\u0900' <= c <= '\u097F')
    return "hi" if devanagari > len(text) * 0.1 else "en"


def _set_font_safe(run, font_name: str, size_pt: float):
    """Set font for both ASCII and complex scripts (Hindi support)."""
    run.font.name = font_name
    run.font.size = Pt(size_pt)
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn('w:rFonts'))
    if rFonts is None:
        rFonts = rPr.makeelement(qn('w:rFonts'), {})
        rPr.append(rFonts)
    rFonts.set(qn('w:ascii'), font_name)
    rFonts.set(qn('w:hAnsi'), font_name)
    rFonts.set(qn('w:cs'), font_name)
    rFonts.set(qn('w:eastAsia'), font_name)


def build_docx_a4(pages: list, title: str = "AI Smart Typist Document") -> bytes:
    """
    Build a Professional A4 DOCX from OCR structured pages.

    pages: list of dicts each with:
      {
        "page_number": int,
        "blocks": [ { type, level, alignment, list_style, runs, items, rows }, ... ]
      }

    Returns: DOCX bytes (BytesIO.getvalue())
    """
    doc = Document()

    # ===== Page setup: A4 + margins =====
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.5)
    section.bottom_margin = Cm(2.5)
    section.left_margin = Cm(2.5)
    section.right_margin = Cm(2.5)

    # ===== Determine default font from language =====
    all_text = " ".join((p.get("plain_text") or "") for p in pages)
    lang = _detect_language_from_text(all_text)
    default_font = "Nirmala UI" if lang == "hi" else "Calibri"

    # Set Normal style
    style = doc.styles['Normal']
    style.font.name = default_font
    style.font.size = Pt(11)
    try:
        rPr = style.element.get_or_add_rPr()
        rFonts = rPr.find(qn('w:rFonts'))
        if rFonts is None:
            rFonts = rPr.makeelement(qn('w:rFonts'), {})
            rPr.append(rFonts)
        rFonts.set(qn('w:ascii'), default_font)
        rFonts.set(qn('w:hAnsi'), default_font)
        rFonts.set(qn('w:cs'), default_font)
        rFonts.set(qn('w:eastAsia'), default_font)
    except Exception:
        pass

    # ===== Helper to add a run with formatting =====
    def add_runs(paragraph, runs):
        for r in (runs or []):
            text = r.get("text", "")
            if not text:
                continue
            run = paragraph.add_run(text)
            if r.get("bold"):
                run.bold = True
            if r.get("italic"):
                run.italic = True
            if r.get("underline"):
                run.underline = True
            _set_font_safe(run, default_font, 11)

    # ===== Loop pages =====
    for p_idx, page in enumerate(pages):
        blocks = page.get("blocks") or []

        for b_idx, block in enumerate(blocks):
            btype = block.get("type", "paragraph")
            align = ALIGN_MAP.get(block.get("alignment", "left"), WD_ALIGN_PARAGRAPH.LEFT)

            if btype == "heading":
                level = block.get("level") or 2
                size = 18 if level == 1 else (14 if level == 2 else 12)
                p = doc.add_paragraph()
                p.alignment = align
                p.paragraph_format.space_after = Pt(6)
                p.paragraph_format.space_before = Pt(6 if level > 1 else 12)
                for r in (block.get("runs") or []):
                    text = r.get("text", "")
                    if not text:
                        continue
                    run = p.add_run(text)
                    run.bold = True  # headings always bold
                    if r.get("italic"):
                        run.italic = True
                    if r.get("underline"):
                        run.underline = True
                    _set_font_safe(run, default_font, size)

            elif btype in ("list", "list_item"):
                items = block.get("items") or []
                style_name = block.get("list_style") or "unordered"
                # Map to Word built-in list styles
                word_list_style = "List Number" if style_name == "ordered" else "List Bullet"
                for item in items:
                    p = doc.add_paragraph(style=word_list_style)
                    p.alignment = align
                    p.paragraph_format.space_after = Pt(3)
                    run = p.add_run(item)
                    _set_font_safe(run, default_font, 11)

            elif btype == "table":
                rows = block.get("rows") or []
                if not rows:
                    continue
                n_cols = max(len(r) for r in rows)
                if n_cols == 0:
                    continue
                table = doc.add_table(rows=len(rows), cols=n_cols)
                table.style = "Light Grid Accent 1"
                for r_idx, row in enumerate(rows):
                    for c_idx in range(n_cols):
                        cell = table.cell(r_idx, c_idx)
                        cell.text = ""
                        para = cell.paragraphs[0]
                        value = row[c_idx] if c_idx < len(row) else ""
                        run = para.add_run(value)
                        _set_font_safe(run, default_font, 10)

            else:
                # paragraph
                p = doc.add_paragraph()
                p.alignment = align
                p.paragraph_format.space_after = Pt(6)
                p.paragraph_format.line_spacing = 1.5
                add_runs(p, block.get("runs") or [])

        # Page break between pages (not after last)
        if p_idx < len(pages) - 1:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # ===== Save to BytesIO =====
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
