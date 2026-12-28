"""
Gemini Vision OCR service with robust error handling + model fallback.
"""
import os
import json
import logging

import google.generativeai as genai

from app.utils.prompt_templates import (
    SYSTEM_INSTRUCTION,
    USER_PROMPT_EN,
    USER_PROMPT_HI,
    USER_PROMPT_AUTO,
)

logger = logging.getLogger("uvicorn.error")

_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
_PRIMARY_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
_FALLBACK_MODELS = ["gemini-2.0-flash", "gemini-1.5-flash", "gemini-2.5-flash"]


def _pick_prompt(language: str) -> str:
    lang = (language or "auto").lower()
    if lang == "hi":
        return USER_PROMPT_HI
    if lang == "en":
        return USER_PROMPT_EN
    return USER_PROMPT_AUTO


def _clean_json(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        lines = t.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        t = "\n".join(lines).strip()
    return t


def _call_gemini(model_name: str, prompt: str, image_part: dict) -> dict:
    """Synchronous call to Gemini with one model. Raises on failure."""
    genai.configure(api_key=_GEMINI_API_KEY)
    model = genai.GenerativeModel(
        model_name=model_name,
        system_instruction=SYSTEM_INSTRUCTION,
        generation_config={
            "response_mime_type": "application/json",
            "temperature": 0.0,
        },
    )
    response = model.generate_content([prompt, image_part])
    raw_text = getattr(response, "text", None)
    if not raw_text:
        raise Exception(f"Empty response from {model_name}")
    cleaned = _clean_json(raw_text)
    data = json.loads(cleaned)
    return data


async def extract_page_from_image(
    image_bytes: bytes,
    mime_type: str,
    language: str = "auto",
    page_number: int = 1,
) -> dict:
    """
    Try primary model, then fallbacks. Raise last error if all fail.
    """
    if not _GEMINI_API_KEY:
        raise Exception("GEMINI_API_KEY not configured")

    prompt = _pick_prompt(language)
    image_part = {"mime_type": mime_type, "data": image_bytes}

    models_to_try = [_PRIMARY_MODEL] + [m for m in _FALLBACK_MODELS if m != _PRIMARY_MODEL]
    last_err = None
    data = None

    for model_name in models_to_try:
        try:
            logger.info(f"[OCR] Trying model: {model_name}")
            data = _call_gemini(model_name, prompt, image_part)
            logger.info(f"[OCR] Success with model: {model_name}")
            break
        except Exception as e:
            logger.error(f"[OCR] Model {model_name} failed: {str(e)}")
            last_err = e
            data = None

    if data is None:
        raise Exception(f"All Gemini models failed. Last error: {str(last_err)}")

    # Normalize fields
    data.setdefault("page_number", page_number)
    data.setdefault("language_detected", language or "auto")
    data.setdefault("blocks", [])
    data.setdefault("uncertain_words", [])
    data.setdefault("plain_text", "")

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
