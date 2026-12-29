"""
Gemini Vision OCR service — HTML output (Phase 14).

Returns structured HTML content (tables, headings, alignment, etc.)
instead of JSON. Model fallback + rate-limit retry still applies.
"""
import os
import logging
import asyncio

import google.generativeai as genai

from app.utils.prompt_templates import (
    SYSTEM_INSTRUCTION,
    get_user_prompt,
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


def _clean_html(text: str) -> str:
    """Strip markdown fences or wrapper tags if model adds them."""
    t = (text or "").strip()

    # Remove markdown code fences
    if t.startswith("```"):
        lines = t.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        t = "\n".join(lines).strip()

    # Strip full <html>...</html> wrapper if present
    lower = t.lower()
    if "<html" in lower and "</html>" in lower:
        start = lower.find(">") + 1  # after <html ...>
        end = lower.rfind("</html>")
        t = t[start:end].strip()
        # If <body> exists, extract inside body
        lower2 = t.lower()
        if "<body" in lower2 and "</body>" in lower2:
            bstart = lower2.find(">") + 1
            bend = lower2.rfind("</body>")
            t = t[bstart:bend].strip()

    # Remove <!DOCTYPE> if any
    if t.lower().startswith("<!doctype"):
        t = t.split(">", 1)[1].strip() if ">" in t else t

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


def _call_gemini(model_name: str, prompt: str, image_part: dict) -> str:
    """Synchronous call to Gemini with one model. Returns HTML string. Raises on failure."""
    genai.configure(api_key=_GEMINI_API_KEY)
    model = genai.GenerativeModel(
        model_name=model_name,
        system_instruction=SYSTEM_INSTRUCTION,
        generation_config={
            "temperature": 0.0,
            # Note: no response_mime_type set — we want HTML, not JSON
        },
    )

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
    return raw_text


def _html_to_plain_text(html: str) -> str:
    """Extract plain text from HTML for copy-all convenience."""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "lxml")
        # Add newlines for block-level elements
        for tag in soup.find_all(["p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6"]):
            if tag.name == "br":
                tag.replace_with("\n")
            else:
                tag.append("\n")
        text = soup.get_text()
        # Collapse multiple newlines
        lines = [line.strip() for line in text.splitlines()]
        return "\n".join(line for line in lines if line)
    except Exception:
        # Fallback — strip tags roughly
        import re
        text = re.sub(r"<[^>]+>", "", html)
        return text.strip()


async def extract_page_from_image(
    image_bytes: bytes,
    mime_type: str,
    language: str = "auto",
    page_number: int = 1,
) -> dict:
    """
    Auto-discover available models and try each until one succeeds.

    Returns dict:
      {
        "page_number": int,
        "language": str,
        "html": str,           # full HTML content
        "plain_text": str,     # plain text version (for copy)
        "_model_used": str     # model that succeeded
      }
    """
    if not _GEMINI_API_KEY:
        raise Exception("GEMINI_API_KEY not configured")

    prompt = get_user_prompt(language)
    image_part = {"mime_type": mime_type, "data": image_bytes}

    models_to_try = _build_model_order()
    last_err = None
    raw_html = None
    used_model = None

    for model_name in models_to_try:
        try:
            logger.info(f"[OCR] Trying model: {model_name}")
            raw_html = _call_gemini(model_name, prompt, image_part)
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
                    raw_html = _call_gemini(model_name, prompt, image_part)
                    used_model = model_name
                    logger.info(f"[OCR] Success on retry with model: {model_name}")
                    break
                except Exception as e2:
                    logger.error(f"[OCR] Retry failed for {model_name}: {str(e2)}")
                    last_err = e2
                    raw_html = None
            else:
                raw_html = None

    if raw_html is None:
        raise Exception(f"All Gemini models failed. Last error: {str(last_err)}")

    cleaned_html = _clean_html(raw_html)

    if not cleaned_html or "<" not in cleaned_html:
        raise Exception(f"Gemini returned non-HTML output: {cleaned_html[:200]}")

    plain_text = _html_to_plain_text(cleaned_html)

    return {
        "page_number": page_number,
        "language": language or "auto",
        "html": cleaned_html,
        "plain_text": plain_text,
        "_model_used": used_model,
    }
