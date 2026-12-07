"""Read catalog text from a file the business uploaded. No shop account is contacted."""

import base64
import io

import httpx

from app.config import get_settings
from app.core.errors import AppError


def pdf_text(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise AppError("pdf_not_extracted", "PDF reading is not installed.", 400) from exc
    try:
        reader = PdfReader(stream=io.BytesIO(raw))
        parts = [(page.extract_text() or "") for page in reader.pages[:20]]
    except Exception as exc:
        raise AppError("pdf_not_extracted", "This PDF has no readable text. Export it as CSV or paste the text.", 400) from exc
    return "\n".join(part.strip() for part in parts if part.strip())[:8000]


def image_text(raw: bytes) -> str:
    settings = get_settings()
    if not settings.openai_api_key:
        raise AppError(
            "image_needs_model",
            "A photo can be read only after OPENAI_API_KEY is set. Paste the caption or import a CSV.",
            400,
        )
    kind = "image/jpeg" if raw.startswith(b"\xff\xd8") else "image/png"
    encoded = base64.b64encode(raw).decode("ascii")
    try:
        response = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json={
                "model": settings.openai_model,
                "temperature": 0,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Transcribe product text that is visible in the image. "
                            "Do not guess a name, price, or stock count that is not written. "
                            "Return plain text only."
                        ),
                    },
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Read the catalog text in this image."},
                            {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{encoded}"}},
                        ],
                    },
                ],
            },
            timeout=40,
        )
    except httpx.HTTPError as exc:
        raise AppError("image_not_read", "The photo could not be read.", 503) from exc
    if response.status_code >= 400:
        raise AppError("image_not_read", "The photo reader rejected the image.", 503)
    try:
        text = str(response.json()["choices"][0]["message"]["content"]).strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise AppError("image_not_read", "The photo reader returned nothing usable.", 502) from exc
    if not text:
        raise AppError("image_not_read", "No product text was visible in that photo.", 400)
    return text[:8000]
