"""
Gemini Vision OCR service.
Uses Google Generative AI SDK (google-generativeai).
"""
import os
import json
import base64
import mimetypes
from typing import Optional

import google.generativeai as genai

from app.utils.prompt_templates import (
    SYSTEM_INSTRUCTION,
    USER_PROMPT_EN,
    USER_PROMPT_HI,
    USER_PROMPT_AUTO,
)

# Configure once
_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-helium")


def _get_model():
    genai.configure(api_key=_GEMINI_API_KEY)
    return genai.GenerativeModel(
        model_name=_GEMINI_MODEL,
        system_instruction=SYSTEM_INSTRUCTION,
        generation_config={
            "response_mime_type": "application/json",
            "temperature": 0.0,
        },
    )


def _pick_prompt(language: str) -> str:
    lang = (language or "auto").lower()
    if lang == "hi":
        return USER_PROMPT_HI
    if lang == "en":
        return USER_PROMPT_EN
    return USER_PROMPT_AUTO


def _clean_json(text: str) -> str:
    """Strip possible markdown fences if model adds them."""
    t = text.strip()
    if t.startswith("```"):
        # remove first line (```json) and trailing ```
        lines = t.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        t = "\n".join(lines).strip()
    return t


async def extract_page_from_image(
    image_bytes: bytes,
    mime_type: str,
    language: str = "auto",
    page_number: int = 1,
) -> dict:
    """
    Send an image to Gemini and get structured JSON back.

    Returns dict:
      {
        "page_number": int,
        "language_detected": str,
        "blocks": [...],
        "uncertain_words": [...],
        "plain_text": str
      }
    Raises Exception on failure.
    """
    if not _GEMINI_API_KEY:
        raise Exception("GEMINI_API_KEY not configured")

    model = _get_model()
    prompt = _pick_prompt(language)

    # Gemini python SDK accepts a list of parts: text + inline image
    image_part = {
        "mime_type": mime_type,
        "data": image_bytes,
    }

    try:
        response = model.generate_content([prompt, image_part])
        raw_text = response.text
    except Exception as e:
        raise Exception(f"Gemini API error: {str(e)}")

    cleaned = _clean_json(raw_text)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise Exception(f"Gemini returned invalid JSON: {str(e)} — raw: {cleaned[:300]}")

    # Ensure minimum required fields
    data.setdefault("page_number", page_number)
    data.setdefault("language_detected", language or "auto")
    data.setdefault("blocks", [])
    data.setdefault("uncertain_words", [])
    data.setdefault("plain_text", "")

    # If plain_text is empty, build from blocks
    if not data["plain_text"]:
        parts = []
        for b in data.get("blocks", []):
            if b.get("type") == "list_item":
                parts.extend(b.get("items", []))
            else:
                for run in b.get("runs", []):
                    parts.append(run.get("text", ""))
        data["plain_text"] = "\n".join(parts)

    return data
