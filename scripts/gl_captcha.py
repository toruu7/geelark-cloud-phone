"""Read-only visual gate classifier for screenshots (pass | image | checkbox | hard).

Routes via OpenRouter (`https://openrouter.ai/api/v1/chat/completions` pinned to the Venice provider by default)
when `OPENROUTER_API_KEY` is configured (or when `VENICE_API_KEY` is an `sk-or-*` OpenRouter key), with direct
`https://api.venice.ai/api/v1/chat/completions` support when a direct `VENICE_API_KEY` is used.

Safety boundary:
- Detection/classification only (for stopping automation and Handoff triage).
- Never solves, clicks, computes, or bypasses any CAPTCHA or anti-bot challenge.
"""

import base64
import io
import json
import os
import re
import urllib.error
import urllib.request

try:
    import gl_base
    _PIL_IMAGE = gl_base.Image
except ImportError:
    _PIL_IMAGE = None

if _PIL_IMAGE is None:
    try:
        from PIL import Image as _PIL_IMAGE
    except ImportError:
        _PIL_IMAGE = None

OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
VENICE_CHAT_URL = "https://api.venice.ai/api/v1/chat/completions"
DEFAULT_OPENROUTER_VENICE_MODEL = "cognitivecomputations/dolphin-mistral-24b-venice-edition"
VALID_LABELS = ("pass", "image", "checkbox", "hard")

_DEFAULT_ENV_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "dashboard", ".env"))

_SYSTEM_PROMPT = (
    "Classify whether the screenshot shows a CAPTCHA or anti-bot verification gate. "
    "Reply with ONLY one lowercase word from: pass, image, checkbox, hard. "
    "pass = normal app or web screen with no CAPTCHA or human-verification gate; "
    "checkbox = single human-verification checkbox prompt with no puzzle grid open; "
    "image = image selection grid, slider, or distorted-text CAPTCHA; "
    "hard = Arkose Labs / FunCaptcha, 3D/rotation challenge, or full-page block."
)


def _read_dotenv_fallback() -> dict:
    out = {}
    if os.path.isfile(_DEFAULT_ENV_PATH):
        try:
            with open(_DEFAULT_ENV_PATH, encoding="utf-8") as f:
                for line in f:
                    s = line.strip()
                    if s and not s.startswith("#") and "=" in s:
                        k, _, v = s.partition("=")
                        out[k.strip()] = v.strip().strip('"').strip("'")
        except OSError:
            pass
    return out


def _resolve_endpoint_config():
    has_explicit_env = ("OPENROUTER_API_KEY" in os.environ) or ("VENICE_API_KEY" in os.environ)
    dotenv = {} if has_explicit_env else _read_dotenv_fallback()

    or_key = (os.environ.get("OPENROUTER_API_KEY") if "OPENROUTER_API_KEY" in os.environ else dotenv.get("OPENROUTER_API_KEY", "")) or ""
    vn_key = (os.environ.get("VENICE_API_KEY") if "VENICE_API_KEY" in os.environ else dotenv.get("VENICE_API_KEY", "")) or ""
    or_key, vn_key = or_key.strip(), vn_key.strip()

    or_model = (os.environ.get("OPENROUTER_VISION_MODEL") if "OPENROUTER_VISION_MODEL" in os.environ else dotenv.get("OPENROUTER_VISION_MODEL", "")) or ""
    vn_model = (os.environ.get("VENICE_VISION_MODEL") if "VENICE_VISION_MODEL" in os.environ else dotenv.get("VENICE_VISION_MODEL", "")) or ""
    or_model, vn_model = or_model.strip(), vn_model.strip()

    if or_key or vn_key.startswith("sk-or-"):
        key = or_key or vn_key
        model = or_model or vn_model or DEFAULT_OPENROUTER_VENICE_MODEL
        return OPENROUTER_CHAT_URL, key, model, True

    if vn_key and vn_model:
        return VENICE_CHAT_URL, vn_key, vn_model, False

    return "", "", "", False


def _normalize_png(png: bytes) -> bytes:
    if not isinstance(png, (bytes, bytearray)) or not png or _PIL_IMAGE is None:
        raise ValueError("invalid png input or Pillow unavailable")
    with _PIL_IMAGE.open(io.BytesIO(png)) as src:
        src.load()
        img = src.convert("RGB")
    try:
        if img.height > 800:
            ratio = 800 / img.height
            new_w = max(1, int(img.width * ratio))
            resized = img.resize((new_w, 800), _PIL_IMAGE.Resampling.LANCZOS)
            img.close()
            img = resized
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    finally:
        img.close()


def _parse_verdict(raw_body: bytes) -> str:
    data = json.loads(raw_body.decode("utf-8"))
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return "hard"
    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, list):
        content = " ".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    if not isinstance(content, str):
        return "hard"
    cleaned = content.strip().lower().strip(".'\"` \t\r\n")
    if cleaned in VALID_LABELS:
        return cleaned
    matches = set(re.findall(r"\b(pass|image|checkbox|hard)\b", cleaned))
    if len(matches) == 1:
        return next(iter(matches))
    return "hard"


def classify_gate(png: bytes) -> str:
    """Classify a PNG screenshot into one of: 'pass', 'image', 'checkbox', or 'hard'."""
    try:
        url, api_key, model, is_openrouter = _resolve_endpoint_config()
        if not url or not api_key or not model:
            return "hard"

        norm_png = _normalize_png(png)
        b64 = base64.b64encode(norm_png).decode("ascii")
        data_url = f"data:image/png;base64,{b64}"

        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": 64,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Classify this screen: pass, image, checkbox, or hard."},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
        }
        if is_openrouter:
            payload["provider"] = {"order": ["Venice"], "allow_fallbacks": True}
            payload["reasoning"] = {"enabled": False}

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "geelark-cloud-phone/1.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read()
        return _parse_verdict(raw)
    except urllib.error.HTTPError as e:
        try:
            e.close()
        except Exception:
            pass
        return "hard"
    except Exception:
        return "hard"


def _resolve_gemini_vision_key() -> tuple:
    has_env = "GEMINI_API_KEY" in os.environ
    dotenv = {} if has_env else _read_dotenv_fallback()
    key = (os.environ.get("GEMINI_API_KEY") if has_env else dotenv.get("GEMINI_API_KEY", "")) or ""
    model = (os.environ.get("GEMINI_VISION_MODEL") or dotenv.get("GEMINI_VISION_MODEL") or "gemini-2.5-flash").strip()
    return key.strip(), model


def classify_gate_detailed(png: bytes) -> dict:
    """Read-only visual gate check that distinguishes confirmed gate detections from missing-key / network errors.

    Never solves or interacts with any gate. Returns:
      {"ok": True,  "verdict": "pass"|"image"|"checkbox"|"hard", "provider": "gemini"|"openrouter"|"venice"}
      {"ok": False, "verdict": "unknown", "provider": "none", "reason": "..."}
    """
    try:
        norm_png = _normalize_png(png)
    except Exception as e:
        return {"ok": False, "verdict": "unknown", "provider": "none", "reason": str(e)[:120]}

    b64 = base64.b64encode(norm_png).decode("ascii")

    # 1. Prefer native multimodal Gemini Vision when GEMINI_API_KEY is available
    gem_key, gem_model = _resolve_gemini_vision_key()
    if gem_key:
        gem_url = f"https://generativelanguage.googleapis.com/v1beta/models/{gem_model}:generateContent"
        gem_payload = {
            "systemInstruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
            "contents": [{
                "role": "user",
                "parts": [
                    {"text": "Classify this phone screenshot: reply with ONLY pass, image, checkbox, or hard."},
                    {"inlineData": {"mimeType": "image/png", "data": b64}},
                ],
            }],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 32},
        }
        try:
            req = urllib.request.Request(
                gem_url,
                data=json.dumps(gem_payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": gem_key},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=22) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
            parts = (((body.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
            txt = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip().lower().strip(".'\"` \t\r\n")
            if txt in VALID_LABELS:
                return {"ok": True, "verdict": txt, "provider": "gemini"}
            hits = set(re.findall(r"\b(pass|image|checkbox|hard)\b", txt))
            if len(hits) == 1:
                return {"ok": True, "verdict": next(iter(hits)), "provider": "gemini"}
        except urllib.error.HTTPError as e:
            try:
                e.close()
            except Exception:
                pass
        except Exception:
            pass

    # 2. Fallback to OpenRouter / Venice when an explicit vision-capable model is configured
    url, api_key, model, is_openrouter = _resolve_endpoint_config()
    if not url or not api_key or not model:
        return {"ok": False, "verdict": "unknown", "provider": "none", "reason": "no_vision_key"}
    # Skip known text-only default model on OpenRouter so we never confuse an HTTP 400 (no image input) with a 'hard' CAPTCHA
    if is_openrouter and model == DEFAULT_OPENROUTER_VENICE_MODEL:
        return {"ok": False, "verdict": "unknown", "provider": "none", "reason": "text_only_model"}

    try:
        data_url = f"data:image/png;base64,{b64}"
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": 64,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Classify this screen: pass, image, checkbox, or hard."},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
        }
        if is_openrouter:
            payload["reasoning"] = {"enabled": False}
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "geelark-cloud-phone/2.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read()
        data = json.loads(raw.decode("utf-8"))
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return {"ok": False, "verdict": "unknown", "provider": "openrouter" if is_openrouter else "venice", "reason": "empty_choices"}
        verdict = _parse_verdict(raw)
        return {"ok": True, "verdict": verdict, "provider": "openrouter" if is_openrouter else "venice"}
    except urllib.error.HTTPError as e:
        try:
            e.close()
        except Exception:
            pass
        return {"ok": False, "verdict": "unknown", "provider": "none", "reason": f"http_{e.code}"}
    except Exception as e:
        return {"ok": False, "verdict": "unknown", "provider": "none", "reason": str(e)[:120]}
