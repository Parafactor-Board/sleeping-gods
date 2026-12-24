"""Optional page-by-page proofreading. No database writes or automatic retries."""

import base64
import http.client
import io
import json
import math
import ssl
from dataclasses import dataclass
from pathlib import Path

import truststore
from PIL import Image

import key_store
from image_ai import request
from library import text

@dataclass(frozen=True)
class Rates:
    input_usd: float
    output_usd: float
    patch_multiplier: float
    max_patches: int


# Standard Responses API prices per million tokens and high-detail image budgets.
MODELS = {
    "gpt-5.4": Rates(2.50, 15.00, 1.2, 2500),
    "gpt-5.4-mini": Rates(.75, 4.50, 1.2, 2500),
    "gpt-4.1-mini": Rates(.40, 1.60, 1.62, 6144),
}
MODEL = "gpt-5.4"
PROMPT = Path(__file__).with_name("story_prompt.hu.md")
OUTPUT_LIMIT = 8192
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["oldal", "szoveg", "bizonytalan"],
    "properties": {
        "oldal": {"type": "integer"},
        "szoveg": {"type": "string"},
        "bizonytalan": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["hely", "ok"],
            "properties": {"hely": {"type": "string"}, "ok": {"type": "string"}},
        }},
    },
}


def estimate_usd(drafts, model=MODEL):
    """Planning range, not a cap. Standard rates, no cached-input discount.

    https://developers.openai.com/api/docs/pricing
    https://developers.openai.com/api/docs/guides/images-vision
    """
    rates = MODELS[model]
    patches = min(rates.max_patches, math.ceil(1950 / 32) ** 2)
    overhead = len(PROMPT.read_text(encoding="utf-8")) + len(json.dumps(SCHEMA)) + 100
    low = high = 0
    for body in drafts:
        # Hungarian OCR: roughly 2–3 characters/token. Include image patches,
        # the repeated prompt, and extra output for missing lines and notes.
        upper_output = min(OUTPUT_LIMIT, len(body) * 1.3 / 2 + 250)
        low += ((overhead + len(body)) / 3 + 1536 * rates.patch_multiplier) * rates.input_usd
        low += (len(body) / 3 + 50) * rates.output_usd
        high += ((overhead + len(body)) / 2 + patches * rates.patch_multiplier) * rates.input_usd
        high += upper_output * rates.output_usd
    return low / 1_000_000, high / 1_000_000


def price_range(drafts, model):
    low, high = estimate_usd(drafts, model)
    return f"{low:.3f}–{high:.3f} USD"


def parse_response(response, page):
    try:
        if response["status"] != "completed":
            raise ValueError
        message, = [item for item in response["output"] if item["type"] == "message"]
        part, = message["content"]
        if part["type"] != "output_text":
            raise ValueError
        data = json.loads(part["text"])
        body = data["szoveg"]
        if (type(data["oldal"]) is not int or data["oldal"] != page or not isinstance(body, str)
                or not body.strip() or "\0" in body or not isinstance(data["bizonytalan"], list)):
            raise ValueError
        notes = [item["hely"] + ": " + item["ok"] for item in data["bizonytalan"]]
        return body.replace("\r\n", "\n").replace("\r", "\n"), notes
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ValueError(text("Hiányos vagy hibás AI-válasz. Az oldal változatlan maradt.",
                              "Incomplete or invalid AI response. The page was not changed.")) from None


def proofread(scan, selection, cancelled, *, model=MODEL):
    """Called only for a confirmed page or as part of an approved book run."""
    page, draft = selection
    if cancelled():
        return None, []
    if model not in MODELS:
        raise ValueError(text("Ismeretlen AI-modell.", "Unknown AI model."))
    key = key_store.load()
    if not key:
        raise ValueError(text("Add meg az OpenAI-kulcsot {}, vagy állítsd be az OPENAI_API_KEY értékét.",
                              "Enter an OpenAI key {} or set OPENAI_API_KEY.").format(key_store.WHERE))
    prompt = PROMPT.read_text(encoding="utf-8")
    # Use the displayed scan, not a file that could change after confirmation.
    image = scan.convert("RGB")
    image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
    image.info.clear()
    stream = io.BytesIO()
    image.save(stream, format="JPEG", quality=95)
    encoded = base64.b64encode(stream.getvalue()).decode("ascii")
    payload = {
        "model": model, "store": False, "instructions": prompt,
        "input": [{"role": "user", "content": [
            {"type": "input_text", "text": json.dumps({"oldal": page, "ocr": draft}, ensure_ascii=False)},
            {"type": "input_image", "image_url": "data:image/jpeg;base64," + encoded, "detail": "high"},
        ]}],
        "text": {"format": {"type": "json_schema", "name": "storybook_page", "strict": True, "schema": SCHEMA}},
        "max_output_tokens": OUTPUT_LIMIT,
    }
    if cancelled():
        return None, []
    try:
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        response = request(http.client.HTTPSConnection("api.openai.com", context=context, timeout=180),
                           "/v1/responses", {"Content-Type": "application/json", "Authorization": "Bearer " + key},
                           json.dumps(payload).encode())
    except (http.client.HTTPException, OSError, ValueError):
        raise RuntimeError(text("Nem érkezett érvényes válasz az OpenAI-tól.",
                                "No valid response from OpenAI.")) from None
    return parse_response(response, page)
