"""
Convert PDF pages to images using PyMuPDF (fitz).
"""
import fitz  # PyMuPDF


def pdf_to_page_images(pdf_bytes: bytes, dpi: int = 150) -> list:
    """Convert PDF (bytes) into list of PNG image bytes, one per page."""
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
