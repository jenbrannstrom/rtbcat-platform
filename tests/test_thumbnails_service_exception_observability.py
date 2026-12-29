"""Exception observability fallback tests for ThumbnailsService."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import pytest

from services.thumbnails_service import ThumbnailsService


def test_generate_thumbnail_ffmpeg_logs_warning_on_execution_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = ThumbnailsService()
    monkeypatch.setattr(service, "_get_ffmpeg_path", lambda: "ffmpeg")

    def _raise(*_args, **_kwargs):
        raise OSError("ffmpeg spawn failed")

    monkeypatch.setattr(subprocess, "run", _raise)

    with caplog.at_level(logging.WARNING):
        result = service._generate_thumbnail_ffmpeg(
            "https://example.com/video.mp4",
            Path("/tmp/example-thumb.jpg"),
            timeout=3,
        )

    assert result["success"] is False
    assert result["error_reason"].startswith("ffmpeg_exception:")
    assert "Thumbnail ffmpeg execution failed" in caplog.text


def test_extract_video_url_from_vast_logs_debug_and_uses_regex_fallback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = ThumbnailsService()
    malformed_vast = "<VAST><bad xml https://cdn.example.com/creative.mp4"

    with caplog.at_level(logging.DEBUG):
        url, parse_failed = service._extract_video_url_from_vast(malformed_vast)

    assert parse_failed is True
    assert url == "https://cdn.example.com/creative.mp4"
    assert "falling back to regex scan" in caplog.text.lower()


@pytest.mark.asyncio
async def test_get_retry_count_logs_warning_and_defaults_zero_on_bad_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _Repo:
        async def get_thumbnail_status(self, creative_id: str):
            del creative_id
            return {"retry_count": "not-a-number"}

    service = ThumbnailsService(repo=_Repo())
    with caplog.at_level(logging.WARNING):
        retry_count = await service._get_retry_count("creative-1")

    assert retry_count == 0
    assert "Invalid thumbnail retry_count encountered" in caplog.text


@pytest.mark.asyncio
async def test_thumbnail_uses_inline_mp4_before_ad_tag(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    repo = AsyncMock()
    repo.get_creative_by_id.return_value = {
        "format": "VIDEO",
        "raw_data": {"video": {
            "videoUrl": "https://example.com/vast",
            "vastXml": """<VAST xmlns="urn:vast">
                <MediaFile type="application/javascript">https://example.com/script</MediaFile>
                <MediaFile type="video/mp4"><![CDATA[https://example.com/a.mp4?x=1&y=2]]></MediaFile>
            </VAST>""",
        }},
    }
    service = ThumbnailsService(repo)
    service._thumbnails_dir = Path(".")
    monkeypatch.setattr(service, "check_ffmpeg", lambda: True)
    safe = Mock(return_value=True)
    monkeypatch.setattr("services.thumbnails_service.is_safe_public_http_url", safe)
    generate = Mock(return_value={"success": True})
    monkeypatch.setattr(service, "_render_video", generate)
    result = await service.generate_thumbnail("creative")
    safe.assert_called_once_with("https://example.com/a.mp4?x=1&y=2")
    generate.assert_called_once_with("https://example.com/a.mp4?x=1&y=2", Path("creative.jpg"))
    assert result.status == "success"


def test_remote_vast_only_fetches_media_and_cleans_up(monkeypatch):
    from unittest.mock import Mock
    from services.url_safety import PublicHTTPResponse

    service = ThumbnailsService()
    tag = "https://example.com/vast"
    video = "https://cdn.example.com/video.mp4"
    xml = f"<VAST><Impression>https://example.com/log</Impression><MediaFile>{video}</MediaFile></VAST>"
    fetch = Mock(side_effect=[
        PublicHTTPResponse(200, xml.encode(), {}, tag),
        PublicHTTPResponse(200, b"video data", {}, video),
    ])
    monkeypatch.setattr("services.thumbnails_service.request_public_http_url", fetch)
    paths = []

    def decode(path, output):
        paths.append(Path(path))
        assert paths[0].read_bytes() == b"video data"
        return {"success": True}

    monkeypatch.setattr(service, "_generate_thumbnail_ffmpeg", decode)
    assert service._render_video(tag, Path("preview.jpg"))["success"]
    assert [call.args[0] for call in fetch.call_args_list] == [tag, video]
    assert not paths[0].exists()


def test_remote_vast_rejects_unsafe_media(monkeypatch):
    from unittest.mock import Mock
    from services.url_safety import PublicHTTPResponse, UnsafePublicURL

    tag = "https://example.com/vast"
    xml = b"<VAST><MediaFile>http://localhost/video.mp4</MediaFile></VAST>"
    fetch = Mock(side_effect=[PublicHTTPResponse(200, xml, {}, tag), UnsafePublicURL()])
    monkeypatch.setattr("services.thumbnails_service.request_public_http_url", fetch)
    assert ThumbnailsService()._render_video(tag, Path("preview.jpg"))["error_reason"] == "unsafe_video_url"
