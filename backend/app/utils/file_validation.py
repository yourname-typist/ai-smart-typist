"""
File validation helpers.
"""
import filetype
from fastapi import HTTPException, status


ALLOWED_MIMES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
}

MAX_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB


def validate_upload(content: bytes, filename: str) -> dict:
    """
    Validate the uploaded file bytes.
    Returns: {"mime": str, "extension": str}
    Raises HTTPException on invalid file.
    """
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty file",
        )

    if len(content) > MAX_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File exceeds 25 MB limit",
        )

    kind = filetype.guess(content[:4096])
    if kind is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not detect file type",
        )

    if kind.mime not in ALLOWED_MIMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type: {kind.mime}. Allowed: PDF, JPG, PNG",
        )

    return {"mime": kind.mime, "extension": kind.extension}
