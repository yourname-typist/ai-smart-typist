"""
/api/upload — accept single file OR multiple images OR session append.

Phase 21: session_id support for appending pages to existing image sessions.
"""
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status
from typing import List

from app.auth import get_current_user
from app.utils.file_validation import validate_upload
from app.services.supabase_service import (
    get_supabase,
    upload_file_to_storage,
    delete_file_from_storage,
)

router = APIRouter()


@router.post("/api/upload")
async def upload_document(
    files: List[UploadFile] = File(...),
    session_id: str = Form(None),
    user=Depends(get_current_user),
):
    user_id = user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid user")

    if not files or len(files) == 0:
        raise HTTPException(status_code=400, detail="No files provided")
    if len(files) > 100:
        raise HTTPException(status_code=400, detail="Too many files (max 100)")

    # Validate all files
    file_metas = []
    for f in files:
        content = await f.read()
        meta = validate_upload(content, f.filename or "unknown")
        file_metas.append({
            "filename": f.filename,
            "content": content,
            "mime": meta["mime"],
            "ext": meta["extension"],
        })

    supabase = get_supabase()

    # ============ SESSION UPLOAD (Option B) ============
    if session_id:
        # Session upload only supported for images
        if not all(m["ext"] in ("jpg", "jpeg", "png") for m in file_metas):
            raise HTTPException(
                status_code=400,
                detail="Session upload only supports images",
            )

        # Verify session ownership + check file_type
        try:
            existing_doc = (
                supabase.table("documents")
                .select("*")
                .eq("id", session_id)
                .eq("user_id", user_id)
                .single()
                .execute()
            ).data
        except Exception:
            raise HTTPException(status_code=404, detail="Session not found")

        existing_type = (existing_doc.get("file_type") or "").lower()
        if existing_type not in ("images", "jpg", "jpeg", "png"):
            raise HTTPException(
                status_code=400,
                detail=f"Cannot append to '{existing_type}' session. Only image sessions support adding pages.",
            )

        # Upload new files
        new_paths = []
        try:
            for m in file_metas:
                path = upload_file_to_storage(m["content"], m["ext"])
                new_paths.append(path)
        except Exception as e:
            for p in new_paths:
                delete_file_from_storage(p)
            raise HTTPException(status_code=500, detail=f"Storage upload failed: {str(e)}")

        # Build combined paths
        existing_paths = list(existing_doc.get("storage_paths") or [])
        if not existing_paths and existing_doc.get("storage_path"):
            existing_paths = [existing_doc["storage_path"]]
        all_paths = existing_paths + new_paths

        try:
            supabase.table("documents").update({
                "storage_paths": all_paths,
                "storage_path": all_paths[0],
                "file_type": "images",
                "page_count": len(all_paths),
            }).eq("id", session_id).execute()
        except Exception as e:
            for p in new_paths:
                delete_file_from_storage(p)
            raise HTTPException(status_code=500, detail=f"DB update failed: {str(e)}")

        return {
            "document_id": session_id,
            "filename": existing_doc.get("original_filename") or "session",
            "file_type": "images",
            "page_count": len(all_paths),
            "storage_path": all_paths[0],
            "storage_paths": all_paths,
            "is_new_session": False,
        }

    # ============ NEW SESSION (existing behavior) ============
    is_pdf = len(files) == 1 and file_metas[0]["ext"] == "pdf"
    is_single_image = len(files) == 1 and file_metas[0]["ext"] in ("jpg", "jpeg", "png")
    is_multi_images = len(files) > 1 and all(
        m["ext"] in ("jpg", "jpeg", "png") for m in file_metas
    )

    if len(files) > 1 and not is_multi_images:
        raise HTTPException(
            status_code=400,
            detail="Multiple uploads only supported for images.",
        )

    storage_paths = []
    try:
        for m in file_metas:
            path = upload_file_to_storage(m["content"], m["ext"])
            storage_paths.append(path)
    except Exception as e:
        for p in storage_paths:
            delete_file_from_storage(p)
        raise HTTPException(status_code=500, detail=f"Storage upload failed: {str(e)}")

    if is_pdf:
        file_type = "pdf"
        page_count = 0
    elif is_single_image:
        file_type = file_metas[0]["ext"]
        page_count = 1
    else:
        file_type = "images"
        page_count = len(file_metas)

    try:
        insert_payload = {
            "user_id": user_id,
            "original_filename": file_metas[0]["filename"],
            "file_type": file_type,
            "page_count": page_count,
            "status": "uploaded",
            "storage_path": storage_paths[0],
            "storage_paths": storage_paths if len(storage_paths) > 1 else None,
        }
        result = supabase.table("documents").insert(insert_payload).execute()
        doc = result.data[0]
    except Exception as e:
        for p in storage_paths:
            delete_file_from_storage(p)
        raise HTTPException(status_code=500, detail=f"DB insert failed: {str(e)}")

    return {
        "document_id": doc["id"],
        "filename": doc["original_filename"],
        "file_type": doc["file_type"],
        "page_count": page_count,
        "storage_path": storage_paths[0],
        "storage_paths": storage_paths,
        "is_new_session": True,
    }
