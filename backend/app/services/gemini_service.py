"""
Gemini Vision OCR service with auto-discovery + model fallback + rate limit retry
+ safety filter relaxation for user-owned documents.
"""
import os
import json
import logging
import asyncio

import google.generativeai as genai

from app.utils.prompt_templates import (
    SYSTEM_INSTRUCTION,
    USER_PROMPT_EN,
    USER_PROMPT_HI,
    USER_PROMPT_AUTO,
)

logger = logging.getLogger("uvicorn.error")

_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
_PRIMARY_MODEL = os.getenv("GEMINI_MODEL", "").strip()

# Priority order: newest free-tier vision models first
_PREFERRED_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.7-flash",
]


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


def _get_available_vision_models() -> list:
    try:
        genai.configure(api_key=_GEMINI_API_KEY)
        available = []
        for m in genai.list_models():
            name = m.name.replace("models/", "")
            if (
                "flash" in name
                and "image" not in name
                and "tts" not in name
                and "audio" not in name
                and "live" not in name
            ):
                available.append(name)
        logger.info(f"[OCR] Available models from API: {available}")
        return available
    except Exception as e:
        logger.error(f"[OCR] Could not list models: {str(e)}")
        return []


def _build_model_order() -> list:
    order = []
    if _PRIMARY_MODEL:
        order.append(_PRIMARY_MODEL)
    available = _get_available_vision_models()
    for m in _PREFERRED_MODELS:
        if m in available and m not in order:
            order.append(m)
    for m in available:
        if m not in order:
            order.append(m)
    if not order:
        order = _PREFERRED_MODELS.copy()
    logger.info(f"[OCR] Model order: {order}")
    return order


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

    # Relax safety filters — user is transcribing their own legal/office documents
    safety_settings = {
        genai.types.HarmCategory.HARM_CATEGORY_HARASSMENT: genai.types.HarmBlockThreshold.BLOCK_NONE,
        genai.types.HarmCategory.HARM_CATEGORY_HATE_SPEECH: genai.types.HarmBlockThreshold.BLOCK_NONE,
        genai.types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT: genai.types.HarmBlockThreshold.BLOCK_NONE,
        genai.types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT: genai.types.HarmBlockThreshold.BLOCK_NONE,
    }

    response = model.generate_content(
        [prompt, image_part],
        safety_settings=safety_settings,
    )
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
    Auto-discover available models and try each until one succeeds.
    On 429 rate limit error, wait and retry the same model once.
    """
    if not _GEMINI_API_KEY:
        raise Exception("GEMINI_API_KEY not configured")

    prompt = _pick_prompt(language)
    image_part = {"mime_type": mime_type, "data": image_bytes}

    models_to_try = _build_model_order()
    last_err = None
    data = None
    used_model = None

    for model_name in models_to_try:
        try:
            logger.info(f"[OCR] Trying model: {model_name}")
            data = _call_gemini(model_name, prompt, image_part)
            used_model = model_name
            logger.info(f"[OCR] Success with model: {model_name}")
            break
        except Exception as e:
            err_str = str(e)
            logger.error(f"[OCR] Model {model_name} failed: {err_str}")
            last_err = e

            if "429" in err_str or "quota" in err_str.lower():
                logger.info(f"[OCR] Rate limit hit on {model_name}, waiting 35s before retry...")
                await asyncio.sleep(35)
                try:
                    logger.info(f"[OCR] Retrying model: {model_name}")
                    data = _call_gemini(model_name, prompt, image_part)
                    used_model = model_name
                    logger.info(f"[OCR] Success on retry with model: {model_name}")
                    break
                except Exception as e2:
                    logger.error(f"[OCR] Retry failed for {model_name}: {str(e2)}")
                    last_err = e2
                    data = None
            else:
                data = None

    if data is None:
        raise Exception(f"All Gemini models failed. Last error: {str(last_err)}")

    data.setdefault("page_number", page_number)
    data.setdefault("language_detected", language or "auto")
    data.setdefault("blocks", [])
    data.setdefault("uncertain_words", [])
    data.setdefault("plain_text", "")
    data["_model_used"] = used_model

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
