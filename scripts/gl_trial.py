"""End-to-end trial / signup + automatic mail.tm OTP / magic-link verification runner (stdlib only).

Safety boundary:
- Never solves, clicks through, waits out, computes, or bypasses any CAPTCHA, "Verify you are human", Turnstile, Link Shield,
  reCAPTCHA, hCaptcha, or anti-bot challenge.
- The instant `detect_human_gate` observes any human-verification prompt on screen, execution stops immediately, captures one
  diagnostic screenshot, and returns `blocker: human_verification_gate (...)` so the dashboard can create a live Handoff row
  and send a webhook/Slack alert.
"""

import email as py_email
from email.header import decode_header
import imaplib
import json
import random
import re
import secrets
import urllib.error
import urllib.request

MAILTM_API_BASE = "https://api.mail.tm"

HUMAN_GATE_PHRASES = (
    "verify you are human",
    "verify you're human",
    "are you a human",
    "confirm you are human",
    "human verification",
    "i'm not a robot",
    "i am not a robot",
    "not a robot",
    "recaptcha",
    "hcaptcha",
    "cf-turnstile",
    "turnstile",
    "altcha",
    "funcaptcha",
    "arkose",
    "checking your browser",
    "verify your browser",
    "link shield",
    "press and hold to confirm",
    "slide to verify",
    "select all images",
    "select all squares",
    "security check required",
    "complete the security check",
    "enter the characters",
    "type the characters",
    "characters seen in the image",
    "characters you see",
    "zohocaptcha",
    "zc_captcha",
    "captchadigest",
    "g-recaptcha",
    "rc-imageselect",
    "rc-anchor",
    "cf-chl",
    "challenge-stage",
    "challenge-form",
    "geetest",
    "px-captcha",
    "datadome",
    "verify it's you",
    "verify it is you",
    "confirm it's you",
    "unusual traffic",
    "unusual activity",
    "captcha",
)

EMAIL_HINTS = ("email", "e-mail", "mail", "work email", "business email")
PASSWORD_HINTS = ("password", "passcode", "create password", "new password")
NAME_HINTS = ("full name", "your name", "first name", "name")
COMPANY_HINTS = ("company", "organization", "workspace", "team name", "business name")
PHONE_HINTS = ("rmobile", "phone number", "mobile number", "mobile", "phone", "telephone", "contact number")
OTP_INPUT_HINTS = (
    "enter otp", "verification code", "enter code", "security code", "one-time",
    "otp", "7-digit", "6-digit", "8-digit", "passcode", "pin", "code",
)
OTP_PAGE_HINTS = (
    "verify your email", "verify your email address", "verification code",
    "sent to your email", "check your email", "we sent a code", "enter the code",
    "confirm your email", "enter otp", "resend otp", "7-digit", "6-digit", "8-digit",
    "one-time password", "code sent to",
)
SUBMIT_HINTS = (
    "start free trial",
    "start trial",
    "try for free",
    "get started",
    "create account",
    "sign up",
    "signup",
    "register",
    "continue",
    "next",
    "submit",
)
VERIFY_CTA_HINTS = ("verify", "confirm", "activate", "complete", "continue", "submit")
GOOGLE_SSO_HINTS = (
    "sign in with google",
    "continue with google",
    "sign up with google",
    "sign in using google",
    "sign up using google",
    "log in with google",
    "login with google",
    "google sign in",
    "google sso",
)
GOOGLE_SSO_ID_HINTS = (
    "google_login",
    "google_signin",
    "googlesignin",
    "google-signin",
    "google-login",
    "google-btn",
    "btn-google",
    "btn_google",
    "zoho-google",
    "zoho_google",
    "idp-google",
    "idp_google",
    "oauth-google",
    "federated_google",
    "gsi_",
    "g_id_",
)
GOOGLE_CONSENT_HINTS = ("continue", "allow", "accept", "confirm")

IMAP_HOST_MAP = {
    "outlook.com": "outlook.office365.com",
    "hotmail.com": "outlook.office365.com",
    "live.com": "outlook.office365.com",
    "msn.com": "outlook.office365.com",
    "gmail.com": "imap.gmail.com",
    "googlemail.com": "imap.gmail.com",
    "fastmail.com": "imap.fastmail.com",
    "fastmail.fm": "imap.fastmail.com",
    "yahoo.com": "imap.mail.yahoo.com",
    "ymail.com": "imap.mail.yahoo.com",
    "icloud.com": "imap.mail.me.com",
    "me.com": "imap.mail.me.com",
    "zoho.com": "imap.zoho.com",
}


def _default_http(method, url, headers=None, body=None, timeout=20):
    data = body.encode("utf-8") if isinstance(body, str) else body
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8", "replace")
        finally:
            e.close()


def detect_human_gate(nodes):
    """Return matched anti-bot / CAPTCHA phrase from visible UI nodes if present, else None."""
    for node in nodes or []:
        if "bounds" in node and not _valid_bounds(node):
            continue
        raw = " ".join(str(node.get(k) or "") for k in ("text", "desc", "resource_id", "id", "hint"))
        norm = raw.lower().replace("\u2019", "'").replace("\u2018", "'")
        if not norm.strip():
            continue
        for phrase in HUMAN_GATE_PHRASES:
            if phrase in norm:
                snippet = (str(node.get("text") or node.get("desc") or node.get("resource_id") or phrase)).strip()[:80]
                return f"{phrase}: {snippet}" if snippet.lower() != phrase else phrase
    return None


def detect_expected_otp_digits(nodes):
    """Detect explicit digit-count hints on an OTP page (e.g. 'A 7-digit verification code') -> int (5..8) or None."""
    blob = " ".join((str(n.get("text") or "") + " " + str(n.get("desc") or "")) for n in (nodes or []))
    m = re.search(r"\b([5-8])\s*[- ]\s*digit\b", blob, re.I)
    return int(m.group(1)) if m else None


def is_otp_screen(nodes):
    """Return True when the screen shows an email/account OTP prompt or OTP input field."""
    if screen_contains_any(nodes, OTP_PAGE_HINTS):
        return True
    blob = " ".join((str(n.get("text") or "") + " " + str(n.get("desc") or "")) for n in (nodes or []) if _valid_bounds(n))
    if re.search(r"\botp\b", blob, re.I):
        return True
    return find_input_field(nodes, ("enter otp", "verification code", "enter code", "security code", "one-time", "otp"),
                            exclude_hints=("email", "password", "phone", "company", "name", "resend", "cancel")) is not None


def extract_otp_and_link(subject, body_text, expected_digits=None):
    combined = f"{subject or ''}\n{body_text or ''}"
    # Strip copyright years (e.g. '© 2026, Zoho Corporation') so years are never mistaken for OTP codes
    cleaned = re.sub(r"(?:©|\(c\)|copyright)\s*20\d{2}\b", " ", combined, flags=re.I)
    code = ""
    exp = int(expected_digits) if expected_digits in (5, 6, 7, 8) else None
    if exp:
        m_exp = re.search(rf"(?:code|otp|pin|verification|verify|confirm|passcode|security|is|:)[^0-9]{{0,60}}\b(\d{{{exp}}})\b", cleaned, re.I)
        if m_exp:
            code = m_exp.group(1)
        else:
            exact_nums = re.findall(rf"\b\d{{{exp}}}\b", cleaned)
            if exact_nums:
                code = exact_nums[0]
    if not code:
        m = re.search(r"(?:code|otp|pin|verification|verify|confirm|passcode|security)[^0-9]{0,45}\b(\d{5,8})\b", cleaned, re.I)
        if m:
            code = m.group(1)
        else:
            nums = re.findall(r"\b\d{5,8}\b", cleaned)
            if nums:
                code = nums[0]
            else:
                m4 = re.search(r"(?:code|otp|pin|passcode)[^0-9]{0,25}\b(\d{4})\b", cleaned, re.I)
                if m4 and not (1990 <= int(m4.group(1)) <= 2035):
                    code = m4.group(1)
    link = ""
    for u in re.findall(r"https?://[^\s\"'<>)\]]+", combined, re.I):
        if re.search(r"(unsubscribe|privacy|terms|logo|avatar|\.png|\.jpg|\.jpeg|\.gif|\.svg|\.css)", u, re.I):
            continue
        if re.search(r"(verify|confirm|activate|accept|token|auth|signup|magic|login|welcome|trial)", u, re.I):
            link = u
            break
    return {"code": code, "link": link, "subject": str(subject or "")[:90]}


def extract_otp_from_notification_dump(dump_text, expected_digits=None, service_hint=""):
    """Extract a recent verification OTP from `dumpsys notification --noredact` output without switching apps."""
    raw = str(dump_text or "")
    if not raw.strip():
        return ""
    svc = str(service_hint or "").strip().lower().split()[0] if str(service_hint or "").strip() else ""
    keywords = ("verification", "verify", "otp", "one-time", "passcode", "security code", "confirm", "zoho")
    if svc and len(svc) >= 3:
        keywords = (svc,) + keywords

    # Split notification records and scan blocks that look like mail/verification notifications
    blocks = re.split(r"(?=NotificationRecord\()", raw)
    for blk in blocks:
        low = blk.lower()
        if not any(k in low for k in keywords):
            continue
        # Pull android.title, android.text, android.bigText, tickerText lines if present
        lines = []
        for m in re.finditer(r"(?:android\.(?:title|text|bigText|subText)|tickerText)=([^\n\r]+)", blk):
            lines.append(m.group(1))
        text_focus = "\n".join(lines) if lines else blk[:1500]
        parsed = extract_otp_and_link("", text_focus, expected_digits=expected_digits)
        if parsed.get("code"):
            return parsed["code"]
    return ""


def find_gmail_verification_row(nodes, service_hint=""):
    """Locate the newest verification/OTP email row inside the Android Gmail app (`com.google.android.gm`)."""
    svc = str(service_hint or "").strip().lower().split()[0] if str(service_hint or "").strip() else ""
    otp_words = ("verification", "verify", "otp", "one-time", "security code", "confirmation", "passcode", "zoho")
    if svc and len(svc) >= 3 and svc not in otp_words:
        otp_words = (svc,) + otp_words
    chrome_skip = ("search in mail", "compose", "open navigation drawer", "signed in as", "meet", "chat")

    candidates = []
    for n in nodes or []:
        if not _valid_bounds(n):
            continue
        x1, y1, x2, y2 = n["bounds"]
        if (y2 - y1) < 36 or y1 < 120:
            continue
        blob = (str(n.get("text") or "") + " " + str(n.get("desc") or "")).strip()
        low = blob.lower()
        if not low or any(sk in low for sk in chrome_skip):
            continue
        if any(w in low for w in otp_words):
            # Prefer clickable conversation rows near the top of the inbox list
            score = (0 if (svc and svc in low) else 1, 0 if "unread" in low else 1, y1)
            candidates.append((score, n, blob))
    if not candidates:
        return None, ""
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1], candidates[0][2]


def ensure_mailtm_inbox(email="", password="", http_fn=None):
    """Reuse an existing mail.tm inbox if valid, otherwise create a fresh disposable account."""
    http = http_fn or _default_http
    em, pw = str(email or "").strip(), str(password or "").strip()
    if em and pw:
        code, raw = http("POST", MAILTM_API_BASE + "/token", {"Content-Type": "application/json", "Accept": "application/json"},
                         json.dumps({"address": em, "password": pw}), 20)
        try:
            tok = json.loads(raw or "{}").get("token")
        except ValueError:
            tok = ""
        if code == 200 and tok:
            return {"ok": True, "email": em, "password": pw, "token": tok, "reused": True}

    code, dom_raw = http("GET", MAILTM_API_BASE + "/domains", {"Accept": "application/json"}, None, 20)
    if not (200 <= code < 300):
        return {"ok": False, "error": f"mail.tm /domains HTTP {code}"}
    try:
        dom_body = json.loads(dom_raw or "{}")
    except ValueError:
        dom_body = {}
    members = dom_body if isinstance(dom_body, list) else (dom_body.get("hydra:member") or []) if isinstance(dom_body, dict) else []
    active = [d for d in members if isinstance(d, dict) and d.get("domain") and d.get("isActive") is not False and not d.get("isPrivate")]
    if not active:
        return {"ok": False, "error": "no active mail.tm domain"}
    domain = str(active[0]["domain"]).strip()
    new_em = "qa" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(8)) + "@" + domain
    new_pw = "Qa!" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789") for _ in range(10))
    ac_code, _ = http("POST", MAILTM_API_BASE + "/accounts", {"Content-Type": "application/json", "Accept": "application/json"},
                      json.dumps({"address": new_em, "password": new_pw}), 20)
    if ac_code not in (200, 201):
        return {"ok": False, "error": f"mail.tm /accounts HTTP {ac_code}"}
    t_code, t_raw = http("POST", MAILTM_API_BASE + "/token", {"Content-Type": "application/json", "Accept": "application/json"},
                         json.dumps({"address": new_em, "password": new_pw}), 20)
    try:
        tok = json.loads(t_raw or "{}").get("token") if t_code == 200 else ""
    except ValueError:
        tok = ""
    return {"ok": True, "email": new_em, "password": new_pw, "token": tok or "", "reused": False}


def poll_mailtm_verification(email, password, timeout_s=45, poll_interval_s=5, wait_fn=None, http_fn=None):
    """Poll mail.tm inbox up to timeout_s for an OTP code or confirmation link."""
    http = http_fn or _default_http
    sleep_fn = wait_fn or (lambda s: None)
    code, raw = http("POST", MAILTM_API_BASE + "/token", {"Content-Type": "application/json", "Accept": "application/json"},
                     json.dumps({"address": str(email).strip(), "password": str(password).strip()}), 20)
    try:
        token = json.loads(raw or "{}").get("token") if code == 200 else ""
    except ValueError:
        token = ""
    if not token:
        return {"ok": False, "error": f"mail.tm auth failed (HTTP {code})"}

    headers = {"Accept": "application/json", "Authorization": "Bearer " + token}
    polls = max(1, int(timeout_s // max(1, poll_interval_s)))
    for attempt in range(polls):
        l_code, l_raw = http("GET", MAILTM_API_BASE + "/messages", headers, None, 20)
        try:
            l_body = json.loads(l_raw or "{}")
        except ValueError:
            l_body = {}
        msgs = l_body if isinstance(l_body, list) else (l_body.get("hydra:member") or []) if isinstance(l_body, dict) else []
        if 200 <= l_code < 300 and msgs:
            latest = msgs[0]
            m_code, m_raw = http("GET", f"{MAILTM_API_BASE}/messages/{latest.get('id')}", headers, None, 20)
            text = ""
            if 200 <= m_code < 300:
                try:
                    m_body = json.loads(m_raw or "{}")
                except ValueError:
                    m_body = {}
                text = str(m_body.get("text") or "")
                if not text and m_body.get("html"):
                    h_raw = " ".join(m_body["html"]) if isinstance(m_body["html"], list) else str(m_body["html"])
                    text = re.sub(r"<[^>]+>", " ", h_raw)
            parsed = extract_otp_and_link(latest.get("subject") or "", text or latest.get("intro") or "")
            if parsed["code"] or parsed["link"]:
                return {"ok": True, "found": True, **parsed}
        if attempt + 1 < polls:
            sleep_fn(poll_interval_s)
    return {"ok": True, "found": False, "code": "", "link": "", "subject": ""}


def infer_imap_host(email_addr, explicit_host=""):
    if str(explicit_host or "").strip():
        return str(explicit_host).strip()
    dom = str(email_addr or "").strip().lower().rpartition("@")[2]
    if not dom:
        return ""
    return IMAP_HOST_MAP.get(dom, f"imap.{dom}")


def _decode_mime_header(raw_val):
    if not raw_val:
        return ""
    parts = []
    for chunk, enc in decode_header(str(raw_val)):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", "replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _extract_email_body(msg):
    plain_parts, html_parts = [], []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            txt = payload.decode(charset, "replace")
            if ctype == "text/plain":
                plain_parts.append(txt)
            elif ctype == "text/html":
                html_parts.append(re.sub(r"<[^>]+>", " ", txt))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            txt = payload.decode(msg.get_content_charset() or "utf-8", "replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(re.sub(r"<[^>]+>", " ", txt))
            else:
                plain_parts.append(txt)
    return "\n".join(plain_parts).strip() or "\n".join(html_parts).strip()


def poll_imap_verification(email_addr, password, imap_host="", imap_user="", imap_port=993,
                           timeout_s=45, poll_interval_s=5, wait_fn=None, imap_factory=None):
    """Poll an IMAP mailbox (Outlook aliases, Gmail App Password, Fastmail, or custom IMAP) for an OTP or magic link."""
    target = str(email_addr or "").strip().lower()
    login_user = str(imap_user or email_addr or "").strip()
    pw = str(password or "").strip()
    host = infer_imap_host(target or login_user, imap_host)
    if not host or not login_user or not pw:
        return {"ok": False, "error": "IMAP host, login email, and password are required"}

    sleep_fn = wait_fn or (lambda s: None)
    factory = imap_factory or (lambda h, p: imaplib.IMAP4_SSL(h, p))
    polls = max(1, int(timeout_s // max(1, poll_interval_s)))

    for attempt in range(polls):
        conn = None
        try:
            conn = factory(host, int(imap_port))
            conn.login(login_user, pw)
            conn.select("INBOX", readonly=True)
            typ, data = conn.search(None, "ALL")
            ids = (data[0].split() if (typ == "OK" and data and data[0]) else [])[-8:]
            ids.reverse()
            fallback_hit = None
            for mid in ids:
                ftyp, fdata = conn.fetch(mid, "(RFC822)")
                if ftyp != "OK" or not fdata:
                    continue
                raw_bytes = next((item[1] for item in fdata if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], (bytes, bytearray))), b"")
                if not raw_bytes:
                    continue
                msg = py_email.message_from_bytes(bytes(raw_bytes))
                subj = _decode_mime_header(msg.get("Subject"))
                rcpt = " ".join(str(msg.get(h) or "") for h in ("To", "Delivered-To", "X-Original-To")).lower()
                body = _extract_email_body(msg)
                parsed = extract_otp_and_link(subj, body)
                if parsed["code"] or parsed["link"]:
                    if not target or target in rcpt or target == login_user.lower():
                        return {"ok": True, "found": True, **parsed}
                    if fallback_hit is None:
                        fallback_hit = {"ok": True, "found": True, **parsed}
            if fallback_hit:
                return fallback_hit
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"IMAP error ({host}): {str(e)[:140]}"}
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    pass
        if attempt + 1 < polls:
            sleep_fn(poll_interval_s)
    return {"ok": True, "found": False, "code": "", "link": "", "subject": ""}


def chunk_human_text(text, min_chunk=2, max_chunk=5, rng=None):
    """Split input text into human-sized typing bursts without splitting characters awkwardly."""
    s = str(text or "")
    if len(s) <= 6:
        return [s] if s else []
    r = rng or random
    out, i = [], 0
    while i < len(s):
        step = r.randint(min_chunk, max_chunk)
        out.append(s[i:i + step])
        i += step
    return out


def random_us_phone(rng=None):
    """Generate a structurally valid 10-digit US NANP contact number (non-555, non-N11)."""
    r = rng or random
    area = r.choice(("617", "415", "312", "646", "512", "206", "404", "303", "781"))
    ex1 = r.choice("2346789")
    ex23 = f"{r.randint(20, 89):02d}"
    line = f"{r.randint(1200, 9899):04d}"
    return f"{area}{ex1}{ex23}{line}"


def find_google_sso_button(nodes):
    """Locate 'Sign in with Google' / 'Continue with Google' or a social-login 'Google' icon button."""
    direct = find_cta_button(nodes, GOOGLE_SSO_HINTS)
    if direct is not None:
        return direct
    false_hits = ("google play", "google chrome", "google llc", "google privacy", "google terms",
                  "accounts.google.com", "search google", "google maps", "googleworkspace")
    other_idps = ("linkedin", "microsoft", "facebook", "apple", "twitter", "github", "yahoo")
    valid = [n for n in (nodes or []) if _valid_bounds(n) and "edittext" not in str(n.get("class") or "").lower()]
    for n in valid:
        txt = str(n.get("text") or "").strip().lower()
        desc = str(n.get("desc") or "").strip().lower()
        rid = str(n.get("resource_id") or n.get("id") or "").strip().lower()
        combined = f"{txt} {desc}".strip()
        if any(fh in combined for fh in false_hits):
            continue
        if txt == "google" or desc == "google" or rid == "google" or any(h in rid for h in GOOGLE_SSO_ID_HINTS):
            return n
    # Spatial fallback for CSS-sprite social bars ("Or sign in using [G] [in]" where Google is the first icon)
    anchors = [
        n for n in valid
        if any(p in (str(n.get("text") or "") + " " + str(n.get("desc") or "")).strip().lower()
               for p in ("or sign in using", "sign in using", "or sign up using", "sign up using", "or continue with"))
    ]
    for anc in anchors:
        ax1, ay1, ax2, ay2 = anc["bounds"]
        near = []
        for n in valid:
            if n is anc or not n.get("clickable"):
                continue
            bx1, by1, bx2, by2 = n["bounds"]
            bw, bh = bx2 - bx1, by2 - by1
            if bw > 260 or bh > 160:
                continue
            blob = f"{n.get('text') or ''} {n.get('desc') or ''} {n.get('resource_id') or ''}".lower()
            if any(idp in blob for idp in other_idps) or any(fh in blob for fh in false_hits):
                continue
            dy = by1 - ay1
            if -35 <= dy <= 150:
                near.append((bx1, abs(by1 - ay2), n))
        if near:
            near.sort(key=lambda item: (item[0], item[1]))
            return near[0][2]
    return None


def find_cookie_banner_accept(nodes):
    """Find a cookie-consent 'Accept' button only when a cookie notice is present on screen."""
    if not screen_contains_any(nodes, ("cookie", "cookies")):
        return None
    return find_cta_button(nodes, ("accept all cookies", "accept cookies", "allow all cookies", "accept all", "got it", "i understand"))


def find_google_account_node(nodes, preferred_email=""):
    """Locate a Google account row or Chrome One-Tap 'Continue as <Name>' button on Android/Chrome OAuth screens."""
    pref = str(preferred_email or "").strip().lower()
    candidates = []
    one_tap = []
    for n in nodes or []:
        if not _valid_bounds(n):
            continue
        if "edittext" in str(n.get("class") or "").lower():
            continue
        blob = (str(n.get("text") or "") + " " + str(n.get("desc") or "")).strip()
        low = blob.lower()
        if low.startswith("continue as ") and len(low) <= 60:
            one_tap.append(n)
            continue
        if "@" not in low or len(low) > 120:
            continue
        if any(skip in low for skip in ("support@", "help@", "privacy@", "send an email", "contact")):
            continue
        if pref and pref in low:
            return n
        candidates.append(n)
    if candidates:
        return candidates[0]
    return one_tap[0] if one_tap else None


def _node_label(node):
    return " ".join(str(node.get(k) or "") for k in ("text", "desc", "resource_id", "hint")).strip().lower()


def _valid_bounds(node):
    b = node.get("bounds")
    return bool(b) and len(b) == 4 and (b[2] - b[0]) >= 8 and (b[3] - b[1]) >= 8 and b[3] > 56


def _is_input_candidate(node):
    if not _valid_bounds(node):
        return False
    cls = str(node.get("class") or "").lower()
    if "edittext" in cls or "textfield" in cls:
        return True
    if any(k in cls for k in ("button", "textview", "image", "imageview", "imagebutton")):
        return False
    lab = _node_label(node)
    if "@" in lab or "send an email" in lab or "marketing" in lab:
        return False
    return True


def find_input_field(nodes, hints, exclude_hints=()):
    all_nodes = [
        n for n in (nodes or [])
        if _valid_bounds(n) and not str(n.get("resource_id") or "").lower().startswith("com.android.chrome:id/")
    ]
    edit_nodes = [n for n in all_nodes if "edittext" in str(n.get("class") or "").lower() or "textfield" in str(n.get("class") or "").lower()]

    # Pass 0: Android uiautomator marks <input type="password"> with password="true"
    if hints == PASSWORD_HINTS:
        for n in edit_nodes:
            if n.get("password"):
                return n

    # Pass 1: Explicit EditText matching hints directly
    for n in edit_nodes:
        lab = _node_label(n)
        if exclude_hints and any(ex in lab for ex in exclude_hints):
            continue
        if any(h in lab for h in hints):
            return n

    # Pass 2: HTML <label> node positioned directly above, inside, or beside an unlabeled EditText
    if edit_nodes:
        for lbl_node in all_nodes:
            if lbl_node in edit_nodes:
                continue
            lab = _node_label(lbl_node)
            if not lab or len(lab) > 70:
                continue
            if exclude_hints and any(ex in lab for ex in exclude_hints):
                continue
            if any(h in lab for h in hints):
                lx1, ly1, lx2, ly2 = lbl_node["bounds"]
                best, best_dist = None, 9999
                for en in edit_nodes:
                    ex1, ey1, ex2, ey2 = en["bounds"]
                    dy = ey1 - ly1
                    if -65 <= dy <= 180 and abs(ex1 - lx1) <= 260:
                        if abs(ey1 - ly2) < best_dist:
                            best, best_dist = en, abs(ey1 - ly2)
                if best is not None:
                    return best
        # Pass 2b: Dedicated OTP page with a single unlabeled/bullet-masked EditText (e.g. Zoho '• • • • • • •')
        if hints == OTP_INPUT_HINTS and screen_contains_any(all_nodes, OTP_PAGE_HINTS):
            clean_edits = [
                en for en in edit_nodes
                if not any(ex in _node_label(en) for ex in ("email", "password", "phone", "search", "url"))
            ]
            if clean_edits:
                return clean_edits[0]

    # Pass 3: WebView focusable input node matching hints directly
    for n in all_nodes:
        if not _is_input_candidate(n):
            continue
        lab = _node_label(n)
        if not lab or len(lab) > 70:
            continue
        if exclude_hints and any(ex in lab for ex in exclude_hints):
            continue
        if any(h in lab for h in hints):
            return n
    return None


def find_cta_button(nodes, hints):
    """Find a CTA button matching `hints` in hint-priority order (exact matches first, then short button labels)."""
    candidates = []
    for idx, n in enumerate(nodes or []):
        if not _valid_bounds(n):
            continue
        cls = str(n.get("class") or "").lower()
        if "edittext" in cls:
            continue
        rid = str(n.get("resource_id") or "").lower()
        if rid.startswith("com.android.chrome:id/"):
            continue
        txt = str(n.get("text") or "").strip().lower()
        desc = str(n.get("desc") or "").strip().lower()
        lab = (txt + " " + desc).strip() if (txt and desc and txt != desc) else (txt or desc)
        if not lab or len(lab) > 60:
            continue
        is_btn = bool(n.get("clickable")) or ("button" in cls)
        candidates.append((idx, is_btn, txt, desc, lab, n))

    # Pass 1: Exact text or content-desc match in hints priority order (clickable buttons preferred)
    for h in hints:
        hl = h.lower().strip()
        exact_hits = [c for c in candidates if hl in (c[2], c[3], c[4])]
        if exact_hits:
            exact_hits.sort(key=lambda c: (not c[1], c[0]))
            return exact_hits[0][5]

    # Pass 2: Short CTA label substring match (<= 38 chars so marketing paragraphs like 'Get started with AI...' are skipped)
    for h in hints:
        hl = h.lower().strip()
        sub_hits = [c for c in candidates if len(c[4]) <= 38 and hl in c[4]]
        if sub_hits:
            sub_hits.sort(key=lambda c: (not c[1], len(c[4]), c[0]))
            return sub_hits[0][5]
    return None


def screen_contains_any(nodes, phrases):
    blob = " ".join((str(n.get("text") or "") + " " + str(n.get("desc") or "")) for n in (nodes or [])).lower()
    return any(p.lower() in blob for p in phrases if p)
