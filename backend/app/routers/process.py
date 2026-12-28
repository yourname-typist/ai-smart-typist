"""
/api/process — trigger OCR on an uploaded document.
Supports:
  - Single-page JPG/PNG images
  - Multi-page PDFs (converted to page images then OCR'd one by one)
"""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth import get_current_user
from app.services.supabase_service import get_supabase, get_storage_bucket
from app.services.gemini_service import extract_page_from_image
from app.services.pdf_to_images import pdf_to_page_images

logger = logging.getLogger("uvicorn.error")

router = APIRouter()

# Delay between pages to avoid Gemini free-tier rate limit (15 req/min)
PAGE_DELAY_SECONDS = 4.5


class ProcessRequest(BaseModel):
    document_id: str
    mode: str = "replica"       # replica | a4
    language: str = "auto"      # en | hi | auto


@router.post("/api/process")
async def process_document(
    body: ProcessRequest,
    user=Depends(get_current_user),
):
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
    if file_type not in ("pdf", "jpg", "jpeg", "png"):
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {file_type}")

    storage_path = doc["storage_path"]
    bucket = get_storage_bucket()

    # 2. Download bytes
    try:
        file_bytes = supabase.storage.from_(bucket).download(storage_path)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not download file: {str(e)}")

    # Mark processing
    try:
        supabase.table("documents").update({"status": "processing"}).eq("id", body.document_id).execute()
    except Exception:
        pass

    # 3. Build page-image list
    pages_data = []
    try:
        if file_type == "pdf":
            page_images = pdf_to_page_images(file_bytes, dpi=150)
            if not page_images:
                raise HTTPException(status_code=400, detail="PDF has no pages")
            for idx, img_bytes in enumerate(page_images, start=1):
                pages_data.append((idx, img_bytes, "image/png"))
            page_count = len(page_images)
        else:
            mime = "image/jpeg" if file_type in ("jpg", "jpeg") else "image/png"
            pages_data.append((1, file_bytes, mime))
            page_count = 1
    except HTTPException:
        raise
    except Exception as e:
        supabase.table("documents").update({"status": "failed"}).eq("id", body.document_id).execute()
        raise HTTPException(status_code=500, detail=f"Could not process file: {str(e)}")

    logger.info(f"[PROCESS] document={body.document_id} pages={page_count}")

    # 4. Clear old OCR rows
    try:
        supabase.table("ocr_pages").delete().eq("document_id", body.document_id).execute()
    except Exception:
        pass

    # 5. OCR each page
    results = []
    failed_pages = []

    for (page_no, img_bytes, mime) in pages_data:
        try:
            if page_no > 1:
                await asyncio.sleep(PAGE_DELAY_SECONDS)

            ocr = await extract_page_from_image(
                image_bytes=img_bytes,
                mime_type=mime,
                language=body.language,
                page_number=page_no,
            )

            supabase.table("ocr_pages").insert({
                "document_id": body.document_id,
                "page_number": page_no,
                "raw_json": ocr,
                "plain_text": ocr.get("plain_text", ""),
                "confidence": 0.9,
                "uncertain_spans": ocr.get("uncertain_words", []),
            }).execute()

            results.append({
                "page_number": page_no,
                "language_detected": ocr.get("language_detected"),
                "blocks": ocr.get("blocks", []),
                "uncertain_words": ocr.get("uncertain_words", []),
                "plain_text": ocr.get("plain_text", ""),
            })

        except Exception as e:
            logger.error(f"[PROCESS] page {page_no} failed: {str(e)}")
            failed_pages.append({"page_number": page_no, "error": str(e)})
            try:
                supabase.table("ocr_pages").insert({
                    "document_id": body.document_id,
                    "page_number": page_no,
                    "raw_json": {"error": str(e)},
                    "plain_text": "",
                    "confidence": 0.0,
                    "uncertain_spans": [],
                }).execute()
            except Exception:
                pass

    # 6. Update document status
    final_status = "completed" if results else "failed"
    try:
        supabase.table("documents").update({
            "status": final_status,
            "page_count": page_count,
            "mode": body.mode,
            "language": body.language,
        }).eq("id", body.document_id).execute()
    except Exception:
        pass

    return {
        "document_id": body.document_id,
        "status": final_status,
        "page_count": page_count,
        "pages": results,
        "failed_pages": failed_pages,
    }
