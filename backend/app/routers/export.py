"""
/api/export — generate DOCX from OCR results (Phase 14 — HTML-based).

- POST /api/export/docx — returns DOCX as a file download
  mode: "a4" (Professional) | "replica" (Exact Replica)
"""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.auth import get_current_user
from app.services.supabase_service import get_supabase
from app.services.docx_service import build_docx_from_html

router = APIRouter()


class ExportRequest(BaseModel):
    document_id: str
    mode: str = "a4"    # "a4" | "replica"


@router.post("/api/export/docx")
async def export_docx(
    body: ExportRequest,
    user=Depends(get_current_user),
):
    """
    Fetch OCR pages for document, generate DOCX from HTML, stream as download.
    """
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    supabase = get_supabase()

    # Verify document ownership
    try:
        doc = (
            supabase.table("documents")
            .select("*")
            .eq("id", body.document_id)
            .eq("user_id", user_id)
            .single()
            .execute()
        ).data
    except Exception:
        raise HTTPException(status_code=404, detail="Document not found")

    # Fetch OCR pages
    try:
        pages_resp = (
            supabase.table("ocr_pages")
            .select("*")
            .eq("document_id", body.document_id)
            .order("page_number")
            .execute()
        )
        rows = pages_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not fetch pages: {str(e)}")

    if not rows:
        raise HTTPException(status_code=400, detail="No OCR data found for this document")

    pages = []
    has_html = False
    for row in rows:
        rj = row.get("raw_json") or {}
        html_content = rj.get("html", "")
        if html_content:
            has_html = True
        pages.append({
            "page_number": row["page_number"],
            "html": html_content,
            "plain_text": row.get("plain_text", ""),
        })

    if not has_html:
        raise HTTPException(
            status_code=400,
            detail="No HTML content found. Please re-process this document with the latest version.",
        )

    # Determine mode
    mode = (body.mode or "a4").lower()
    if mode not in ("a4", "replica"):
        mode = "a4"

    # Generate DOCX from HTML
    try:
        docx_bytes = build_docx_from_html(pages, mode=mode)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not generate DOCX: {str(e)}")

    # Sanitize filename
    orig = doc.get("original_filename") or "document"
    base = orig.rsplit(".", 1)[0] if "." in orig else orig
    safe_base = "".join(c for c in base if c.isalnum() or c in ("_", "-", " ")).strip() or "document"

    mode_suffix = "Replica" if mode == "replica" else "A4"
    filename = f"{safe_base}_AI_Smart_Typist_{mode_suffix}.docx"

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    return Response(content=docx_bytes, headers=headers, media_type=headers["Content-Type"])
