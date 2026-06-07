import base64
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from app.config import settings
from app.services import image_captioner as captioner_module
from app.services.image_captioner import (
    CAPTION_PROMPT,
    ImageCaptioner,
    ImageCaptionerError,
    image_captioner,
)


@pytest.fixture
def connected_captioner():
    image_captioner.connect()
    yield image_captioner
    image_captioner.disconnect()


def _ok_response(content: str = "A wiring diagram showing the main circuit board layout.") -> MagicMock:
    response = MagicMock(spec=httpx.Response)
    response.status_code = 200
    response.json.return_value = {
        "choices": [{"message": {"role": "assistant", "content": content}}]
    }
    response.text = ""
    response.raise_for_status = MagicMock()
    return response


def _status_response(status: int, body_text: str = "err") -> MagicMock:
    response = MagicMock(spec=httpx.Response)
    response.status_code = status
    response.text = body_text
    request = MagicMock(spec=httpx.Request)

    def _raise():
        raise httpx.HTTPStatusError(
            f"status {status}", request=request, response=response
        )

    response.raise_for_status = _raise
    return response


class TestEncodeImageDataUrl:
    def test_png_returns_data_url(self, tmp_image_path: Path):
        url = ImageCaptioner._encode_image_data_url(tmp_image_path)
        assert url.startswith("data:image/png;base64,")
        b64 = url.split(",", 1)[1]
        assert base64.b64decode(b64) == tmp_image_path.read_bytes()

    def test_jpeg_uses_jpeg_mime(self, tmp_path: Path, tiny_png_bytes: bytes):
        jpeg_path = tmp_path / "foo.jpg"
        jpeg_path.write_bytes(tiny_png_bytes)
        url = ImageCaptioner._encode_image_data_url(jpeg_path)
        assert url.startswith("data:image/jpeg;base64,")

    def test_unknown_extension_falls_back_to_png(self, tmp_path: Path, tiny_png_bytes: bytes):
        unknown_path = tmp_path / "foo.unknownext"
        unknown_path.write_bytes(tiny_png_bytes)
        url = ImageCaptioner._encode_image_data_url(unknown_path)
        assert url.startswith("data:image/png;base64,")


class TestBuildPayload:
    def test_payload_has_model_and_messages(self):
        payload = ImageCaptioner._build_payload("data:image/png;base64,XXXX")
        assert payload["model"] == settings.openrouter_model_captioning
        assert isinstance(payload["messages"], list)
        assert len(payload["messages"]) == 1
        msg = payload["messages"][0]
        assert msg["role"] == "user"
        assert isinstance(msg["content"], list)
        assert msg["content"][0] == {"type": "text", "text": CAPTION_PROMPT}
        assert msg["content"][1] == {
            "type": "image_url",
            "image_url": {"url": "data:image/png;base64,XXXX"},
        }


class TestExtractCaption:
    def test_extracts_assistant_content(self):
        body = {"choices": [{"message": {"content": "A diagram of a router."}}]}
        assert ImageCaptioner._extract_caption(body) == "A diagram of a router."

    def test_strips_whitespace(self):
        body = {"choices": [{"message": {"content": "  trimmed  \n"}}]}
        assert ImageCaptioner._extract_caption(body) == "trimmed"

    def test_raises_on_missing_choices(self):
        with pytest.raises(ImageCaptionerError, match="missing 'choices'"):
            ImageCaptioner._extract_caption({})

    def test_raises_on_empty_choices(self):
        with pytest.raises(ImageCaptionerError, match="missing 'choices'"):
            ImageCaptioner._extract_caption({"choices": []})

    def test_raises_on_empty_content(self):
        body = {"choices": [{"message": {"content": "   "}}]}
        with pytest.raises(ImageCaptionerError, match="missing assistant content"):
            ImageCaptioner._extract_caption(body)

    def test_raises_on_non_string_content(self):
        body = {"choices": [{"message": {"content": ["list", "not", "str"]}}]}
        with pytest.raises(ImageCaptionerError, match="missing assistant content"):
            ImageCaptioner._extract_caption(body)


class TestCaptionRetries:
    def test_retries_3_times_on_5xx(
        self, monkeypatch, connected_captioner, tmp_image_path, mock_httpx_post
    ):
        monkeypatch.setattr(captioner_module.time, "sleep", lambda _seconds: None)
        mock_httpx_post["queue"](_status_response(503, "service unavailable"))
        mock_httpx_post["queue"](_status_response(502, "bad gateway"))
        mock_httpx_post["queue"](_ok_response("Caption text."))

        result = connected_captioner.caption(tmp_image_path)

        assert result == "Caption text."
        assert len(mock_httpx_post["calls"]) == 3

    def test_raises_after_max_retries(
        self, monkeypatch, connected_captioner, tmp_image_path, mock_httpx_post
    ):
        monkeypatch.setattr(captioner_module.time, "sleep", lambda _seconds: None)
        for _ in range(4):
            mock_httpx_post["queue"](_status_response(503, "down"))

        with pytest.raises(ImageCaptionerError, match="failed after 3 attempts"):
            connected_captioner.caption(tmp_image_path)

        assert len(mock_httpx_post["calls"]) == 3

    def test_raises_immediately_on_4xx(
        self, monkeypatch, connected_captioner, tmp_image_path, mock_httpx_post
    ):
        monkeypatch.setattr(captioner_module.time, "sleep", lambda _seconds: None)
        mock_httpx_post["queue"](_status_response(400, "bad request"))

        with pytest.raises(ImageCaptionerError, match="permanent error 400"):
            connected_captioner.caption(tmp_image_path)

        assert len(mock_httpx_post["calls"]) == 1

    def test_retries_on_transport_error(
        self, monkeypatch, connected_captioner, tmp_image_path, mock_httpx_post
    ):
        monkeypatch.setattr(captioner_module.time, "sleep", lambda _seconds: None)
        mock_httpx_post["queue"](httpx.ConnectError("conn refused"))
        mock_httpx_post["queue"](httpx.ConnectError("conn refused again"))
        mock_httpx_post["queue"](_ok_response("Recovered."))

        result = connected_captioner.caption(tmp_image_path)

        assert result == "Recovered."
        assert len(mock_httpx_post["calls"]) == 3

    def test_retries_on_429(
        self, monkeypatch, connected_captioner, tmp_image_path, mock_httpx_post
    ):
        monkeypatch.setattr(captioner_module.time, "sleep", lambda _seconds: None)
        mock_httpx_post["queue"](_status_response(429, "rate limited"))
        mock_httpx_post["queue"](_ok_response("After backoff."))

        result = connected_captioner.caption(tmp_image_path)

        assert result == "After backoff."
        assert len(mock_httpx_post["calls"]) == 2


class TestCaptionConnectivity:
    def test_raises_when_not_connected(self, tmp_image_path: Path):
        fresh = ImageCaptioner()
        with pytest.raises(RuntimeError, match="not connected"):
            fresh.caption(tmp_image_path)

    def test_raises_on_missing_file(self, connected_captioner, tmp_path: Path):
        missing = tmp_path / "does_not_exist.png"
        with pytest.raises(ImageCaptionerError, match="Image file not found"):
            connected_captioner.caption(missing)


class TestCaptionRequestShape:
    def test_authorization_header_uses_api_key(
        self, monkeypatch, connected_captioner, tmp_image_path, mock_httpx_post
    ):
        monkeypatch.setattr(settings, "openrouter_api_key", "sk-test-123")
        mock_httpx_post["queue"](_ok_response("ok"))

        connected_captioner.caption(tmp_image_path)

        assert mock_httpx_post["calls"][0]["headers"]["Authorization"] == "Bearer sk-test-123"

    def test_posts_to_chat_completions(
        self, connected_captioner, tmp_image_path, mock_httpx_post
    ):
        mock_httpx_post["queue"](_ok_response("ok"))

        connected_captioner.caption(tmp_image_path)

        assert mock_httpx_post["calls"][0]["url"] == "/chat/completions"

    def test_payload_contains_data_url(
        self, connected_captioner, tmp_image_path, mock_httpx_post
    ):
        mock_httpx_post["queue"](_ok_response("ok"))

        connected_captioner.caption(tmp_image_path)

        payload = mock_httpx_post["calls"][0]["json"]
        image_block = payload["messages"][0]["content"][1]
        assert image_block["type"] == "image_url"
        assert image_block["image_url"]["url"].startswith("data:image/png;base64,")


class TestConnectDisconnect:
    def test_connect_creates_client(self):
        captioner = ImageCaptioner()
        captioner.connect()
        try:
            assert captioner._ready is True
            assert captioner._client is not None
        finally:
            captioner.disconnect()

    def test_disconnect_clears_client(self):
        captioner = ImageCaptioner()
        captioner.connect()
        captioner.disconnect()
        assert captioner._ready is False
        assert captioner._client is None

    def test_disconnect_when_not_connected_is_safe(self):
        captioner = ImageCaptioner()
        captioner.disconnect()
        assert captioner._ready is False
