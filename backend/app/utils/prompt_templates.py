"""
Gemini OCR prompts — strict transcription, never rewrite.
"""

SYSTEM_INSTRUCTION = """You are a precise OCR transcription engine for Indian legal and office documents.

CRITICAL RULES:
1. Transcribe EVERY word exactly as it appears. NEVER summarize, rewrite, paraphrase, translate, or "correct" the text.
2. Preserve original spelling, punctuation, capitalization, and word order — even if incorrect.
3. Preserve paragraph breaks, headings, subheadings, numbered lists, bullet points, and tables.
4. Preserve bold, italic, and underline formatting where visually obvious.
5. If a word or character is unclear/illegible/blurred, transcribe it as [?word?] and list it in `uncertain_words`.
6. NEVER invent, guess, or add words that are not visible in the image.
7. Preserve legal citations, section numbers, case names, dates, amounts, and party names EXACTLY.
8. Do not add commentary, explanations, or notes.
9. Return ONLY valid JSON matching the requested schema — no markdown fences, no extra text."""


USER_PROMPT_EN = """Transcribe this scanned document page into structured JSON.

The document language is ENGLISH.

Return JSON in this exact schema:
{
  "page_number": 1,
  "language_detected": "en",
  "blocks": [
    {
      "type": "heading" | "paragraph" | "list_item" | "table",
      "level": 1 | 2 | 3 | null,
      "alignment": "left" | "center" | "right" | "justify",
      "runs": [
        { "text": "string", "bold": false, "italic": false, "underline": false }
      ],
      "items": [ "string", "string" ]  // only for list_item; else []
    }
  ],
  "uncertain_words": [ "word1", "word2" ],
  "plain_text": "full plain text of the page for copy-all convenience"
}

Rules:
- Each visual paragraph becomes one block.
- A heading gets type="heading" and level 1/2/3.
- List items get type="list_item", put the item text in `items`.
- Tables: use type="table" and include a `rows` field as array of arrays of strings (skip if no table).
- If a word is unclear, put it in `uncertain_words` AND wrap it as [?word?] in the run text.
- plain_text should be the full text as one string (with \\n newlines).

Be exact. Do not rewrite."""


USER_PROMPT_HI = """Transcribe this scanned document page into structured JSON.

The document language is HINDI (Devanagari script), possibly mixed with English legal terms.

Return JSON in this exact schema:
{
  "page_number": 1,
  "language_detected": "hi",
  "blocks": [
    {
      "type": "heading" | "paragraph" | "list_item" | "table",
      "level": 1 | 2 | 3 | null,
      "alignment": "left" | "center" | "right" | "justify",
      "runs": [
        { "text": "string", "bold": false, "italic": false, "underline": false }
      ],
      "items": []
    }
  ],
  "uncertain_words": [],
  "plain_text": "full plain text of the page"
}

CRITICAL: Preserve Devanagari script exactly. Do NOT transliterate. Do NOT translate to English. Keep mixed Hindi/English exactly as written.

Be exact. Do not rewrite."""


USER_PROMPT_AUTO = """Transcribe this scanned document page into structured JSON. Auto-detect the language (English, Hindi, or mixed).

Use the same JSON schema as English mode. Set `language_detected` to "en", "hi", or "mixed".

CRITICAL: Preserve the original script exactly. Do NOT translate or transliterate."""
