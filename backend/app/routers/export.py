"""
/api/export — generate DOCX (and later PDF) from OCR results.

Phase 13:
- POST /api/export/docx — returns DOCX as a file download
"""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.auth import get_current_user
from app.services.supabase_service import get_supabase
from app.services.docx_service import build_docx_a4

router = APIRouter()


class ExportRequest(BaseModel):
    document_id: str
    mode: str = "a4"    # "a4" (Professional) | "replica" (later)


@router.post("/api/export/docx")
async def export_docx(
    body: ExportRequest,
    user=Depends(get_current_user),
):
    """
    Fetch OCR pages for document, generate DOCX, stream as download.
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
    for row in rows:
        rj = row.get("raw_json") or {}
        pages.append({
            "page_number": row["page_number"],
            "blocks": rj.get("blocks", []),
            "plain_text": row.get("plain_text", ""),
        })

    # Generate DOCX
    try:
        docx_bytes = build_docx_a4(pages)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not generate DOCX: {str(e)}")

    # Sanitize filename
    orig = doc.get("original_filename") or "document"
    base = orig.rsplit(".", 1)[0] if "." in orig else orig
    safe_base = "".join(c for c in base if c.isalnum() or c in ("_", "-", " ")).strip() or "document"
    filename = f"{safe_base}_AI_Smart_Typist.docx"

    # Return as attachment
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    return Response(content=docx_bytes, headers=headers, media_type=headers["Content-Type"])
