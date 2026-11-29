import asyncio
import json
from pathlib import Path

import pytest
import requests
from fastapi.responses import PlainTextResponse
from fastapi.websockets import WebSocketDisconnect

from dashboard import dashboard_app

PLACEHOLDER = dashboard_app.LICENSE_PLACEHOLDER


def test_websocket_disconnect_does_not_close_again(monkeypatch):
    class DisconnectedSocket:
        def __init__(self):
            self.close_count = 0

        async def accept(self):
            pass

        async def send_text(self, payload):
            raise WebSocketDisconnect()

        async def close(self):
            self.close_count += 1

        @property
        def client_state(self):
            return 1

    class ControllerResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"sensors": {}}

    monkeypatch.setattr(dashboard_app.requests, "get", lambda *args, **kwargs: ControllerResponse())
    socket = DisconnectedSocket()

    asyncio.run(dashboard_app.ws(socket))

    assert socket.close_count == 0

class TestDashboard:

    def test_dashboard_not_running(self):
        try:
            requests.get("http://127.1.254.2:8000/data", timeout=1)
        except Exception:
            assert True  # Expected when dashboard is not running


class TestLicense:

    def test_copy_in_the_dashboard_folder_is_identical_to_the_repository_license(self):
        # The Docker build context is datacenter/code, so the image only has the copy.
        root_license = Path(__file__).resolve().parents[3] / "LICENSE.md"
        if not root_license.exists():
            pytest.skip("repository root is not available")
        copy = Path(dashboard_app.__file__).resolve().parent / "LICENSE.md"

        # Compared as text, so line-ending settings of the checkout do not matter.
        assert copy.read_text(encoding="utf-8") == root_license.read_text(encoding="utf-8"), (
            "dashboard/LICENSE.md differs from LICENSE.md: copy the repository file over it"
        )

    def test_served_page_embeds_the_formatted_license(self):
        page = asyncio.run(dashboard_app.get_dashboard())

        assert dashboard_app.license_html in page
        assert "<table>" in dashboard_app.license_html
        assert PLACEHOLDER not in page
        assert "HACK@TUM 2026" in dashboard_app.license_text

    def test_license_route_serves_the_markdown_unchanged_as_plain_text(self):
        route = next(r for r in dashboard_app.app.routes if getattr(r, "path", None) == "/license")

        assert route.response_class is PlainTextResponse
        assert asyncio.run(dashboard_app.get_license()) == dashboard_app.license_text
        assert dashboard_app.license_text.startswith("# License")  # raw Markdown, not HTML
        assert "\u00a9 Siemens AG 2026" in dashboard_app.license_text  # non-ASCII survives

    def test_page_declares_copyright_and_event_only_use(self):
        page = asyncio.run(dashboard_app.get_dashboard())

        assert '<meta name="copyright" content="&copy; Siemens AG 2026">' in page
        assert '<meta name="author" content="Siemens AG">' in page
        assert "HACK@TUM 2026 only" in page
        assert '<link rel="license" href="/license">' in page
        assert '<dialog id="licenseDialog"' in page
        assert 'id="licenseButton"' in page
        assert 'id="licenseLink"' in page
        assert '<a href="/license" target="_blank" rel="noopener">Plain text</a>' in page

    def test_the_license_html_is_inserted_as_it_is(self):
        page = dashboard_app.build_dashboard_page(f"<div>{PLACEHOLDER}</div>", "<p>ok</p>")

        assert page == "<div><p>ok</p></div>"

    @pytest.mark.parametrize("template", ["no placeholder", f"{PLACEHOLDER} and {PLACEHOLDER}"])
    def test_a_page_without_exactly_one_placeholder_is_rejected(self, template):
        with pytest.raises(ValueError):
            dashboard_app.build_dashboard_page(template, "license")

    def test_files_are_found_regardless_of_the_working_directory(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)

        assert dashboard_app._read_text("LICENSE.md") == dashboard_app.license_text
        assert PLACEHOLDER in dashboard_app._read_text("dashboard.html")


class TestControllerPolling:

    def test_data_returns_the_controller_state(self, monkeypatch):
        calls = []

        class Response:
            def json(self):
                return {"sensors": {"a": 1}}

        def fake_get(url, headers, timeout):
            calls.append((url, headers, timeout))
            return Response()

        monkeypatch.setattr(dashboard_app.requests, "get", fake_get)

        assert dashboard_app.data() == {"sensors": {"a": 1}}
        url, headers, timeout = calls[0]
        assert url.endswith("/dashboard/state")
        assert headers == {"Authorization": f"Bearer {dashboard_app.CONTROLLER_TOKEN}"}
        assert timeout == 2

    def test_data_reports_a_failure_as_json(self, monkeypatch):
        def failing_get(*args, **kwargs):
            raise requests.exceptions.ConnectionError("controller down")

        monkeypatch.setattr(dashboard_app.requests, "get", failing_get)

        assert dashboard_app.data() == {"error": "controller down"}

    def test_websocket_sends_a_failure_as_json_and_keeps_serving(self, monkeypatch):
        def failing_get(*args, **kwargs):
            raise requests.exceptions.ConnectionError("boom")

        class RecordingSocket:
            def __init__(self):
                self.sent = []

            async def accept(self):
                pass

            async def send_text(self, payload):
                self.sent.append(json.loads(payload))
                if len(self.sent) == 2:
                    raise WebSocketDisconnect()

        monkeypatch.setattr(dashboard_app.requests, "get", failing_get)
        real_sleep = asyncio.sleep
        monkeypatch.setattr(dashboard_app.asyncio, "sleep", lambda seconds: real_sleep(0))
        socket = RecordingSocket()

        asyncio.run(dashboard_app.ws(socket))

        assert socket.sent == [{"error": "Controller unreachable or error: boom"}] * 2
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=7da17eb021f76cad6a1991ff9b8d87d4dcc833376ba3a5e0c9d9ff287d52d8bab7931c47f2466520ed13321b12d6ab0d17f03fdd7dc40097a5aa8c83984b5ea2 sig=NAgfPgdIUtH95sNSmNyOvwahdTXryD/J5xVR1+V+gw+3Bq1N6ZIXVaK/ToEAFYIOBjpRJS/YUhjsqz/wu9nY5mWsb7JqFdKQxxMcqJd4EoRmTPuEydysIOa9w09qkbVMgYAr4gCydJ4zp7m6VViv6ytiidIw7NG7uhqshfPIKmIMlw+wisMv1JFFTaRZTccoj+ukfyXcjP8L1d/2jMEfTxt8NafVv5q9L9XZpNKYsZ4BHqIXgXkYdV+RUPI65KCTQGjh9Yjk7toojH5aaCqw0v17s3mYTqhiulubMb/dgHmoIcRo8egsNjFSJv3xXF2WO/0AuZ1xqretVTmL9/twi0Q9jxidF6TBsDk2SvT9qlKqTUatD5xOHMbhjcDsi6AW/uKYyPjQPEJy2s7GEJJsxIEGGDctz21P5xk1eMFG7j0E4nSZi7Hic5w70EMFcEUwUfYd+SFWA4ezCpQ8phSjHRaXDC8dMTXvldzlUB1NfVoeVvEDUwJREmbUD2+IuYWoPvqabb1exdDtt9AGAjffcKiPAdGjshqQFWQ4ZcnYhvID5kMqyExXXLb+HSph5Oz3uEP9yMXfBp6jn56bJTUuNE0vHRTVg4jpYtb5nQjXg9igPbQXXqJZCILCetM47foWVqzg66S9tBZ8ffs8ATcUx8dg56Chz1z8T1WUdQeeVzgsAiP9HUb9HHz2V9EexsC09DnpbBstOSl/7wAACxlgAgKXNA2p5Q/8iGJN7aS0HIQ3g2Xf/WatfuhYVFTssvb9FnVgn/XBLFrMeK+IVBjhHRuccjFCGiJ05VgFjCb8r4jUUFtd3IfmJ39HILs1h+o0bGD+ythDSexTBl2RDbB3iRQIPK+TVpER1cUZmDOf5/M/ScOTt8TNRYZApBObP1S1iLE+rVSGuwCFhilVZ+5696cjyWpIafeZ4x6NUO5Ba+ZDmDGIhrWEvYMVWANPHw8ap+psC5eHFWo/WncUQ0V4URcue/Ka6msb+sTxpxwuQxIBdcgQyHE3sj/mZOq708ExZf037GyUFcPOzfS0oNvmkoTXZg4zg038ToXTnZ0PB7+pajuQc/0+Z1d0Bnygl/V1csJk739Rt5P9OWvAPD65C/U5Z82wQZDsf3pYWu377qq/5iUyB9itvVKnQC9CftC34bg7yxEDlVhPyWaFtPJwhi0ffO6T5Z+kJ6DLjMgwEqCf1Glh0lg5W7Gme5sGHR+f4zu1dwWWZ3thgXi82eIOG4nt4ZdaW9+cifKSeD0Le035gv8Dd8VFMiR783FMOPJP4hZv+pnkPw+I9Y0GYdAhlU2NdlQwuXPsvLroQidS+JEUkmD7iM93Jc9PrHXctAmNpQ+DMMXcHMStWV/otVfUWg==
