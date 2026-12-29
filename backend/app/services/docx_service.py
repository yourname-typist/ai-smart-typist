"""
DOCX generation service — HTML → DOCX (Phase 14).

Converts Gemini's HTML output (which preserves tables, headings,
alignment, etc.) into a proper Microsoft Word .docx file.

Uses:
- BeautifulSoup for HTML parsing
- python-docx for Word document generation
"""
from io import BytesIO
import re

from bs4 import BeautifulSoup, NavigableString, Tag
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml.ns import qn


ALIGN_MAP = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}


def _detect_language_from_text(text: str) -> str:
    if not text:
        return "en"
    devanagari = sum(1 for c in text if '\u0900' <= c <= '\u097F')
    return "hi" if devanagari > len(text) * 0.1 else "en"


def _set_font_safe(run, font_name: str, size_pt: float):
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


def _parse_alignment(el) -> WD_ALIGN_PARAGRAPH:
    """Extract text-align from style attribute (if present)."""
    try:
        style = el.get("style", "") or ""
        m = re.search(r"text-align\s*:\s*(\w+)", style, re.IGNORECASE)
        if m:
            key = m.group(1).lower()
            return ALIGN_MAP.get(key, WD_ALIGN_PARAGRAPH.LEFT)
        # Also check align attribute (legacy HTML)
        attr_align = (el.get("align") or "").lower()
        if attr_align in ALIGN_MAP:
            return ALIGN_MAP[attr_align]
    except Exception:
        pass
    return WD_ALIGN_PARAGRAPH.LEFT


def _add_inline_runs(paragraph, element, default_font: str, base_size: float = 11):
    """
    Recursively walk an HTML element's children and add runs to the paragraph.
    Preserves bold/italic/underline, handles <br>, and nested tags.
    """
    for child in element.children:
        if isinstance(child, NavigableString):
            text = str(child)
            # Skip pure whitespace-only if paragraph has no content yet
            if text:
                run = paragraph.add_run(text)
                _set_font_safe(run, default_font, base_size)
        elif isinstance(child, Tag):
            name = child.name.lower()

            if name == "br":
                paragraph.add_run().add_break()
                continue

            # Get text content preserving nested formatting
            # For strong/b/i/em/u/span/a etc., recurse but track formatting
            bold = name in ("b", "strong")
            italic = name in ("i", "em")
            underline = name in ("u", "ins")
            # Combine with inherited run-level formatting for this tag
            _add_inline_runs_recursive(
                paragraph, child, default_font, base_size,
                bold=bold, italic=italic, underline=underline
            )


def _add_inline_runs_recursive(paragraph, element, default_font, base_size,
                                bold=False, italic=False, underline=False):
    """Like _add_inline_runs but with inherited formatting."""
    for child in element.children:
        if isinstance(child, NavigableString):
            text = str(child)
            if text:
                run = paragraph.add_run(text)
                if bold:
                    run.bold = True
                if italic:
                    run.italic = True
                if underline:
                    run.underline = True
                _set_font_safe(run, default_font, base_size)
        elif isinstance(child, Tag):
            name = child.name.lower()

            if name == "br":
                paragraph.add_run().add_break()
                continue

            new_bold = bold or (name in ("b", "strong"))
            new_italic = italic or (name in ("i", "em"))
            new_underline = underline or (name in ("u", "ins"))

            _add_inline_runs_recursive(
                paragraph, child, default_font, base_size,
                bold=new_bold, italic=new_italic, underline=new_underline
            )


def _add_table(doc: Document, table_el, default_font: str, base_size: float = 10):
    """Convert an HTML <table> element to a Word table."""
    # Collect all <tr>
    tr_elements = table_el.find_all("tr", recursive=True)
    if not tr_elements:
        return

    # Determine number of columns (max cells across rows)
    max_cols = 0
    for tr in tr_elements:
        cells = tr.find_all(["td", "th"], recursive=False)
        if not cells:
            # Some tables have cells inside <thead>/<tbody>
            cells = tr.find_all(["td", "th"], recursive=True)
        if len(cells) > max_cols:
            max_cols = len(cells)

    if max_cols == 0:
        return

    word_table = doc.add_table(rows=len(tr_elements), cols=max_cols)
    word_table.style = "Table Grid"
    try:
        word_table.autofit = True
    except Exception:
        pass

    for r_idx, tr in enumerate(tr_elements):
        cells = tr.find_all(["td", "th"], recursive=False)
        if not cells:
            cells = tr.find_all(["td", "th"], recursive=True)

        for c_idx in range(max_cols):
            cell = word_table.cell(r_idx, c_idx)
            cell.text = ""
            para = cell.paragraphs[0]
            para.paragraph_format.line_spacing = 1.0
            para.paragraph_format.space_after = Pt(0)

            if c_idx < len(cells):
                td = cells[c_idx]
                _add_inline_runs_recursive(
                    para, td, default_font, base_size,
                    bold=(td.name.lower() == "th"),
                )


def build_docx_from_html(pages: list, mode: str = "a4") -> bytes:
    """
    Build DOCX from pages containing HTML content.

    pages: list of dicts each with:
      {
        "page_number": int,
        "html": str,
        "plain_text": str (optional, for language detection)
      }

    mode: "a4" or "replica"
      - a4: 2.5cm margins, Calibri/Nirmala UI 11pt, 1.5 line spacing
      - replica: 2.0cm margins, Times New Roman/Nirmala UI 11pt, 1.15 spacing (denser)
    """
    doc = Document()

    # ===== Page setup: A4 =====
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)

    if mode == "replica":
        section.top_margin = Cm(2.0)
        section.bottom_margin = Cm(2.0)
        section.left_margin = Cm(2.0)
        section.right_margin = Cm(2.0)
    else:
        section.top_margin = Cm(2.5)
        section.bottom_margin = Cm(2.5)
        section.left_margin = Cm(2.5)
        section.right_margin = Cm(2.5)

    # ===== Detect language (Hindi or English) =====
    all_text = " ".join((p.get("plain_text") or "") for p in pages)
    lang = _detect_language_from_text(all_text)

    if mode == "replica":
        default_font = "Nirmala UI" if lang == "hi" else "Times New Roman"
    else:
        default_font = "Nirmala UI" if lang == "hi" else "Calibri"

    body_size = 11
    line_spacing = 1.15 if mode == "replica" else 1.5

    # Set Normal style
    style = doc.styles['Normal']
    style.font.name = default_font
    style.font.size = Pt(body_size)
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

    # ===== Loop pages =====
    for p_idx, page in enumerate(pages):
        html_content = page.get("html") or ""

        if not html_content.strip():
            # Empty page — just page break
            if p_idx < len(pages) - 1:
                doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
            continue

        soup = BeautifulSoup(html_content, "lxml")
        # If html has a body wrapper, use body; else use soup itself
        body = soup.body if soup.body else soup

        # Walk top-level children
        for el in body.children:
            if isinstance(el, NavigableString):
                text = str(el).strip()
                if text:
                    p = doc.add_paragraph()
                    p.paragraph_format.line_spacing = line_spacing
                    run = p.add_run(text)
                    _set_font_safe(run, default_font, body_size)
                continue

            if not isinstance(el, Tag):
                continue

            name = el.name.lower()

            # ----- HEADINGS -----
            if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
                level = int(name[1])
                if mode == "replica":
                    size = 20 if level == 1 else (16 if level == 2 else 13)
                else:
                    size = 18 if level == 1 else (14 if level == 2 else 12)
                p = doc.add_paragraph()
                p.alignment = _parse_alignment(el)
                p.paragraph_format.space_before = Pt(10 if level == 1 else 6)
                p.paragraph_format.space_after = Pt(6 if level == 1 else 4)
                p.paragraph_format.line_spacing = line_spacing
                _add_inline_runs_recursive(
                    p, el, default_font, size, bold=True
                )

            # ----- PARAGRAPHS -----
            elif name == "p":
                p = doc.add_paragraph()
                p.alignment = _parse_alignment(el)
                p.paragraph_format.line_spacing = line_spacing
                p.paragraph_format.space_after = Pt(3 if mode == "replica" else 6)
                _add_inline_runs(p, el, default_font, body_size)

            # ----- LISTS -----
            elif name in ("ul", "ol"):
                style_name = "List Number" if name == "ol" else "List Bullet"
                for li in el.find_all("li", recursive=False):
                    p = doc.add_paragraph(style=style_name)
                    p.alignment = _parse_alignment(li)
                    p.paragraph_format.line_spacing = line_spacing
                    p.paragraph_format.space_after = Pt(2)
                    _add_inline_runs(p, li, default_font, body_size)

            # ----- TABLES -----
            elif name == "table":
                _add_table(doc, el, default_font, body_size - 1)

            # ----- BLOCKQUOTE / DIV (recurse into children) -----
            elif name in ("div", "blockquote", "section", "article", "header", "footer"):
                # Recurse: process inner tags as top-level
                for inner in el.children:
                    if isinstance(inner, NavigableString):
                        text = str(inner).strip()
                        if text:
                            p = doc.add_paragraph()
                            p.paragraph_format.line_spacing = line_spacing
                            run = p.add_run(text)
                            _set_font_safe(run, default_font, body_size)
                        continue
                    if not isinstance(inner, Tag):
                        continue
                    inner_name = inner.name.lower()
                    if inner_name in ("h1", "h2", "h3", "h4", "h5", "h6"):
                        level = int(inner_name[1])
                        size = (20 if level == 1 else (16 if level == 2 else 13)) if mode == "replica" else (18 if level == 1 else (14 if level == 2 else 12))
                        p = doc.add_paragraph()
                        p.alignment = _parse_alignment(inner)
                        p.paragraph_format.space_before = Pt(6)
                        p.paragraph_format.space_after = Pt(3)
                        p.paragraph_format.line_spacing = line_spacing
                        _add_inline_runs_recursive(p, inner, default_font, size, bold=True)
                    elif inner_name == "p":
                        p = doc.add_paragraph()
                        p.alignment = _parse_alignment(inner)
                        p.paragraph_format.line_spacing = line_spacing
                        p.paragraph_format.space_after = Pt(3 if mode == "replica" else 6)
                        _add_inline_runs(p, inner, default_font, body_size)
                    elif inner_name in ("ul", "ol"):
                        style_name = "List Number" if inner_name == "ol" else "List Bullet"
                        for li in inner.find_all("li", recursive=False):
                            p = doc.add_paragraph(style=style_name)
                            p.alignment = _parse_alignment(li)
                            p.paragraph_format.line_spacing = line_spacing
                            p.paragraph_format.space_after = Pt(2)
                            _add_inline_runs(p, li, default_font, body_size)
                    elif inner_name == "table":
                        _add_table(doc, inner, default_font, body_size - 1)

            # ----- BR (standalone) -----
            elif name == "br":
                doc.add_paragraph()

            # ----- HR (horizontal rule) -----
            elif name == "hr":
                p = doc.add_paragraph()
                p.add_run("―" * 40)

            # ----- Unknown tags — try to render text inside -----
            else:
                text = el.get_text(strip=True)
                if text:
                    p = doc.add_paragraph()
                    p.alignment = _parse_alignment(el)
                    p.paragraph_format.line_spacing = line_spacing
                    run = p.add_run(text)
                    _set_font_safe(run, default_font, body_size)

        # Page break between pages (not after last)
        if p_idx < len(pages) - 1:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # ===== Save =====
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()
