import base64
import logging
import mimetypes
import time
from pathlib import Path

import httpx

from app.config import settings
from app.services.langfuse_monitor import langfuse_monitor

logger = logging.getLogger(__name__)

CAPTION_PROMPT = (
    "Describe this technical diagram in one sentence, "
    "focusing on what it shows and how it relates to the manual."
)
MAX_RETRIES = 3
INITIAL_BACKOFF_SECONDS = 1.0
BACKOFF_FACTOR = 2.0


class ImageCaptionerError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ImageCaptioner:
    def __init__(self) -> None:
        self._client: httpx.Client | None = None
        self._ready: bool = False

    def connect(self) -> None:
        self._client = httpx.Client(
            base_url=settings.openrouter_base_url,
            timeout=httpx.Timeout(60.0, connect=10.0),
        )
        self._ready = True

    def disconnect(self) -> None:
        self._ready = False
        if self._client:
            self._client.close()
            self._client = None

    def _ensure_connected(self) -> httpx.Client:
        if not self._ready or self._client is None:
            raise RuntimeError("Image captioner client not connected")
        return self._client

    def caption(self, image_path: Path | str) -> str:
        path = Path(image_path)
        if not path.exists():
            raise ImageCaptionerError(f"Image file not found: {path}")
        client = self._ensure_connected()
        data_url = self._encode_image_data_url(path)
        payload = self._build_payload(data_url)
        headers = {
            "Authorization": f"Bearer {settings.openrouter_api_key}",
            "Content-Type": "application/json",
        }
        last_exc: Exception | None = None
        start = time.monotonic()
        try:
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    response = client.post(
                        "/chat/completions",
                        json=payload,
                        headers=headers,
                    )
                    if response.status_code >= 500 or response.status_code in (408, 429):
                        last_exc = ImageCaptionerError(
                            f"OpenRouter transient error {response.status_code}: {response.text[:200]}"
                        )
                        logger.warning(
                            "OpenRouter transient error on attempt %d/%d (status=%d)",
                            attempt,
                            MAX_RETRIES,
                            response.status_code,
                        )
                    else:
                        response.raise_for_status()
                        caption_text = self._extract_caption(response.json())
                        latency_ms = (time.monotonic() - start) * 1000
                        try:
                            langfuse_monitor.trace_captioning(
                                model=settings.openrouter_model_captioning,
                                image_path=str(path),
                                latency_ms=latency_ms,
                                caption=caption_text,
                            )
                        except Exception:
                            logger.warning("Langfuse captioning trace failed", exc_info=True)
                        return caption_text
                except httpx.HTTPStatusError as exc:
                    latency_ms = (time.monotonic() - start) * 1000
                    try:
                        langfuse_monitor.trace_captioning(
                            model=settings.openrouter_model_captioning,
                            image_path=str(path),
                            latency_ms=latency_ms,
                            error=str(exc),
                        )
                    except Exception:
                        logger.warning("Langfuse captioning trace failed", exc_info=True)
                    raise ImageCaptionerError(
                        f"OpenRouter permanent error {exc.response.status_code}: {exc.response.text[:200]}"
                    ) from exc
                except httpx.TransportError as exc:
                    last_exc = ImageCaptionerError(f"OpenRouter transport error: {exc}")
                    logger.warning(
                        "OpenRouter transport error on attempt %d/%d: %s",
                        attempt,
                        MAX_RETRIES,
                        exc,
                    )
                if attempt < MAX_RETRIES:
                    time.sleep(INITIAL_BACKOFF_SECONDS * (BACKOFF_FACTOR ** (attempt - 1)))
            latency_ms = (time.monotonic() - start) * 1000
            try:
                langfuse_monitor.trace_captioning(
                    model=settings.openrouter_model_captioning,
                    image_path=str(path),
                    latency_ms=latency_ms,
                    error=str(last_exc),
                )
            except Exception:
                logger.warning("Langfuse captioning trace failed", exc_info=True)
            raise ImageCaptionerError(
                f"OpenRouter captioning failed after {MAX_RETRIES} attempts: {last_exc}"
            )
        except ImageCaptionerError:
            raise

    @staticmethod
    def _encode_image_data_url(path: Path) -> str:
        mime, _ = mimetypes.guess_type(str(path))
        if mime is None:
            mime = "image/png"
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"

    @staticmethod
    def _build_payload(data_url: str) -> dict:
        return {
            "model": settings.openrouter_model_captioning,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": CAPTION_PROMPT},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                }
            ],
        }

    @staticmethod
    def _extract_caption(body: dict) -> str:
        choices = body.get("choices") or []
        if not choices:
            raise ImageCaptionerError("OpenRouter response missing 'choices'")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ImageCaptionerError("OpenRouter response missing assistant content")
        return content.strip()


image_captioner = ImageCaptioner()
