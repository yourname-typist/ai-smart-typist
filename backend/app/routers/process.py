"""
/api/process — trigger OCR on an uploaded document.
Currently handles single-page JPG/PNG. PDFs are handled in Phase 11.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import get_current_user
from app.services.supabase_service import get_supabase, get_storage_bucket
from app.services.gemini_service import extract_page_from_image

router = APIRouter()


class ProcessRequest(BaseModel):
    document_id: str
    mode: str = "replica"       # replica | a4
    language: str = "auto"      # en | hi | auto


@router.post("/api/process")
async def process_document(
    body: ProcessRequest,
    user=Depends(get_current_user),
):
    """
    1. Look up document row (owned by user).
    2. Download file bytes from Supabase Storage.
    3. If image → run Gemini OCR for single page.
    4. Save OCR page result to ocr_pages.
    5. Update document status = completed, page_count = 1.
    Return: { document_id, status, page_count, pages: [ {page_number, plain_text, ...} ] }
    """
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    supabase = get_supabase()

    # 1. Fetch document
    try:
        doc_resp = (
            supabase.table("documents")
            .select("*")
            .eq("id", body.document_id)
            .eq("user_id", user_id)
            .single()
            .execute()
        )
        doc = doc_resp.data
    except Exception:
        raise HTTPException(status_code=404, detail="Document not found")

    file_type = (doc.get("file_type") or "").lower()
    if file_type not in ("jpg", "jpeg", "png"):
        raise HTTPException(
            status_code=400,
            detail="Only JPG/PNG supported in this phase. PDFs coming in Phase 11.",
        )

    storage_path = doc["storage_path"]
    bucket = get_storage_bucket()

    # 2. Download bytes from Storage
    try:
        file_bytes = supabase.storage.from_(bucket).download(storage_path)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not download file: {str(e)}")

    # Mark as processing
    try:
        supabase.table("documents").update({"status": "processing"}).eq("id", body.document_id).execute()
    except Exception:
        pass

    # 3. Run Gemini OCR
    mime = "image/jpeg" if file_type in ("jpg", "jpeg") else "image/png"
    try:
        ocr = await extract_page_from_image(
            image_bytes=file_bytes,
            mime_type=mime,
            language=body.language,
            page_number=1,
        )
    except Exception as e:
        # mark failed
        supabase.table("documents").update({"status": "failed"}).eq("id", body.document_id).execute()
        raise HTTPException(status_code=500, detail=f"OCR failed: {str(e)}")

    # 4. Save to ocr_pages (upsert on document_id + page_number)
    try:
        # remove any existing page row for idempotency
        supabase.table("ocr_pages").delete().eq("document_id", body.document_id).eq("page_number", 1).execute()
        supabase.table("ocr_pages").insert({
            "document_id": body.document_id,
            "page_number": 1,
            "raw_json": ocr,
            "plain_text": ocr.get("plain_text", ""),
            "confidence": 0.9,
            "uncertain_spans": ocr.get("uncertain_words", []),
        }).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not save OCR: {str(e)}")

    # 5. Update document row
    try:
        supabase.table("documents").update({
            "status": "completed",
            "page_count": 1,
            "mode": body.mode,
            "language": body.language,
        }).eq("id", body.document_id).execute()
    except Exception:
        pass

    return {
        "document_id": body.document_id,
        "status": "completed",
        "page_count": 1,
        "pages": [
            {
                "page_number": 1,
                "language_detected": ocr.get("language_detected"),
                "blocks": ocr.get("blocks", []),
                "uncertain_words": ocr.get("uncertain_words", []),
                "plain_text": ocr.get("plain_text", ""),
            }
        ],
    }
