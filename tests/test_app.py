import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app import DownloadError, app, run_process


YOUTUBE_URL = "https://www.youtube.com/shorts/abcdefghijk"
YOUTUBE_WATCH_URL = "https://www.youtube.com/watch?v=abcdefghijk"
TIKTOK_URL = "https://www.tiktok.com/@example/video/1234567890123456789"


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_health(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.json, dict)

    def test_share_prefills_the_chosen_url_without_starting_a_download(self):
        with patch("app.run_download") as download:
            response = self.client.post("/share", data={"url": YOUTUBE_URL, "text": TIKTOK_URL})
            download.assert_not_called()
        location = urlsplit(response.headers["Location"])
        self.assertEqual(response.status_code, 303)
        self.assertEqual(location.path, "/")
        self.assertEqual(location.query, "")
        self.assertEqual(parse_qs(location.fragment), {"share": [YOUTUBE_URL]})
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_rejects_invalid_request_before_starting_downloader(self):
        cases = [
            None,
            ["video"],
            {"url": 123, "format": "mp4"},
            {"url": "https://example.com/video", "format": "mp4"},
            {"url": YOUTUBE_URL, "format": "m4a"},
            {"url": YOUTUBE_URL, "format": []},
        ]
        with patch("app.run_download") as download:
            for payload in cases:
                with self.subTest(payload=payload):
                    response = self.client.post("/api/download", json=payload)
                    self.assertIn(response.status_code, (400, 415))
                    self.assertIsInstance(response.json["error"], str)
            download.assert_not_called()

    def test_downloads_attachment_and_removes_temporary_media_after_close(self):
        cases = [
            (YOUTUBE_URL, YOUTUBE_WATCH_URL, "mp4", "video/mp4"),
            (TIKTOK_URL, TIKTOK_URL, "mp3", "audio/mpeg"),
        ]
        for url, expected_link, output_format, content_type in cases:
            with self.subTest(output_format=output_format):
                filename = f"media.{output_format}"
                seen = {}

                def stage_media(link, media_format, directory):
                    self.assertEqual(link, expected_link)
                    self.assertEqual(media_format, output_format)
                    media = directory / filename
                    media.write_bytes(b"test clip")
                    seen["directory"] = directory
                    return media

                with patch("app.run_download", side_effect=stage_media) as download:
                    response = self.client.post(
                        "/api/download",
                        json={"url": url, "format": output_format},
                    )
                    try:
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.mimetype, content_type)
                        attachment = response.headers["Content-Disposition"]
                        self.assertTrue(attachment.startswith("attachment;"))
                        self.assertIn(f".{output_format}", attachment)
                        self.assertEqual(response.data, b"test clip")
                        download.assert_called_once()
                    finally:
                        response.close()
                self.assertFalse(seen["directory"].exists())

    def test_download_failure_returns_json_and_removes_partial_media(self):
        seen = {}

        def fail_download(url, output_format, directory):
            (directory / "media.part").write_bytes(b"partial media")
            seen["directory"] = directory
            raise DownloadError("This clip is unavailable.", 502)

        with patch("app.run_download", side_effect=fail_download):
            response = self.client.post(
                "/api/download",
                json={"url": YOUTUBE_URL, "format": "mp4"},
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json, {"error": "This clip is unavailable."})
        self.assertFalse(seen["directory"].exists())

    def test_downloader_process_enforces_deadline(self):
        with TemporaryDirectory() as directory:
            with self.assertRaises(DownloadError) as failure:
                run_process(
                    [sys.executable, "-c", "from time import sleep; sleep(3)"],
                    Path(directory),
                    monotonic() + 0.2,
                )
        self.assertEqual(failure.exception.status, 504)


if __name__ == "__main__":
    unittest.main()
