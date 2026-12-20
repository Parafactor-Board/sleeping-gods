"""Optional image-to-image backends. Only called by the builder after explicit confirmation."""

import base64
import http.client
import io
import json
import os
import re
import ssl
import uuid

import numpy as np
import truststore
from PIL import Image, ImageFilter, ImageOps

from library import text

DEFAULT_MODEL = "gpt-image-2.6-sunburst"
PROMPT = (
    "Restore this supplied physical atlas scan as a clean, richly detailed, hand-painted digital map. "
    "Remove scanner noise and the page seam. Preserve the precise top-down composition, coastline, "
    "scale, locations and all printed symbols, paths, numbers and labels verbatim in their original "
    "positions. Do not invent or move any feature. Keep margins and aspect ratio unchanged."
)
SPINE_PROMPT = (
    "Retouch only visible binding damage inside the mask: punch holes, scanner shadows, "
    "stretched pixels and breaks at the page join. The mask is a limit, not an area to repaint. "
    "Keep intact artwork unchanged even inside the mask. Preserve the exact silhouettes of "
    "islands, rocks and coastlines, including narrow tips and gaps of water. Keep every route "
    "dot in its original position, size and spacing. Never add, erase or move dots, symbols, "
    "numbers or text. If a detail is uncertain, leave it unchanged. "
    "Fill damaged background only with texture from the same surface immediately beside it. "
    "At each height, match the color, brightness, grain and brushwork at both edges of the repair. "
    "Continue the existing water gradients smoothly without a vertical stripe, new waves, "
    "diagonal streaks or a change in contrast. Keep the original framing and scale."
)


def repair_spine(scan, join, edit):
    """Send only the spine and its surroundings. White mask pixels are editable."""
    context = min(join, scan.width - join, max(1, scan.height // 3))
    box = (join - context, 0, join + context, scan.height)
    crop = scan.crop(box)
    radius = max(1, min(context // 2, round(min(join, scan.width - join) * .05)))
    band = (context - radius, 0, context + radius, scan.height)
    pixels = np.asarray(crop.crop(band))
    red, green, blue = pixels.transpose(2, 0, 1)
    # Buffer red number rings and pale printed badges before blending any generated pixels.
    ink = ((red > 125) & (red > green * 1.55) & (red > blue * 1.5)) | (
        (red > 205) & (green > 155) & (blue < green * .9))
    protected = Image.fromarray(ink.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(7))
    mask = Image.new("L", crop.size)
    mask.paste(ImageOps.invert(protected), band)
    if not mask.getbbox():
        return scan.copy()
    repaired = edit(crop, mask=mask)
    # The model may change even unmasked pixels. Enforce the boundary at source resolution.
    feather = mask.filter(ImageFilter.GaussianBlur(max(1, radius / 6))).point(lambda v: max(0, 2 * v - 255))
    feather.paste(0, mask=ImageOps.invert(mask))
    result = scan.copy()
    result.paste(repaired, box, feather)
    return result


def openai_error(response):
    """Only display short diagnostics, never raw messages that may echo keys or input."""
    try:
        payload = json.loads(response.read(16 * 1024))
    except (ValueError, OSError, http.client.HTTPException, RecursionError):
        payload = {}
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        error = {}

    code = error.get("code")
    if not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", code):
        code = ""
    param = error.get("param")
    if param not in ("model", "image", "image[]", "images", "mask", "size", "quality", "store", "n", "prompt"):
        param = ""
    message = str(error.get("message", "")).lower()
    if code in ("billing_hard_limit_reached", "insufficient_quota") or "billing hard limit" in message:
        hint = text("Ellenőrizd az API-egyenleget és a költési limitet.",
                    "Check your API balance and spending limit.")
    elif response.status == 401 or code == "invalid_api_key":
        hint = text("Ellenőrizd az OpenAI API-kulcsot.", "Check your OpenAI API key.")
    elif code == "model_not_found" or param == "model" or "model has been deprecated" in message:
        hint = text("A képmodell nem érhető el. Ellenőrizd a modellt és a hozzáférést.",
                    "Image model unavailable. Check the model and access.")
    elif response.status == 403:
        hint = text("Ellenőrizd a projekt képgenerálási jogosultságát.",
                    "Check the project's image generation permissions.")
    elif response.status == 429:
        hint = text("Elérted az API-korlátot. Próbáld később.", "API limit reached. Try again later.")
    elif response.status == 400:
        hint = text("Az API elutasította a képszerkesztési kérést.", "The API rejected the image edit request.")
    else:
        hint = text("A képszerkesztés sikertelen.", "Image editing failed.")
    details = ", ".join(filter(None, (f"HTTP {response.status}", code, param)))
    return RuntimeError(f"OpenAI ({details}): {hint}")


def request(connection, path, headers, body):
    try:
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            if path == "/v1/images/edits":
                raise openai_error(response)
            raise RuntimeError(text("AI-hiba (HTTP {}). Ellenőrizd a szolgáltatást és a hozzáférést.",
                                    "AI error (HTTP {}). Check service and access.").format(response.status))
        data = response.read(32 * 1024 * 1024 + 1)
        if len(data) > 32 * 1024 * 1024:
            raise ValueError(text("Túl nagy AI-válasz.", "AI response too large."))
        return json.loads(data)
    finally:
        connection.close()


def local_ai(scan, *, mask=None):
    """AUTOMATIC1111 running locally with --api and an installed img2img model."""
    scale = 1024 / max(scan.size)
    size = tuple(max(64, round(side * scale / 8) * 8) for side in scan.size)
    stream = io.BytesIO()
    scan.resize(size, Image.Resampling.LANCZOS).save(stream, format="PNG")
    payload = {"init_images": [base64.b64encode(stream.getvalue()).decode("ascii")],
               "prompt": PROMPT, "width": size[0], "height": size[1], "steps": 24,
               "denoising_strength": 0.26, "send_images": True, "save_images": False}
    if mask is not None:
        stream = io.BytesIO()
        mask.resize(size, Image.Resampling.NEAREST).save(stream, format="PNG")
        payload.update(mask=base64.b64encode(stream.getvalue()).decode("ascii"), prompt=SPINE_PROMPT,
                       denoising_strength=.7, mask_blur=2, inpainting_fill=1)
    try:
        result = request(http.client.HTTPConnection("127.0.0.1", 7860, timeout=600), "/sdapi/v1/img2img",
                         {"Content-Type": "application/json"}, json.dumps(payload).encode())
    except ConnectionRefusedError as exc:
        raise RuntimeError(text("A helyi Stable Diffusion WebUI nem fut a 7860-as porton. Indítsd el --api kapcsolóval.",
                                "Start Stable Diffusion WebUI on port 7860 with --api.")) from exc
    return decode(result["images"][0]).resize(scan.size, Image.Resampling.LANCZOS)


def decode(encoded):
    raw = base64.b64decode(encoded.split(",")[-1], validate=True)
    with Image.open(io.BytesIO(raw)) as image:
        if image.width * image.height > 24_000_000:
            raise ValueError(text("Túl nagy válaszkép.", "Image response too large."))
        return image.convert("RGB")


def openai_edit(scan, key, *, mask=None):
    """Send just the rendered spread, never the PDF, paths or metadata. No redirects or automatic retries."""
    if not key:
        raise ValueError(text("Hiányzó OpenAI API-kulcs.", "Missing OpenAI API key."))
    size = (1536, 1024) if scan.width > scan.height else (1024, 1536)
    if 0.85 <= scan.width / scan.height <= 1.15:
        size = (1024, 1024)
    raster = ImageOps.contain(scan, size, Image.Resampling.LANCZOS)
    left, top = (size[0] - raster.width) // 2, (size[1] - raster.height) // 2
    padded = Image.new("RGB", size, "white")
    padded.paste(raster, (left, top))
    boundary = uuid.uuid4().hex
    fields = {"model": os.environ.get("OPENAI_IMAGE_MODEL", "").strip() or DEFAULT_MODEL,
              "prompt": SPINE_PROMPT if mask is not None else PROMPT,
              "size": f"{size[0]}x{size[1]}", "quality": "medium", "n": "1"}
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
             for name, value in fields.items()]

    def add_png(name, filename, image):
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                      'Content-Type: image/png\r\n\r\n'.encode(), stream.getvalue(), b"\r\n"])

    add_png("image[]", "map.png", padded)
    if mask is not None:
        # OpenAI edits transparent pixels. Keep padding fully opaque.
        alpha = Image.new("L", size, 255)
        alpha.paste(ImageOps.invert(mask.resize(raster.size, Image.Resampling.NEAREST)), (left, top))
        stencil = Image.new("RGBA", size)
        stencil.putalpha(alpha)
        add_png("mask", "mask.png", stencil)
    parts.append(f"--{boundary}--\r\n".encode())
    headers = {"Authorization": "Bearer " + key, "Content-Type": f"multipart/form-data; boundary={boundary}"}
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    result = request(http.client.HTTPSConnection("api.openai.com", context=context, timeout=300),
                     "/v1/images/edits", headers, b"".join(parts))
    image = decode(result["data"][0]["b64_json"])
    if image.size != size:
        raise ValueError(text("Az AI eltérő méretű képet adott vissza.", "Unexpected AI output size."))
    return image.crop((left, top, left + raster.width, top + raster.height)).resize(scan.size, Image.Resampling.LANCZOS)
