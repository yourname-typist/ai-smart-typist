"""
Convert PDF pages to images using PyMuPDF (fitz).
PyMuPDF is a pure-Python wheel — no system dependencies (works on Render free tier).
"""
import fitz  # PyMuPDF


def pdf_to_page_images(pdf_bytes: bytes, dpi: int = 150) -> list:
    """
    Convert a PDF (bytes) into a list of PNG image bytes, one per page.

    Args:
        pdf_bytes: raw PDF file bytes
        dpi: rendering resolution (150 = good balance of quality vs speed)

    Returns:
        list[bytes] — each item is PNG bytes for that page
    """
    images = []
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        for page in doc:
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            images.append(pix.tobytes("png"))
    finally:
        doc.close()
    return images


def get_pdf_page_count(pdf_bytes: bytes) -> int:
    """Return number of pages in PDF."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        return doc.page_count
    finally:
        doc.close()
