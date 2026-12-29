"""
/api/process — trigger background OCR on an uploaded document.

Phase 12a flow:
- Supports single PDF, single image, OR multiple images (mobile scans)
- POST /api/process returns job_id immediately
- Background task processes pages sequentially
- Frontend polls /api/jobs/{job_id} for progress
- GET /api/result/{document_id} returns all page OCR results
- GET /api/documents returns recent documents + pages for live sync
- DELETE /api/documents resets all sessions for this user
"""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from pydantic import BaseModel

from app.auth import get_current_user
from app.services.supabase_service import get_supabase, get_storage_bucket
from app.services.gemini_service import extract_page_from_image
from app.services.pdf_to_images import pdf_to_page_images
from app.services.job_service import create_job, update_job, get_job

logger = logging.getLogger("uvicorn.error")

router = APIRouter()

PAGE_DELAY_SECONDS = 14


class ProcessRequest(BaseModel):
    document_id: str
    mode: str = "replica"
    language: str = "auto"


@router.post("/api/process")
async def process_document(
    body: ProcessRequest,
    background_tasks: BackgroundTasks,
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
    if file_type not in ("pdf", "jpg", "jpeg", "png", "images"):
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {file_type}")

    bucket = get_storage_bucket()
    pages_data = []

    try:
        if file_type == "pdf":
            storage_path = doc["storage_path"]
            file_bytes = supabase.storage.from_(bucket).download(storage_path)
            page_images = pdf_to_page_images(file_bytes, dpi=150)
            if not page_images:
                raise HTTPException(status_code=400, detail="PDF has no pages")
            for idx, img_bytes in enumerate(page_images, start=1):
                pages_data.append((idx, img_bytes, "image/png"))
            page_count = len(page_images)

        elif file_type == "images":
            storage_paths = doc.get("storage_paths") or []
            if not storage_paths:
                raise HTTPException(status_code=400, detail="No image paths found")
            for idx, path in enumerate(storage_paths, start=1):
                img_bytes = supabase.storage.from_(bucket).download(path)
                pages_data.append((idx, img_bytes, "image/jpeg"))
            page_count = len(storage_paths)

        else:
            storage_path = doc["storage_path"]
            file_bytes = supabase.storage.from_(bucket).download(storage_path)
            mime = "image/jpeg" if file_type in ("jpg", "jpeg") else "image/png"
            pages_data.append((1, file_bytes, mime))
            page_count = 1
    except HTTPException:
        raise
    except Exception as e:
        supabase.table("documents").update({"status": "failed"}).eq("id", body.document_id).execute()
        raise HTTPException(status_code=500, detail=f"Could not process file: {str(e)}")

    logger.info(f"[PROCESS] document={body.document_id} pages={page_count}")

    # 4. Create job row
    job = create_job(user_id, body.document_id, page_count, body.mode, body.language)
    job_id = job["id"]

    # Mark document as processing
    try:
        supabase.table("documents").update({
            "status": "processing",
            "page_count": page_count,
            "mode": body.mode,
            "language": body.language,
        }).eq("id", body.document_id).execute()
    except Exception:
        pass

    # 5. Schedule background task
    background_tasks.add_task(
        _run_ocr_job,
        job_id,
        body.document_id,
        body.mode,
        body.language,
        pages_data,
    )

    return {
        "job_id": job_id,
        "document_id": body.document_id,
        "status": "queued",
        "pages_total": page_count,
    }


async def _run_ocr_job(job_id: str, document_id: str, mode: str, language: str, pages_data: list):
    """
    Background worker. Processes pages one by one, updates job progress.
    """
    supabase = get_supabase()
    results_count = 0
    failed = []

    try:
        supabase.table("ocr_pages").delete().eq("document_id", document_id).execute()
    except Exception:
        pass

    update_job(job_id, status="processing")

    for (page_no, img_bytes, mime) in pages_data:
        try:
            update_job(job_id, current_page=page_no)

            if page_no > 1:
                await asyncio.sleep(PAGE_DELAY_SECONDS)

            ocr = await extract_page_from_image(
                image_bytes=img_bytes,
                mime_type=mime,
                language=language,
                page_number=page_no,
            )

            supabase.table("ocr_pages").insert({
                "document_id": document_id,
                "page_number": page_no,
                "raw_json": ocr,
                "plain_text": ocr.get("plain_text", ""),
                "confidence": 0.9,
                "uncertain_spans": ocr.get("uncertain_words", []),
            }).execute()

            results_count += 1
            update_job(job_id, pages_done=results_count)

        except Exception as e:
            logger.error(f"[JOB {job_id}] page {page_no} failed: {str(e)}")
            failed.append({"page": page_no, "error": str(e)})
            try:
                supabase.table("ocr_pages").insert({
                    "document_id": document_id,
                    "page_number": page_no,
                    "raw_json": {"error": str(e)},
                    "plain_text": "",
                    "confidence": 0.0,
                    "uncertain_spans": [],
                }).execute()
            except Exception:
                pass

    final_status = "completed" if results_count > 0 else "failed"
    error_msg = None
    if failed:
        error_msg = f"{len(failed)} page(s) failed"

    update_job(job_id, status=final_status, pages_done=results_count, error=error_msg)

    try:
        supabase.table("documents").update({
            "status": final_status,
        }).eq("id", document_id).execute()
    except Exception:
        pass


@router.get("/api/jobs/{job_id}")
async def get_job_status(job_id: str, user=Depends(get_current_user)):
    user_id = user.get("id")
    job = get_job(job_id)
    if not job or job.get("user_id") != user_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": job["id"],
        "document_id": job["document_id"],
        "status": job["status"],
        "pages_total": job["pages_total"],
        "pages_done": job["pages_done"],
        "current_page": job["current_page"],
        "error": job.get("error"),
    }


@router.get("/api/result/{document_id}")
async def get_result(document_id: str, user=Depends(get_current_user)):
    user_id = user.get("id")
    supabase = get_supabase()

    try:
        doc = (
            supabase.table("documents")
            .select("*")
            .eq("id", document_id)
            .eq("user_id", user_id)
            .single()
            .execute()
        ).data
    except Exception:
        raise HTTPException(status_code=404, detail="Document not found")

    try:
        pages_resp = (
            supabase.table("ocr_pages")
            .select("*")
            .eq("document_id", document_id)
            .order("page_number")
            .execute()
        )
        rows = pages_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not fetch results: {str(e)}")

    pages = []
    for row in rows:
        rj = row.get("raw_json") or {}
        pages.append({
            "page_number": row["page_number"],
            "language_detected": rj.get("language_detected"),
            "blocks": rj.get("blocks", []),
            "uncertain_words": rj.get("uncertain_words", []),
            "plain_text": row.get("plain_text", ""),
        })

    return {
        "document_id": document_id,
        "status": doc.get("status"),
        "page_count": doc.get("page_count"),
        "pages": pages,
    }


# ============================================================
# Live Sync endpoint
# ============================================================
@router.get("/api/documents")
async def list_documents(user=Depends(get_current_user)):
    """
    List recent documents for the current user with their completed pages.
    Used for live-sync between mobile and PC (and sessions sidebar).
    """
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    supabase = get_supabase()

    try:
        docs_resp = (
            supabase.table("documents")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(10)
            .execute()
        )
        docs = docs_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not fetch documents: {str(e)}")

    result = []
    for doc in docs:
        try:
            pages_resp = (
                supabase.table("ocr_pages")
                .select("*")
                .eq("document_id", doc["id"])
                .order("page_number")
                .execute()
            )
            rows = pages_resp.data or []
        except Exception:
            rows = []

        pages = []
        for row in rows:
            rj = row.get("raw_json") or {}
            pages.append({
                "page_number": row["page_number"],
                "language_detected": rj.get("language_detected"),
                "blocks": rj.get("blocks", []),
                "uncertain_words": rj.get("uncertain_words", []),
                "plain_text": row.get("plain_text", ""),
            })

        result.append({
            "document_id": doc["id"],
            "filename": doc.get("original_filename"),
            "status": doc.get("status"),
            "page_count": doc.get("page_count"),
            "mode": doc.get("mode"),
            "language": doc.get("language"),
            "created_at": doc.get("created_at"),
            "pages": pages,
        })

    return {"documents": result}


# ============================================================
# Reset all sessions for current user
# ============================================================
@router.delete("/api/documents")
async def delete_all_documents(user=Depends(get_current_user)):
    """
    Delete all documents (sessions), their pages, and jobs for this user.
    Also removes uploaded files from Supabase Storage.
    """
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    supabase = get_supabase()
    bucket = get_storage_bucket()

    try:
        docs_resp = (
            supabase.table("documents")
            .select("id, storage_path, storage_paths")
            .eq("user_id", user_id)
            .execute()
        )
        docs = docs_resp.data or []
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Fetch failed: {str(e)}")

    # Collect file paths from Supabase Storage
    paths_to_remove = []
    for d in docs:
        if d.get("storage_path"):
            paths_to_remove.append(d["storage_path"])
        if d.get("storage_paths"):
            paths_to_remove.extend(d["storage_paths"])

    if paths_to_remove:
        try:
            supabase.storage.from_(bucket).remove(paths_to_remove)
        except Exception as e:
            logger.error(f"[RESET] Storage remove failed: {str(e)}")

    # Delete documents (cascade removes ocr_pages if FK set)
    try:
        supabase.table("documents").delete().eq("user_id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Delete failed: {str(e)}")

    # Delete jobs explicitly (safety)
    try:
        supabase.table("jobs").delete().eq("user_id", user_id).execute()
    except Exception:
        pass

    return {"deleted": len(docs), "status": "ok"}


class PageEditRequest(BaseModel):
    blocks: list
    plain_text: str
    uncertain_words: list = []


@router.patch("/api/result/{document_id}/page/{page_number}")
async def update_page_result(
    document_id: str,
    page_number: int,
    body: PageEditRequest,
    user=Depends(get_current_user),
):
    """
    Update an OCR page result (user made manual edits in preview).
    Saves updated blocks, plain_text, uncertain_words.
    """
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    supabase = get_supabase()

    # Verify document ownership
    try:
        doc = (
            supabase.table("documents")
            .select("id")
            .eq("id", document_id)
            .eq("user_id", user_id)
            .single()
            .execute()
        ).data
    except Exception:
        raise HTTPException(status_code=404, detail="Document not found")

    # Verify page exists
    try:
        existing = (
            supabase.table("ocr_pages")
            .select("id, raw_json")
            .eq("document_id", document_id)
            .eq("page_number", page_number)
            .single()
            .execute()
        ).data
    except Exception:
        raise HTTPException(status_code=404, detail="Page not found")

    # Update raw_json (keep language_detected and other fields)
    old_raw = existing.get("raw_json") or {}
    new_raw = dict(old_raw)
    new_raw["blocks"] = body.blocks
    new_raw["plain_text"] = body.plain_text
    new_raw["uncertain_words"] = body.uncertain_words
    new_raw["edited_by_user"] = True

    try:
        supabase.table("ocr_pages").update({
            "raw_json": new_raw,
            "plain_text": body.plain_text,
            "uncertain_spans": body.uncertain_words,
        }).eq("document_id", document_id).eq("page_number", page_number).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Could not save edit: {str(e)}")

    return {
        "document_id": document_id,
        "page_number": page_number,
        "status": "saved",
    }
