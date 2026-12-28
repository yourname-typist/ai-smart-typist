"""
/api/process — trigger background OCR on an uploaded document.

Phase 11b flow:
- POST /api/process returns job_id immediately
- Background task processes pages sequentially
- Frontend polls /api/jobs/{job_id} for progress
- GET /api/result/{document_id} returns all page OCR results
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

PAGE_DELAY_SECONDS = 4.5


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
    """
    Create job, kick off background OCR task, return job_id immediately.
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

    # Clear old OCR rows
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
    """
    Poll job status.
    """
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
    """
    Fetch all OCR page results for a document (sorted by page_number).
    """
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
