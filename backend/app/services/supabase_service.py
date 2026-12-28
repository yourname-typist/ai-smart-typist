"""
Supabase helpers (service role).
"""
from supabase import create_client, Client
import os
import uuid


SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
SUPABASE_STORAGE_BUCKET = os.getenv("SUPABASE_STORAGE_BUCKET", "documents")


def get_supabase() -> Client:
    """Return a Supabase client using the service role key (backend only)."""
    return create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)


def get_storage_bucket() -> str:
    return SUPABASE_STORAGE_BUCKET


def upload_file_to_storage(content: bytes, extension: str) -> str:
    """
    Upload file content to Supabase Storage.
    Returns: storage_path (e.g. "uploads/uuid.pdf")
    """
    supabase = get_supabase()
    bucket = get_storage_bucket()
    path = f"uploads/{uuid.uuid4()}.{extension}"
    supabase.storage.from_(bucket).upload(
        path=path,
        file=content,
        file_options={"content-type": "application/octet-stream"},
    )
    return path


def delete_file_from_storage(path: str) -> None:
    """Delete a file from Supabase Storage (ignore errors)."""
    try:
        supabase = get_supabase()
        bucket = get_storage_bucket()
        supabase.storage.from_(bucket).remove([path])
    except Exception:
        pass
