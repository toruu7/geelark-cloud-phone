#!/usr/bin/env python3
"""Unit tests for scripts/gl_captcha.py (classify_gate read-only visual gate classifier via OpenRouter/Venice)."""

import base64
import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

from PIL import Image

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT_DIR = os.path.join(ROOT, "scripts")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

FIXTURES = os.path.join(ROOT, "tests", "fixtures")


def _load_fixture(name):
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


class _FakeHTTPResponse:
    def __init__(self, body_bytes, status=200):
        self._body = body_bytes
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _completion_response(content_text):
    payload = {"choices": [{"message": {"role": "assistant", "content": content_text}}]}
    return _FakeHTTPResponse(json.dumps(payload).encode("utf-8"))


class TestClassifyGate(unittest.TestCase):
    def _import_module(self):
        import gl_captcha
        return gl_captcha

    def _extract_request_details(self, req):
        headers = {k.lower(): v for k, v in req.header_items()}
        body = json.loads(req.data.decode("utf-8"))
        user_msg = next(m for m in body["messages"] if m["role"] == "user")
        img_part = next(p for p in user_msg["content"] if p.get("type") == "image_url")
        data_url = img_part["image_url"]["url"]
        return req.full_url, req.get_method(), headers, body, data_url

    def test_classify_gate_returns_image_for_captcha_grid(self):
        gl_captcha = self._import_module()
        png = _load_fixture("captcha_grid.png")
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["req"] = req
            return _completion_response("image")

        env = {"OPENROUTER_API_KEY": "sk-or-v1-test", "OPENROUTER_VISION_MODEL": "cognitivecomputations/dolphin-mistral-24b-venice-edition", "VENICE_API_KEY": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                verdict = gl_captcha.classify_gate(png)

        self.assertEqual(verdict, "image")
        url, method, headers, body, data_url = self._extract_request_details(captured["req"])
        self.assertEqual(url, "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(method, "POST")
        self.assertEqual(headers.get("authorization"), "Bearer sk-or-v1-test")
        self.assertEqual(body.get("model"), "cognitivecomputations/dolphin-mistral-24b-venice-edition")
        self.assertEqual(body.get("provider", {}).get("order"), ["Venice"])
        self.assertTrue(data_url.startswith("data:image/png;base64,"))
        raw_decoded = base64.b64decode(data_url.split(",", 1)[1])
        with Image.open(io.BytesIO(raw_decoded)) as im:
            self.assertEqual(im.format, "PNG")

    def test_classify_gate_returns_pass_for_clean_watch_page(self):
        gl_captcha = self._import_module()
        png = _load_fixture("watch_clean.png")

        env = {"OPENROUTER_API_KEY": "sk-or-v1-test", "OPENROUTER_VISION_MODEL": "cognitivecomputations/dolphin-mistral-24b-venice-edition", "VENICE_API_KEY": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch("urllib.request.urlopen", return_value=_completion_response("pass\n")):
                verdict = gl_captcha.classify_gate(png)

        self.assertEqual(verdict, "pass")

        # Confirm 'checkbox' token and direct Venice fallback remain supported
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "VENICE_API_KEY": "vn-direct", "VENICE_VISION_MODEL": "qwen-2.5-vl"}, clear=False):
            with mock.patch("urllib.request.urlopen", return_value=_completion_response("checkbox")):
                self.assertEqual(gl_captcha.classify_gate(png), "checkbox")

    def test_classify_gate_returns_hard_for_arkose_and_errors(self):
        gl_captcha = self._import_module()
        png = _load_fixture("arkose.png")

        env = {"OPENROUTER_API_KEY": "sk-or-v1-test", "OPENROUTER_VISION_MODEL": "cognitivecomputations/dolphin-mistral-24b-venice-edition", "VENICE_API_KEY": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch("urllib.request.urlopen", return_value=_completion_response("hard")):
                self.assertEqual(gl_captcha.classify_gate(png), "hard")

            http_err = urllib.error.HTTPError(
                "https://openrouter.ai/api/v1/chat/completions", 502, "Bad Gateway", {}, io.BytesIO(b"error")
            )
            with mock.patch("urllib.request.urlopen", side_effect=http_err):
                self.assertEqual(gl_captcha.classify_gate(png), "hard")

            with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(b"not-json")):
                self.assertEqual(gl_captcha.classify_gate(png), "hard")

            with mock.patch("urllib.request.urlopen", return_value=_completion_response("maybe_later")):
                self.assertEqual(gl_captcha.classify_gate(png), "hard")

            self.assertEqual(gl_captcha.classify_gate(b"not-a-png"), "hard")

        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "VENICE_API_KEY": ""}, clear=False):
            self.assertEqual(gl_captcha.classify_gate(png), "hard")

    def test_visual_gate_detector_stops_trial_signup_with_zero_taps_on_unlabeled_iframe(self):
        import tempfile
        import gl_adb
        import gl_bulk
        from tests.test_bulk import FakeAdb, FakeSheet

        grid_png = _load_fixture("captcha_grid.png")
        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        fake.png = grid_png
        fake.ui_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="" content-desc="" class="android.webkit.WebView" clickable="true" bounds="[0,160][720,1344]"/>'
            '</hierarchy>'
        )

        with tempfile.TemporaryDirectory() as tmp:
            sheet = FakeSheet()
            with mock.patch.object(gl_adb, "list_devices", side_effect=fake.list_devices), \
                 mock.patch.object(gl_adb, "get_state", side_effect=fake.get_state), \
                 mock.patch.object(gl_adb, "run_adb", side_effect=fake.run_adb), \
                 mock.patch.object(gl_adb, "run_adb_bytes", return_value={"returncode": 0, "stdout": grid_png, "stderr": ""}), \
                 mock.patch("gl_captcha.classify_gate", return_value="image"), \
                 mock.patch("time.sleep", return_value=None):
                res = gl_bulk.run_bulk(
                    tasks=[{
                        "task_id": "vg1",
                        "device": "A",
                        "action": "trial-signup",
                        "params": {
                            "offer_url": "https://example.com/signup",
                            "email": "qa@example.com",
                            "mail_password": "Pw!123",
                            "visual_gate_check": True,
                        },
                    }],
                    client=sheet,
                    log_dir=tmp,
                    retries=2,
                )

        self.assertEqual((res["total"], res["failed"]), (1, 1))
        rep = sheet.reports[0]
        self.assertEqual(rep["attempts"], 1)
        out = json.loads(rep["output"])
        self.assertEqual(out["blocker"], "human_verification_gate")
        self.assertEqual(out["gate_class"], "image")
        self.assertEqual([c for _, c in fake.calls if c[:3] == ["shell", "input", "tap"]], [])


if __name__ == "__main__":
    unittest.main()
