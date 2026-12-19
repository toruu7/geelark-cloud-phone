"""Bulk automation: run queued tasks on many phones in parallel over ADB and report every outcome.

* ADB only. Nothing here moves the mouse, focuses windows or uses OCR, so it never needs the desktop lock
  and can run while you use the PC.
* One worker thread per ADB device. A worker takes tasks one at a time, so tasks for one phone run in order,
  while different phones run in parallel.
* Tasks come from a Google Sheet queue (see gl_sheets / sheets/apps_script.gs) or a local JSON file.
* Task rows are untrusted input: only the actions below exist (no raw shell), every parameter is validated,
  and anything passed to the device shell is quoted.
"""
import json
import os
import random
import re
import secrets
import signal
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime

import gl_adb
import gl_base
import gl_captcha
import gl_cloud
import gl_cloudadb
import gl_costs
import gl_pixels
import gl_sheets
import gl_transport
import gl_trial

MAX_SLEEP_S = 300
MAX_TEXT = 500
MAX_STEPS = 50
MAX_PARAMS_BYTES = 8000
PKG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://\S+$")
SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.\-]")
ERROR_OUTPUT_RE = re.compile(r"\b(Error|Exception)\b")


class TaskError(Exception):
    """The task itself is invalid (bad action/params). Never retried."""


class TaskTimeout(Exception):
    """The task exceeded its deadline."""


# ---------------------------------------------------------------------------
# Task parsing and validation
# ---------------------------------------------------------------------------
def parse_params(raw):
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        params = raw
    else:
        text = str(raw)
        if len(text.encode("utf-8")) > MAX_PARAMS_BYTES:
            raise TaskError(f"params larger than {MAX_PARAMS_BYTES} bytes")
        try:
            params = json.loads(text)
        except ValueError as e:
            raise TaskError(f"params is not valid JSON: {e}")
    if not isinstance(params, dict):
        raise TaskError("params must be a JSON object")
    return params


def _num(params, key, lo, hi, default=None, required=False):
    if key not in params:
        if required:
            raise TaskError(f"missing '{key}'")
        return default
    try:
        v = float(params[key])
    except (TypeError, ValueError):
        raise TaskError(f"'{key}' must be a number")
    if not (lo <= v <= hi):
        raise TaskError(f"'{key}' must be between {lo} and {hi}")
    return v


def _str(params, key, max_len=MAX_TEXT, required=True):
    v = params.get(key)
    if v is None or v == "":
        if required:
            raise TaskError(f"missing '{key}'")
        return None
    if not isinstance(v, str):
        raise TaskError(f"'{key}' must be text")
    if len(v) > max_len:
        raise TaskError(f"'{key}' longer than {max_len} characters")
    return v


def _package(name):
    pkg = gl_base.COMMON_APPS.get(name.lower().strip(), name.strip())
    if not PKG_RE.match(pkg):
        raise TaskError(f"'{name}' is not a known app or a valid Android package name")
    return pkg


def normalize_task(raw):
    """Turn a sheet row / JSON object into {task_id, device, action, params}. Raises TaskError."""
    if not isinstance(raw, dict):
        raise TaskError("task must be an object")
    action = str(raw.get("action") or "").strip().lower()
    if action not in ACTIONS:
        raise TaskError(f"unknown action '{action}'. Allowed: {', '.join(sorted(ACTIONS))}")
    task = {
        "task_id": str(raw.get("task_id") or uuid.uuid4().hex[:8]),
        "device": str(raw.get("device") or "").strip(),
        "action": action,
        "params": parse_params(raw.get("params")),
    }
    if gl_cloudadb.is_cloud_device(task["device"]):
        if not gl_cloudadb.CLOUD_DEVICE_RE.match(task["device"]):
            raise TaskError(f"invalid cloud device '{task['device']}' (expected cloud:<phone_id>)")
    elif task["device"] and not gl_adb._SERIAL_RE.match(task["device"]):
        raise TaskError(f"invalid device serial '{task['device']}'")
    validate_action(action, task["params"])
    if task["params"].get("account") not in (None, ""):
        _parse_account_spec(task["params"]["account"])
    return task


def validate_action(action, params, depth=0):
    ACTIONS[action]["validate"](params)


# ---------------------------------------------------------------------------
# Execution context
# ---------------------------------------------------------------------------
class Ctx:
    """Per-task context. `device` is an ADB serial (str) or a transport object (ApiTransport / AdbTransport)."""

    def __init__(self, device, task_id, run_id, deadline, shots_dir):
        self.transport = device if hasattr(device, "run") else gl_transport.AdbTransport(device)
        self.device = self.transport.label
        self.task_id = task_id
        self.run_id = run_id
        self.deadline = deadline
        self.shots_dir = shots_dir
        self.phone_id = ""          # set by execute_task for cloud phones
        self.account_cache = None   # per-worker active YouTube account cache within one run
        self._screen = None
        self._shots = 0

    def check(self):
        if time.monotonic() > self.deadline:
            raise TaskTimeout("task exceeded its time limit")

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while True:
            self.check()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.25, left))

    def adb(self, args, **kw):
        self.check()
        return self.transport.run(args, **kw)

    def state(self):
        return self.transport.state()

    def screen_size(self):
        if self._screen is None:
            res = self.adb(["shell", "wm", "size"], timeout=10)
            sizes = re.findall(r"(\d+)x(\d+)", res["stdout"]) if res["returncode"] == 0 else []
            if sizes:
                self._screen = (int(sizes[-1][0]), int(sizes[-1][1]))   # an "Override size" line, when present, is last
        return self._screen

    def tap_normalized(self, nx, ny):
        size = self.screen_size()
        if not size:
            return None
        x, y = int(float(nx) * size[0]), int(float(ny) * size[1])
        res = self.adb(["shell", "input", "tap", x, y])
        return {"coords": [x, y]} if res["returncode"] == 0 else None

    def double_tap_normalized(self, nx, ny):
        """Two taps at one spot in a single shell command (fast enough to count as a double tap)."""
        size = self.screen_size()
        if not size:
            return None
        x, y = int(float(nx) * size[0]), int(float(ny) * size[1])
        res = self.adb(["shell", f"input tap {x} {y}; input tap {x} {y}"])
        return {"coords": [x, y]} if res["returncode"] == 0 else None

    def swipe_normalized(self, x1, y1, x2, y2, duration_ms=250):
        size = self.screen_size()
        if not size:
            return None
        w, h = size
        pts = [int(float(x1) * w), int(float(y1) * h), int(float(x2) * w), int(float(y2) * h)]
        res = self.adb(["shell", "input", "swipe", *pts, int(duration_ms)])
        return {"from": pts[:2], "to": pts[2:]} if res["returncode"] == 0 else None


def ok(message="ok", output=None):
    return {"status": "success", "message": message, "output": output}


def fail(message, output=None):
    return {"status": "failed", "message": message, "output": output}


def _adb_error(res):
    return res["returncode"] != 0 or bool(ERROR_OUTPUT_RE.search(res.get("stdout", "") + " " + res.get("stderr", "")))


# ---------------------------------------------------------------------------
# UI tree helpers (uiautomator dump)
# ---------------------------------------------------------------------------
def foreground_package(ctx):
    res = ctx.adb(["shell", "dumpsys", "window", "|", "grep", "-E", gl_adb.shell_quote("mCurrentFocus|mFocusedApp")], timeout=20)
    if res["returncode"] != 0:
        return None
    m = re.search(r"mCurrentFocus=Window\{[^}]*?\s(\S+?)/", res["stdout"]) or \
        re.search(r"mFocusedApp=.*?\s([A-Za-z0-9_.]+)/", res["stdout"])
    return m.group(1) if m else None


def parse_ui_nodes(xml_text):
    """Parse a uiautomator dump into [{text, desc, bounds, clickable}]. Empty list if unparseable."""
    start, end = xml_text.find("<?xml"), xml_text.rfind("</hierarchy>")
    if start < 0 or end < 0 or "<!DOCTYPE" in xml_text or "<!ENTITY" in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text[start:end + len("</hierarchy>")])
    except ET.ParseError:
        return []
    nodes = []
    for el in root.iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", el.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        nodes.append({
            "text": el.get("text", ""), "desc": el.get("content-desc", ""),
            "bounds": (x1, y1, x2, y2), "clickable": el.get("clickable") == "true",
            "class": el.get("class", ""), "resource_id": el.get("resource-id", ""),
            "hint": el.get("hint", ""), "password": el.get("password") == "true",
            "checked": el.get("checked") == "true",
        })
    return nodes


def find_ui_node(nodes, query, index=0):
    q = query.lower().strip()
    exact = [n for n in nodes if q in (n["text"].lower().strip(), n["desc"].lower().strip())]
    loose = [n for n in nodes if q in (n["text"] + " " + n["desc"]).lower()]
    pool = exact or loose
    pool = sorted(pool, key=lambda n: not n["clickable"])  # prefer clickable; stable otherwise
    return pool[index] if 0 <= index < len(pool) else None


def ui_nodes(ctx):
    res = ctx.adb(["exec-out", "uiautomator", "dump", "/dev/tty"], timeout=25)
    return parse_ui_nodes(res["stdout"]) if res["returncode"] == 0 else []


def _dump_all_ui_nodes(ctx):
    """Full uiautomator dump, preserving multiline Litho content-desc attributes on ApiTransport."""
    if isinstance(ctx.transport, gl_transport.ApiTransport):
        res = ctx.adb(
            ["shell", "uiautomator dump /sdcard/.u.xml >/dev/null 2>&1; cat /sdcard/.u.xml; rm -f /sdcard/.u.xml"],
            timeout=30,
        )
        if res["returncode"] == 0 and "</hierarchy>" in res.get("stdout", ""):
            nodes = parse_ui_nodes(res["stdout"])
            if nodes:
                return nodes
    return ui_nodes(ctx)


# ---------------------------------------------------------------------------
# YouTube channel / sub-account check & auto-switch
# ---------------------------------------------------------------------------
_ACCOUNT_PAREN_RE = re.compile(r"^(.+?)\s*\((@[A-Za-z0-9_.\-]+)\)\s*$")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _parse_account_spec(raw):
    """Parse an account target ('Name|@handle', 'Name (@handle)', 'Name', or '@handle'). Raises TaskError on bad input."""
    if not isinstance(raw, str):
        raise TaskError("'account' must be text")
    s = raw.strip()
    if not s:
        raise TaskError("missing 'account'")
    if len(s) > 200:
        raise TaskError("'account' longer than 200 characters")
    if re.search(r"[\r\n\x00]", s):
        raise TaskError("'account' must not contain control characters")
    if "|" in s:
        left, _, right = s.partition("|")
        name, handle = left.strip(), right.strip()
    else:
        m = _ACCOUNT_PAREN_RE.match(s)
        if m:
            name, handle = m.group(1).strip(), m.group(2).strip()
        elif s.startswith("@"):
            name, handle = "", s
        else:
            name, handle = s, ""
    handle_bare = handle.lstrip("@").strip() if handle else ""
    if not name and not handle_bare:
        raise TaskError("'account' needs a channel name or @handle")
    queries = []
    for q in (name, ("@" + handle_bare if handle_bare else ""), handle_bare):
        if q and q.lower() not in [x.lower() for x in queries]:
            queries.append(q)
    label = f"{name} (@{handle_bare})" if (name and handle_bare) else (name or f"@{handle_bare}")
    key = f"{name.lower()}|@{handle_bare.lower()}" if handle_bare else name.lower()
    return {"name": name, "handle_bare": handle_bare, "queries": queries, "label": label, "key": key}


def _find_node_band(nodes, query, exact=False, min_y=0, max_y=None):
    q = query.lower().strip()
    if not q:
        return None
    hits = []
    for n in nodes:
        x1, y1, x2, y2 = n["bounds"]
        if (x1, y1) == (x2, y2) or y1 < min_y or (max_y is not None and y2 > max_y):
            continue
        for val in (n["text"], n["desc"]):
            vl = val.lower().strip()
            if vl and ((vl == q) if exact else (q in vl)):
                hits.append(n)
                break
    hits.sort(key=lambda n: not n["clickable"])
    return hits[0] if hits else None


def _match_account_node(nodes, spec, min_y=0, max_y=None):
    for q in spec["queries"]:
        hit = _find_node_band(nodes, q, exact=False, min_y=min_y, max_y=max_y)
        if hit:
            return hit
    return None


def _match_drawer_account_node(nodes, spec, max_y=None):
    """Match a YouTube channel row inside the Accounts drawer, skipping the Google Account email header above the channels."""
    email_bands = []
    handle_ys = []
    for n in nodes:
        x1, y1, x2, y2 = n["bounds"]
        nh = y2 - y1
        if (x1, y1) == (x2, y2) or nh <= 0 or nh > 320:
            continue
        comb = f"{n['text']} {n['desc']}"
        if _EMAIL_RE.search(comb):
            email_bands.append((y1 - 95, y2 + 25))
        elif re.search(r"(?:^|[\s\n])@[A-Za-z0-9_.\-]{2,}", comb):
            handle_ys.append((y1 + y2) // 2)

    max_email_y = max((b[1] for b in email_bands), default=0)
    cands = []
    for q in spec["queries"]:
        ql = q.lower().strip()
        if not ql:
            continue
        for n in nodes:
            x1, y1, x2, y2 = n["bounds"]
            nh = y2 - y1
            if (x1, y1) == (x2, y2) or nh <= 0 or nh > 420 or (max_y is not None and y2 > max_y):
                continue
            comb = f"{n['text']}\n{n['desc']}"
            if _EMAIL_RE.search(comb):
                continue
            cy = (y1 + y2) // 2
            if any(eb0 <= cy <= eb1 for eb0, eb1 in email_bands):
                continue
            if any(ql in val.lower().strip() for val in (n["text"], n["desc"]) if val.strip()):
                has_handle = bool(re.search(r"(?:^|[\s\n])@[A-Za-z0-9_.\-]{2,}", comb)) or any(0 <= (hy - cy) <= 95 for hy in handle_ys)
                below_email = cy > max_email_y
                cands.append((not has_handle, not below_email, not n["clickable"], y1, n))
        if cands:
            break
    if not cands:
        return None
    cands.sort(key=lambda item: item[:4])
    return cands[0][4]


def _dismiss_youtube_promos(ctx, nodes):
    """Dismiss harmless YouTube trial/notification popups so the bottom bar and You tab are reachable."""
    _, h = ctx.screen_size() or (720, 1440)
    for pop in ("No thanks", "Not now", "Dismiss", "Skip trial", "Close"):
        pn = _find_node_band(nodes, pop, exact=True, max_y=h)
        if pn and (pop != "Close" or _find_node_band(nodes, "Premium", max_y=h)):
            _tap_center(ctx, pn)
            ctx.wait(1.8)
            nodes = _dump_all_ui_nodes(ctx)
    if _find_node_band(nodes, "Try YouTube Premium", max_y=h) or _find_node_band(nodes, "Try 1 month", max_y=h):
        ctx.adb(["shell", "input", "keyevent", "4"])
        ctx.wait(1.8)
        nodes = _dump_all_ui_nodes(ctx)
    return nodes


def _open_youtube_you_tab(ctx):
    """Open YouTube's You tab and return its UI nodes."""
    _, h = ctx.screen_size() or (720, 1440)
    fg = foreground_package(ctx)
    nodes = _dump_all_ui_nodes(ctx) if fg == "com.google.android.youtube" else []
    if nodes:
        nodes = _dismiss_youtube_promos(ctx, nodes)
    you_btn = (_find_node_band(nodes, "You", exact=True, min_y=int(0.78 * h))
               or _find_node_band(nodes, "Library", min_y=int(0.78 * h))) if nodes else None
    if not you_btn:
        ctx.adb(["shell", "am", "force-stop", "com.google.android.youtube"])
        ctx.wait(1.0)
        res = ctx.adb(["shell", "monkey", "-p", "com.google.android.youtube", "-c", "android.intent.category.LAUNCHER", "1"])
        if res["returncode"] != 0 or "Events injected: 1" not in res["stdout"]:
            return None, fail("could not launch YouTube to check active account")
        ctx.wait(6.5)
        nodes = _dismiss_youtube_promos(ctx, _dump_all_ui_nodes(ctx))
        you_btn = (_find_node_band(nodes, "You", exact=True, min_y=int(0.78 * h))
                   or _find_node_band(nodes, "Library", min_y=int(0.78 * h)))
    if you_btn:
        _tap_center(ctx, you_btn)
    else:
        ctx.tap_normalized(0.875, 0.90)
    ctx.wait(3.5)
    return _dump_all_ui_nodes(ctx), None


def _ensure_youtube_account(ctx, raw_spec):
    """Ensure `raw_spec` is the active YouTube channel on `ctx`. Switches via You -> Accounts if another channel is active."""
    spec = _parse_account_spec(raw_spec)
    _, h = ctx.screen_size() or (720, 1440)
    you_nodes, err = _open_youtube_you_tab(ctx)
    if err:
        return err
    if not you_nodes:
        return fail("could not read YouTube's You tab to verify active account")
    hit_blk = find_blocker(you_nodes)
    if hit_blk:
        return fail(f"cannot verify YouTube account ({hit_blk[0]}: {hit_blk[1]!r})")

    drawer_markers = ("choose account", "other accounts", "add account")
    in_drawer = any(m in (n["text"] + " " + n["desc"]).lower() for n in you_nodes for m in drawer_markers)
    if not in_drawer and _match_account_node(you_nodes, spec, min_y=0, max_y=int(0.50 * h)):
        return ok(f"YouTube account '{spec['label']}' already selected",
                  {"active_account": spec["label"], "switched": False})

    found_in_drawer = False
    for attempt in range(2):
        acc_btn = (_find_node_band(you_nodes, "Accounts", max_y=int(0.22 * h))
                   or _find_node_band(you_nodes, "Switch account", max_y=int(0.25 * h)))
        if acc_btn:
            _tap_center(ctx, acc_btn)
        else:
            ctx.tap_normalized(0.167, 0.066)
        ctx.wait(4.5)

        target_node = None
        drawer_nodes = []
        end_wait = time.monotonic() + 10.0
        while time.monotonic() < end_wait:
            drawer_nodes = _dump_all_ui_nodes(ctx)
            target_node = _match_drawer_account_node(drawer_nodes, spec, max_y=h)
            if target_node:
                break
            if any("edit channel" in (n["text"] + " " + n["desc"]).lower() or "@" in (n["text"] + n["desc"]) for n in drawer_nodes):
                break
            ctx.wait(2.0)

        if not target_node and drawer_nodes:
            for _ in range(2):
                ctx.swipe_normalized(0.5, 0.76, 0.5, 0.36, duration_ms=300)
                ctx.wait(2.0)
                drawer_nodes = _dump_all_ui_nodes(ctx)
                target_node = _match_drawer_account_node(drawer_nodes, spec, max_y=h)
                if target_node:
                    break

        if not target_node:
            ctx.adb(["shell", "input", "keyevent", "4"])
            ctx.wait(2.0)
            you_nodes, _ = _open_youtube_you_tab(ctx)
            you_nodes = you_nodes or []
            continue

        found_in_drawer = True
        _tap_center(ctx, target_node)
        ctx.wait(5.0)
        after_nodes = _dismiss_youtube_promos(ctx, _dump_all_ui_nodes(ctx))
        you_after = (_find_node_band(after_nodes, "You", exact=True, min_y=int(0.78 * h))
                     or _find_node_band(after_nodes, "Library", min_y=int(0.78 * h)))
        if you_after:
            _tap_center(ctx, you_after)
        else:
            ctx.tap_normalized(0.875, 0.90)
        ctx.wait(3.5)
        you_nodes = _dump_all_ui_nodes(ctx)
        if _match_account_node(you_nodes, spec, min_y=0, max_y=int(0.50 * h)):
            return ok(f"switched YouTube account to '{spec['label']}'",
                      {"active_account": spec["label"], "switched": True})

    if not found_in_drawer:
        return fail(f"YouTube account '{spec['label']}' was not found in the phone's Accounts list")
    return fail(f"tapped '{spec['label']}' in Accounts, but could not confirm it on the You tab")


def _v_select_account(p):
    _parse_account_spec(_str(p, "account", 200))


def _r_select_account(ctx, p):
    res = _ensure_youtube_account(ctx, p["account"])
    if res["status"] == "success" and ctx.account_cache is not None:
        spec = _parse_account_spec(p["account"])
        ctx.account_cache["spec"] = spec["key"]
        ctx.account_cache["active"] = res["output"]["active_account"]
    return res


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------
def _v_open_app(p):
    _package(_str(p, "name"))
    _num(p, "verify_s", 0, 30, 6)


def _r_open_app(ctx, p):
    pkg = _package(p["name"])
    res = ctx.adb(["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"])
    if res["returncode"] != 0 or "Events injected: 1" not in res["stdout"]:
        return fail(f"could not launch {pkg}", {"stderr": res["stderr"][:200]})
    verify = _num(p, "verify_s", 0, 30, 6)
    if not verify:
        return ok(f"launched {pkg}")
    end = time.monotonic() + verify
    seen = None
    while time.monotonic() < end:
        seen = foreground_package(ctx)
        if seen is None:
            return ok(f"launched {pkg} (foreground app not verifiable)")
        if seen == pkg:
            return ok(f"{pkg} in foreground")
        ctx.wait(1.0)
    return fail(f"{pkg} launched but focus is {seen}", {"foreground": seen})


def _v_force_stop(p):
    _package(_str(p, "name"))


def _r_force_stop(ctx, p):
    pkg = _package(p["name"])
    res = ctx.adb(["shell", "am", "force-stop", pkg])
    return fail(f"force-stop failed: {res['stderr'][:200]}") if res["returncode"] != 0 else ok(f"stopped {pkg}")


def _v_deep_link(p):
    url = _str(p, "url", 2000)
    if not URL_RE.match(url):
        raise TaskError("'url' must look like scheme://...")
    if p.get("package"):
        _package(_str(p, "package"))


def _r_deep_link(ctx, p):
    args = ["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", gl_adb.shell_quote(p["url"])]
    if p.get("package"):
        args += ["-p", _package(p["package"])]
    res = ctx.adb(args)
    if _adb_error(res):
        return fail("intent was not delivered", {"detail": (res["stdout"] + " " + res["stderr"])[:300]})
    return ok("link opened", {"url": p["url"][:200]})


# ---------------------------------------------------------------------------
# description-link: open a YouTube video, open its description, tap one link, screenshot, go back.
# Safe by default: every tap needs positive confirmation first, and when it cannot get it the task fails without tapping.
# A pre-roll ad covers the title area and has its own "More info" / "Learn more" buttons, so "ad is over" is never assumed
# from an unreadable screen (the UI dump fails on a busy watch page).
# ---------------------------------------------------------------------------
YOUTUBE_URL_RE = re.compile(r"^https://(www\.|m\.)?(youtube\.com|youtu\.be)/\S+$")
CLAIM_RETRIES = 8          # consecutive failed task claims before a worker gives up on its phone
AD_MARKERS = ("sponsored", "skip ad", "visit advertiser", "visit site", "my ad center", "like ad", "share ad",
              "close ad panel", "more info", "book now", "learn more")
SKIP_LABELS = ("skip ad", "skip ads", "skip")


def _desc_link_args(p):
    url, text = p.get("url"), p.get("link_text")
    if p.get("spec") and not (url and text):
        parts = [x.strip() for x in str(p["spec"]).split("|")]   # "video link | link text [| tap height]" (one sheet cell)
        url, text = parts[0], (parts[1] if len(parts) > 1 else "")
    return url, (str(text).strip() if text else text)


def _desc_tap(p):
    """Where to tap the title row, as fractions (x, y) of the screen. YouTube versions differ: on most phones the row sits at
    about (0.636, 0.371); on a newer layout "more" is further right and lower (about 0.76, 0.39). An optional third field of
    `spec` sets it for one run: a height (`... | 0.39`) or `x,y` (`... | 0.76,0.39`); otherwise the `more_x` / `more_y` params."""
    parts = [x.strip() for x in str(p.get("spec") or "").split("|")]
    x, y = _num(p, "more_x", 0, 1, 0.636), _num(p, "more_y", 0, 1, 0.371)
    if len(parts) > 2 and parts[2]:
        nums = [v.strip() for v in parts[2].split(",")]
        try:
            vals = [float(v) for v in nums]
        except ValueError:
            vals = []
        if len(vals) not in (1, 2):
            raise TaskError("the third field of the value (tap position) must be a height such as 0.39, or x,y such as 0.76,0.39")
        if len(vals) == 2:
            x = vals[0]
        y = vals[-1]
        if not (0.2 <= y <= 0.6):
            raise TaskError("the tap height must be between 0.2 and 0.6 of the screen height")
        if not (0.1 <= x <= 0.95):
            raise TaskError("the tap x must be between 0.1 and 0.95 of the screen width")
    return x, y


def _desc_row_y(p):
    return _desc_tap(p)[1]


def _v_description_link(p):
    url, text = _desc_link_args(p)
    if not url or not YOUTUBE_URL_RE.match(str(url)):
        raise TaskError("needs a YouTube video link (https://youtube.com/... or https://youtu.be/...)")
    if not text or not (re.fullmatch(r"#\d{1,2}", text) or 3 <= len(text) <= 200):
        raise TaskError("needs the link text to look for in the description (3-200 characters), or the link's number as #1, #2...: "
                        "'link_text', or 'spec' as 'video link | link text'")
    _num(p, "ad_wait_s", 20, 400, 150)
    _num(p, "ad_blind_wait_s", 15, 120, 50)
    _num(p, "settle_s", 3, 30, 12)
    lo, hi = _num(p, "stay_min_s", 0, 120, 0), _num(p, "stay_max_s", 0, 120, 0)
    if hi < lo:
        raise TaskError("'stay_max_s' must not be smaller than 'stay_min_s'")
    _desc_tap(p)


def _label(node):
    return (node["text"] or node["desc"]).strip()


AD_ZONE_BOTTOM = 530      # px on a 720x1440 screen: a pre-roll ad's controls sit in the player and the panel under it


def _ad_on_screen(nodes):
    """A pre-roll ad (or an ad panel) is on screen. Only the top of the screen counts: an in-feed ad further down the page
    (below the comments) has its own "Sponsored" / "Learn more" but does not cover the title row."""
    return any(m in (n["text"] + " " + n["desc"]).lower()
               for n in nodes if n["bounds"][1] < AD_ZONE_BOTTOM for m in AD_MARKERS)


def _tap_center(ctx, node):
    x1, y1, x2, y2 = node["bounds"]
    return ctx.adb(["shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2)])["returncode"] == 0


def _browse_page(ctx, p):
    """Stay on the opened page for a random time between `stay_min_s` and `stay_max_s` (0 = leave at once), scrolling gently like a
    reader: mostly down, now and then back up, with pauses of varying length. Returns the seconds spent."""
    lo, hi = _num(p, "stay_min_s", 0, 120, 0), _num(p, "stay_max_s", 0, 120, 0)
    if hi <= 0:
        return 0
    total = random.uniform(lo, hi) if hi > lo else lo
    spent = 0.0
    while spent < total:
        pause = min(total - spent, random.uniform(3.5, 8.0))
        ctx.wait(pause)
        spent += pause
        if spent >= total:
            break
        up = random.random() < 0.2
        y1, y2 = (0.45, 0.7) if up else (0.72, random.uniform(0.38, 0.5))
        ctx.swipe_normalized(random.uniform(0.4, 0.6), y1, random.uniform(0.4, 0.6), y2, duration_ms=random.randint(250, 550))
    return int(round(spent))


def _chrome_first_run(ctx):
    """True when Chrome is showing its first-run 'Welcome to Chrome' screen (a link cannot load behind it). Android names the
    screen's activity FirstRunActivity. Never raises: when the answer cannot be read (the phone sometimes refuses the command) it
    says False, i.e. 'not known to be blocked'."""
    try:
        res = ctx.adb(["shell", "dumpsys window | grep -m1 mCurrentFocus"], timeout=30)
    except TaskError:
        return False
    return res["returncode"] == 0 and "firstrun" in res["stdout"].lower()


def _stable_bands(ctx, img, tries=3):
    """Link lines on the sheet, read until two screenshots in a row agree (the sheet may still be settling after it opens)."""
    bands = gl_pixels.link_bands(img)
    for _ in range(tries):
        ctx.wait(1.5)
        again = _look(ctx)
        if again is None:
            break
        nxt = gl_pixels.link_bands(again)
        if len(nxt) == len(bands) and all(abs(a[1] - b[1]) < 0.01 for a, b in zip(bands, nxt)):
            return again, nxt
        img, bands = again, nxt
    return img, bands


def _find_link_number(ctx, img, n, max_scrolls=8):
    """Find the Nth link of the description (counting from the top, across scrolls) and return ((x, y) to tap in the CURRENT view,
    "") or (None, why). The sheet is scrolled down slowly; how far it moved is measured from the screenshots, so a link seen in two
    views is counted once. A collapsed description is expanded on the way: its 'See more' pill is hidden behind the 'Summarize the
    video' pill until the sheet has been scrolled a little, so it is found and tapped in the first scrolled view that shows it."""
    img, bands = _stable_bands(ctx, img)
    known, offset, expanded = [], 0.0, False   # known: global y (px) of every link seen so far, top to bottom
    for step in range(max_scrolls + 1):
        for fx, fy in bands:
            gy = fy * img.h + offset
            if all(abs(gy - k) > 14 for k in known):
                known.append(gy)
        known.sort()
        if not expanded:
            pill = gl_pixels.see_more_button(img)
            if pill is not None:
                expanded = True
                if not ctx.tap_normalized(*pill):
                    return None, "could not tap See more"
                ctx.wait(2.5)
                nxt = _look(ctx)
                if nxt is None or gl_pixels.sheet_tint(nxt) is None:
                    return None, "tapped See more but the description is no longer showing"
                img, bands = nxt, gl_pixels.link_bands(nxt)      # the text above the pill stays put: the offset is unchanged
                continue
        if len(known) >= n:
            want = known[n - 1] - offset
            for fx, fy in bands:
                if abs(fy * img.h - want) <= 14:
                    return (fx, fy), ""
        if step == max_scrolls:
            break
        ctx.swipe_normalized(0.5, 0.76, 0.5, 0.50, duration_ms=900)
        ctx.wait(2)
        nxt = _look(ctx)
        moved = gl_pixels.scroll_offset(img, nxt) if nxt is not None else None
        if not moved:
            return None, f"link #{n} is not in the description (it has {len(known)} link(s))"
        offset += moved
        img, bands = nxt, gl_pixels.link_bands(nxt)
    return None, f"link #{n} was not found after scrolling the description {max_scrolls} times ({len(known)} link(s) seen)"


def _r_description_link(ctx, p):
    url, text = _desc_link_args(p)
    ad_wait = _num(p, "ad_wait_s", 20, 400, 150)
    blind_wait = _num(p, "ad_blind_wait_s", 15, 120, 50)
    settle = _num(p, "settle_s", 3, 30, 12)
    shots = []

    def shot():
        res = _r_screenshot(ctx, {"blockers": False})
        if res["status"] == "success":
            shots.append(res["output"]["path"])

    res = ctx.adb(["shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", gl_adb.shell_quote(url),
                   "-p", "com.google.android.youtube"])
    if _adb_error(res):
        return fail("could not open the video", {"detail": (res["stdout"] + " " + res["stderr"])[:300]})

    # 1) wait for any ad to finish. An ad counts as over only after 3 reads in a row without ad controls, and only once an
    #    ad was seen, or `blind_wait` seconds passed without seeing one. That second rule matters: an ad screen is not always
    #    readable (seen on a newer YouTube layout), so "no ad seen" is not proof of "no ad"; the fallback must outlast a
    #    typical pre-roll (up to ~30 s unskippable). Skip is tapped only on an exact "Skip" label.
    started = time.monotonic()
    end = started + ad_wait
    seen_ad, clear, ad_last = False, 0, False
    # Pixel-verified first: tap Skip until the normal watch page (grey Comments card) is on screen. The UI-dump ad check below
    # cannot see a busy ad screen, which let the description tap land on the ad's "Sponsored" icon (My Ad Center) on 8 Nov.
    ad_info = None
    verified = False        # the watch page is confirmed from pixels: skip the slow UI-dump ad wait
    if _look(ctx) is not None:      # no readable screenshot: keep the UI-dump wait below (never skip blindly here)
        ctx.wait(12)
        cleared = _r_clear_ads(ctx, {"max_wait_s": ad_wait, "basic": True})
        if cleared["status"] != "success":
            shot()
            return fail(f"{cleared['message']}; nothing was tapped", {"screenshots": shots})
        verified = "not verified" not in cleared["message"]
        seen_ad = "after 0 Skip" not in cleared["message"]
        ad_info = cleared.get("output")
    tries = getattr(ctx.transport, "ui_tries", None)
    if tries is not None:
        ctx.transport.ui_tries = 1       # polling: one attempt per read (a failed read on a busy page is slow)
    try:
        while not verified:
            nodes = ui_nodes(ctx)
            ad_last = _ad_on_screen(nodes)
            if ad_last:
                seen_ad, clear = True, 0
                skip = next((n for n in nodes if _label(n).lower() in SKIP_LABELS), None)
                if skip:
                    _tap_center(ctx, skip)
            else:
                clear += 1
            if clear >= 3 and (seen_ad or time.monotonic() - started >= blind_wait):
                break
            if time.monotonic() >= end:
                shot()
                why = "an ad was still on screen" if ad_last else "could not confirm the ad had ended (the screen was not readable)"
                return fail(f"{why} after {int(ad_wait)}s; nothing was tapped", {"screenshots": shots, "ad_seen": seen_ad})
            ctx.wait(2)
    finally:
        if tries is not None:
            ctx.transport.ui_tries = tries

    # 2) never tap outside the YouTube app
    fg = foreground_package(ctx) or ""
    if not fg.startswith("com.google.android.youtube"):
        shot()
        return fail(f"YouTube is not in the foreground ({fg or 'unknown'}); nothing was tapped", {"screenshots": shots})

    # 3) one tap on the title row opens the description
    if not ctx.tap_normalized(*_desc_tap(p)):
        return fail("could not tap the description row")
    ctx.wait(3)

    # 4) confirm the description really opened (and an ad panel did not) before touching anything else. Pixels first: the light-blue
    #    description box is unmistakable, while the UI dump often cannot read a page with a playing video (one node, "Video player").
    by_number = re.fullmatch(r"#(\d{1,2})", text)
    confirmed, ad_opened, wrong_sheet, nodes = False, False, False, []
    img = _look(ctx)
    if img is not None and gl_pixels.description_open(img):
        confirmed = True
        if not by_number:
            tries = getattr(ctx.transport, "ui_tries", None)
            if tries is not None:
                ctx.transport.ui_tries = 1
            try:
                nodes = ui_nodes(ctx)
            finally:
                if tries is not None:
                    ctx.transport.ui_tries = tries
    elif not by_number:
        for _ in range(3):
            nodes = ui_nodes(ctx)
            if _ad_on_screen(nodes):
                ad_opened = True
                break
            if any(_label(n).lower() in ("copy link", "share") for n in nodes) and                     not any(_label(n).lower().startswith("description") for n in nodes):
                wrong_sheet = True       # the tap landed on Share (or similar); close it, never touch anything in it
                break
            if any(_label(n).lower().startswith("description") for n in nodes) or                     any(text.lower() in (n["text"] + " " + n["desc"]).lower() for n in nodes):
                confirmed = True
                break
            ctx.wait(2)
    shot()
    if wrong_sheet:
        ctx.adb(["shell", "input", "keyevent", gl_adb.KEYCODES["back"]])
        return fail("the tap opened the Share sheet, not the description (closed it); set the tap position in the third field, e.g. 0.76,0.39",
                    {"screenshots": shots})
    if ad_opened:
        return fail("an ad panel opened instead of the description; nothing else was tapped", {"screenshots": shots})
    if not confirmed:
        return fail("could not confirm the description opened; the link was not tapped",
                    {"screenshots": shots, "ui_nodes": len(nodes), "labels": [_label(n)[:40] for n in nodes[:12]]})

    # 5) tap the link: by its position in the list (#N, found from the blue link text on the screenshot), or by its text
    if by_number:
        n = int(by_number.group(1))
        target, why = _find_link_number(ctx, img, n)
        if target is None:
            shot()
            return fail(why + "; nothing was tapped", {"screenshots": shots})
        if not ctx.tap_normalized(*target):
            return fail("could not tap the link", {"screenshots": shots})
        ctx.wait(settle)
        landed = foreground_package(ctx) or "unknown"
        after = _look(ctx)
        if landed.startswith("com.google.android.youtube") and after is not None and gl_pixels.sheet_tint(after) is not None:
            shot()
            return fail(f"tapped link #{n} but the description is still showing (the link did not open)", {"screenshots": shots})
    else:
        link = next((n for n in sorted(nodes, key=lambda n: not n["clickable"])
                     if text.lower() in (n["text"] + " " + n["desc"]).lower()), None)
        if link is None:
            readable = any(_label(n) and _label(n).lower() != "video player" for n in nodes)
            hint = "" if readable else (" - this phone's screen text cannot be read while the video plays: give the link's number "
                                        "instead, as '#1' for the first link in the description, '#2' for the second")
            return fail(f"link text '{text[:60]}' was not found in the description{hint}", {"screenshots": shots})
        if not _tap_center(ctx, link):
            return fail("could not tap the link", {"screenshots": shots})
        ctx.wait(settle)
    shot()
    if _chrome_first_run(ctx):
        for _ in range(2):
            ctx.adb(["shell", "input", "keyevent", gl_adb.KEYCODES["back"]])
        return fail("the link opened Chrome's first-run welcome screen, so the page could not load: accept it once by hand on this "
                    "phone (nothing was accepted or tapped)", {"screenshots": shots})
    stayed = _browse_page(ctx, p)
    if stayed:
        shot()
    if not p.get("keep_open"):
        for _ in range(2):                    # leave the link page, then the description
            ctx.adb(["shell", "input", "keyevent", gl_adb.KEYCODES["back"]])
            ctx.wait(1)
    return ok("opened the description link" + (f" and stayed {stayed} s" if stayed else ""),
              {"link_text": text[:80], "ad_seen": seen_ad, "stayed_s": stayed, "ads": ad_info, "opened_in": locals().get("landed", ""),
               "screenshots": shots})


# ---------------------------------------------------------------------------
# webhook: run one of the owner's GeeLark custom automations (RPA task flows) through an n8n webhook.
# The runner POSTs {phone_id, flow, params, ...} to the webhook; the n8n workflow starts the automation with GeeLark's
# "Create custom task" API and answers {"task_id": "<GeeLark task id>"}. The RUNNER then follows that task through GeeLark's
# own "Query task" API until it is completed / failed / cancelled, so the phone is never stopped while the automation is still
# running. The webhook address and token come from the runner's environment, never from the sheet, so a sheet editor cannot
# point the runner (or its token) at another server.
# ---------------------------------------------------------------------------
WEBHOOK_URL_ENV = "GEELARK_N8N_WEBHOOK_URL"
WEBHOOK_TOKEN_ENV = "GEELARK_N8N_WEBHOOK_TOKEN"
WEBHOOK_HEADER_ENV = "GEELARK_N8N_WEBHOOK_HEADER"          # name of the header that carries the token (default X-Webhook-Token)
FLOW_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
GEELARK_TASK_STATUS = {1: "waiting", 2: "in progress", 3: "completed", 4: "failed", 7: "cancelled"}
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]", "::1")


def _webhook_args(p):
    """(flow, params) from `flow` / `params`, or from `spec` = "flow id [| {json params}]" (one sheet cell)."""
    flow, extra = p.get("flow"), p.get("params")
    if p.get("spec") and not flow:
        left, sep, right = str(p["spec"]).partition("|")
        flow = left.strip()
        if sep and right.strip():
            try:
                extra = json.loads(right)
            except ValueError:
                raise TaskError('the part after "|" must be JSON, for example {"Title": "hello"}')
    return (str(flow).strip() if flow else ""), extra


def _v_webhook(p):
    flow, extra = _webhook_args(p)
    if not flow or not FLOW_RE.match(flow):
        raise TaskError("needs the GeeLark flow id (letters, digits, - _ . : only, up to 64 characters): 'flow', or 'spec' as "
                        "'flow id' or 'flow id | {\"Param\": \"value\"}'")
    if extra is not None:
        if not isinstance(extra, dict):
            raise TaskError("the automation parameters must be a JSON object")
        if len(json.dumps(extra)) > 4000:
            raise TaskError("the automation parameters are too long (4000 characters max)")
    _num(p, "max_wait_s", 30, 3600, 600)
    _num(p, "poll_s", 5, 60, 10)
    _num(p, "wait_s", 0, 600, 0)
    if "track" in p and not isinstance(p["track"], bool):
        raise TaskError("'track' must be true or false")


def _webhook_url():
    """The webhook address from the environment: https only (http only for localhost), no credentials inside the URL."""
    from urllib.parse import urlparse
    url = os.environ.get(WEBHOOK_URL_ENV, "").strip()
    if not url:
        return None, f"{WEBHOOK_URL_ENV} is not set on the runner (set it in the environment; never put it in the sheet)"
    try:
        u = urlparse(url)
    except ValueError:
        return None, f"{WEBHOOK_URL_ENV} is not a valid address"
    local = (u.hostname or "") in LOCAL_HOSTS
    if u.scheme != "https" and not (u.scheme == "http" and local):
        return None, f"{WEBHOOK_URL_ENV} must start with https:// (http:// is only allowed for localhost)"
    if not u.hostname or u.username or u.password:
        return None, f"{WEBHOOK_URL_ENV} must be a plain address without a username or password"
    return url, ""


def _post_json(url, payload, headers, timeout=30):
    """POST JSON; returns (http status or 0 on a network error, response text)."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers=dict({"Content-Type": "application/json"}, **headers))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")
    except Exception as e:
        return 0, str(e)


def _find_task_id(body):
    if not isinstance(body, dict):
        return ""
    for src in (body, body.get("data") if isinstance(body.get("data"), dict) else {}):
        for key in ("task_id", "taskId"):
            v = src.get(key)
            if v not in (None, "", False):
                return str(v)
    return ""


def _scrub(text, *secrets):
    text = str(text)
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text


def _query_geelark_task(task_id):
    res = gl_cloud.cloud_api_request("/open/v1/task/query", {"ids": [task_id]}, timeout=30)
    if res.get("status") != "success":
        return None, str(res.get("message") or res.get("code") or "query failed")[:200]
    items = (((res.get("response") or {}).get("data") or {}).get("items")) or []
    return (items[0] if items else {}), ""


def _r_webhook(ctx, p):
    url, why = _webhook_url()
    if not url:
        return fail(why)
    flow, extra = _webhook_args(p)
    phone_id = getattr(ctx, "phone_id", "") or ""
    if not phone_id:
        return fail("this task needs a cloud phone (cloud:<phone id>) so the automation knows which phone to run on")
    max_wait = _num(p, "max_wait_s", 30, 3600, 600)
    poll = _num(p, "poll_s", 5, 60, 10)
    track = p.get("track", True)
    token = os.environ.get(WEBHOOK_TOKEN_ENV, "").strip()
    headers = {}
    if token:
        headers[os.environ.get(WEBHOOK_HEADER_ENV, "").strip() or "X-Webhook-Token"] = token
    payload = {"event": "geelark-automation", "task_id": ctx.task_id, "run_id": ctx.run_id, "phone_id": phone_id,
               "flow": flow, "params": extra or {}}
    status, text = _post_json(url, payload, headers, timeout=30)
    if status == 0:
        return fail("could not reach the webhook: " + _scrub(text, token, url)[:200])
    body = {}
    try:
        body = json.loads(text)
    except ValueError:
        pass
    if not (200 <= status < 300):
        return fail(f"the webhook answered HTTP {status}: " + _scrub(text, token, url)[:200])
    reply_state = str(body.get("status", "")).lower() if isinstance(body, dict) else ""
    if reply_state in ("failed", "error") or (isinstance(body, dict) and body.get("ok") is False):
        msg = body.get("message") or body.get("error") or "the workflow reported a failure"
        return fail("the webhook workflow failed: " + _scrub(msg, token, url)[:200])
    task_id = _find_task_id(body)
    if not track:
        if float(p.get("wait_s", 0) or 0):
            ctx.wait(float(p["wait_s"]))
        return ok("webhook accepted (not tracked: the phone is stopped as soon as the task list ends)", {"geelark_task_id": task_id})
    if not task_id:
        return fail('the webhook did not return a task id. Make the workflow answer {"task_id": "<GeeLark taskId>"} so the runner '
                    "can wait for the automation to finish (otherwise the phone would be stopped under it).")
    # follow the GeeLark task until it ends; never stop the phone while it is still running
    started = time.monotonic()
    limit = min(ctx.deadline - 5, started + max_wait)
    bad_polls, last = 0, ""
    while True:
        item, err = _query_geelark_task(task_id)
        if item is None:
            bad_polls += 1
            last = err
            if bad_polls >= 6:
                return fail(f"could not read GeeLark task {task_id}: {last}", {"geelark_task_id": task_id})
        else:
            bad_polls = 0
            code = item.get("status")
            if code == 3:
                return ok("GeeLark automation completed", {"geelark_task_id": task_id, "cost_s": item.get("cost")})
            if code in (4, 7):
                what = GEELARK_TASK_STATUS.get(code, "ended")
                desc = str(item.get("failDesc") or "").strip()
                fcode = item.get("failCode")
                return fail(f"GeeLark automation {what}" + (f": {desc}" if desc else "") + (f" (code {fcode})" if fcode else ""),
                            {"geelark_task_id": task_id})
        if time.monotonic() + poll >= limit:
            break
        time.sleep(poll)
    try:                                     # do not leave it running on a phone we are about to stop
        gl_cloud.cloud_api_request("/open/v1/task/cancel", {"ids": [task_id]}, timeout=30)
        tail = "; the task was cancelled"
    except Exception:
        tail = "; cancelling it failed, check GeeLark"
    return fail(f"GeeLark automation did not finish within {int(max_wait)} s (last status: "
                f"{GEELARK_TASK_STATUS.get((item or {}).get('status'), 'unknown')}){tail}", {"geelark_task_id": task_id})


def _v_key(p):
    name = _str(p, "name").lower()
    if name not in gl_adb.KEYCODES:
        raise TaskError(f"unknown key '{name}'. Allowed: {', '.join(sorted(gl_adb.KEYCODES))}")
    _num(p, "repeat", 1, 10, 1)


def _r_key(ctx, p):
    code = gl_adb.KEYCODES[p["name"].lower()]
    for _ in range(int(_num(p, "repeat", 1, 10, 1))):
        res = ctx.adb(["shell", "input", "keyevent", code])
        if res["returncode"] != 0:
            return fail(f"keyevent failed: {res['stderr'][:200]}")
        ctx.wait(0.15)
    return ok(f"pressed {p['name']}")


def _v_tap(p):
    _num(p, "x", 0, 1, required=True)
    _num(p, "y", 0, 1, required=True)


# Human-like variation, set per run from the Settings tab (0 = exact). Fixed coordinates and fixed waits repeated on every
# phone are an easy bot signature.
_WAIT_JITTER = 0.0     # fraction: a wait of 10 s becomes 7-13 s at 0.3
_TAP_JITTER = 0.0      # fraction of the screen size added to or removed from a tap position


def _r_tap(ctx, p):
    x, y = float(p["x"]), float(p["y"])
    if _TAP_JITTER:
        x = min(1.0, max(0.0, x + random.uniform(-_TAP_JITTER, _TAP_JITTER)))
        y = min(1.0, max(0.0, y + random.uniform(-_TAP_JITTER, _TAP_JITTER)))
    hit = ctx.tap_normalized(x, y)
    return ok("tapped", hit) if hit else fail("tap failed (could not read screen size or send input)")


def _v_swipe(p):
    for k in ("x1", "y1", "x2", "y2"):
        _num(p, k, 0, 1, required=True)
    _num(p, "duration_ms", 50, 3000, 300)


def _r_swipe(ctx, p):
    hit = ctx.swipe_normalized(p["x1"], p["y1"], p["x2"], p["y2"], duration_ms=int(_num(p, "duration_ms", 50, 3000, 300)))
    return ok("swiped", hit) if hit else fail("swipe failed (could not read screen size or send input)")


def _v_type(p):
    text = _str(p, "text")
    if not all(32 <= ord(c) < 127 for c in text):
        raise TaskError("'text' must be printable ASCII (adb 'input text' cannot send other characters)")


def _r_type(ctx, p):
    # `input text` treats %s as a space; quote the whole argument for the device shell.
    res = ctx.adb(["shell", "input", "text", gl_adb.shell_quote(p["text"].replace(" ", "%s"))])
    if res["returncode"] != 0:
        return fail(f"typing failed: {res['stderr'][:200]}")
    if p.get("enter"):
        ctx.adb(["shell", "input", "keyevent", gl_adb.KEYCODES["enter"]])
    return ok(f"typed {len(p['text'])} characters")


def _v_sleep(p):
    _num(p, "seconds", 0, MAX_SLEEP_S, required=True)


def _r_sleep(ctx, p):
    secs = float(p["seconds"])
    if _WAIT_JITTER and secs > 0:
        secs = max(0.0, secs * random.uniform(1 - _WAIT_JITTER, 1 + _WAIT_JITTER))
        ctx.wait(secs)
        return ok(f"slept {secs:.0f}s (varied)")
    ctx.wait(secs)
    return ok(f"slept {p['seconds']}s")


# ---------------------------------------------------------------------------
# Blocker detection. A task can "succeed" while the phone shows a wall: a bot check, "Video unavailable", Chrome's first-run
# page. Those screens are static, so the UI dump can usually read them; a healthy playing video cannot be read at all.
# So the rule is: a blocker is reported only on positive evidence (a known phrase on a readable screen). An unreadable
# screen is never treated as a blocker, and never as proof that all is well either.
# ---------------------------------------------------------------------------
BLOCKERS = (
    ("bot check", ("not a bot", "unusual traffic", "i'm not a robot", "captcha", "verify you are human", "verify you're human")),
    ("video unavailable", ("video unavailable", "this content isn't available", "this video isn't available",
                           "video isn't available", "this video is unavailable", "content unavailable")),
    ("Chrome first-run screen", ("welcome to chrome", "accept & continue")),
    ("Google verification prompt", ("verify it's you", "verify your identity", "verify your phone number",
                                    "get a verification code", "couldn't sign you in")),
    ("account problem", ("account has been disabled", "account has been suspended", "account has been terminated",
                         "account is disabled")),
    ("age check", ("confirm your age", "age-restricted")),
    ("app error", ("something went wrong", "an error occurred", "playback error", "can't play this video")),
    ("no connection", ("no internet connection", "you're offline", "check your connection")),
)


def find_blocker(nodes):
    """(kind, text on screen) for the first blocker phrase found among UI nodes, else None."""
    for node in nodes:
        label = (node["text"] + " " + node["desc"]).lower().replace("\u2019", "'").replace("\u2018", "'")
        if not label.strip():
            continue
        for kind, phrases in BLOCKERS:
            if any(ph in label for ph in phrases):
                return kind, (node["text"] or node["desc"]).strip()[:80]
    return None


def _read_screen_once(ctx):
    """One quick read of the screen (a failed read on a busy page is slow, so no retries). [] when it cannot be read."""
    tries = getattr(ctx.transport, "ui_tries", None)
    if tries is not None:
        ctx.transport.ui_tries = 1
    try:
        return ui_nodes(ctx)
    finally:
        if tries is not None:
            ctx.transport.ui_tries = tries


def _v_screenshot(p):
    if "blockers" in p and not isinstance(p["blockers"], bool):
        raise TaskError("'blockers' must be true or false")


def _r_screenshot(ctx, p):
    res = ctx.transport.screenshot()
    data = res["stdout"] or b""
    ext = "png" if data.startswith(b"\x89PNG") else ("jpg" if data.startswith(b"\xff\xd8\xff") else None)
    if res["returncode"] != 0 or not ext:
        return fail("screenshot failed", {"stderr": str(res["stderr"])[:200]})
    os.makedirs(ctx.shots_dir, exist_ok=True)
    ctx._shots += 1
    suffix = "" if ctx._shots == 1 else f"-{ctx._shots}"   # a flow can take several; do not overwrite the first
    name = SAFE_NAME_RE.sub("_", f"{ctx.task_id}-{ctx.device}") + suffix + "." + ext
    path = os.path.join(ctx.shots_dir, name)
    with open(path, "wb") as f:
        f.write(data)
    host = getattr(ctx.transport, "last_download_host", None)
    out = {"path": path, "bytes": len(data), **({"download_host": host} if host else {})}
    if p.get("blockers", True):                      # a screenshot that shows a wall is a failed task, not a success
        hit = find_blocker(_read_screen_once(ctx))
        if hit:
            out["blocker"] = hit[0]
            return fail(f"screenshot saved, but the screen shows a blocker: {hit[0]} ({hit[1]!r})", out)
    return ok("screenshot saved", out)


def _v_ui_text(p):
    _str(p, "text", 200)
    _num(p, "timeout", 0, 120, None)
    _num(p, "index", 0, 50, 0)


def _ui_text_action(ctx, p, click, default_timeout):
    timeout = _num(p, "timeout", 0, 120, default_timeout)
    index = int(_num(p, "index", 0, 50, 0))
    absent = bool(p.get("absent"))
    end = time.monotonic() + timeout
    while True:
        nodes = ui_nodes(ctx)
        node = find_ui_node(nodes, p["text"], index)
        if absent:
            if node is None and nodes:
                return ok(f"'{p['text']}' is not on screen")
        elif node:
            if not click:
                return ok(f"'{p['text']}' is on screen")
            x1, y1, x2, y2 = node["bounds"]
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            res = ctx.adb(["shell", "input", "tap", str(cx), str(cy)])
            if res["returncode"] != 0:
                return fail(f"tap failed: {res['stderr'][:200]}")
            return ok(f"clicked '{p['text']}'", {"coords": [cx, cy]})
        if time.monotonic() >= end:
            if p.get("optional") and not absent:
                return ok(f"'{p['text']}' not shown (optional, skipped)")
            what = "still on screen" if absent else "not found on screen"
            return fail(f"'{p['text']}' {what}", {"nodes_seen": len(nodes)})
        ctx.wait(1.5)


def _r_click_text(ctx, p):
    return _ui_text_action(ctx, p, click=True, default_timeout=0)


def _r_wait_text(ctx, p):
    return _ui_text_action(ctx, p, click=bool(p.get("click")), default_timeout=15)


def _r_assert_text(ctx, p):
    return _ui_text_action(ctx, p, click=False, default_timeout=0)


def _v_check(p):
    pass


def _r_check(ctx, p):
    state = ctx.state()
    if state != "device":
        return fail(f"device state: {state}")
    model = ctx.adb(["shell", "getprop", "ro.product.model"], timeout=8)["stdout"]
    return ok("device online", {"model": model[:60], "foreground": foreground_package(ctx)})


# ---------------------------------------------------------------------------
# Recipes: one task that likes and/or comments on a video. The Library tasks "Like video", "Comment on video" and
# "Like + comment on video" are `flow` tasks with {"recipe": ..., "spec": "{value}"}; the sheet's value cell holds
# "video link" (like) or "video link | comment text" (comment, like + comment). So one task can be given to any phone
# or group, and each phone can get its own comment. Positions are fractions of a 720x1440 screen, proven on P20.
# ---------------------------------------------------------------------------
RECIPES = ("like", "comment", "like_comment")
YT_ID_RE = re.compile(r"(?:youtu\.be/|[?&]v=|/shorts/|/embed/)([A-Za-z0-9_-]{11})")
MAX_COMMENT_CHARS = 300
_TAP_SKIP = (0.894, 0.214)        # YouTube's Skip button
_TAP_LIKE = (0.486, 0.446)        # thumbs-up under the player
_TAP_COMMENT_BOX = (0.5, 0.566)   # the "Comment..." box
_TAP_SEND = (0.917, 0.401)        # red Send arrow in the comment composer


def recipe_steps(p):
    """Expand {"recipe": ..., "spec": "link | comment"} into flow steps. Raises TaskError on a bad recipe, link or comment."""
    recipe = str(p.get("recipe") or "").strip().lower()
    if recipe not in RECIPES:
        raise TaskError(f"recipe must be one of {', '.join(RECIPES)}")
    link, _, comment = str(p.get("spec") or "").partition("|")
    link, comment = link.strip(), comment.strip()
    m = YT_ID_RE.search(link)
    if not m:
        raise TaskError("the value needs a YouTube video link" + (" before the | and the comment" if recipe != "like" else ""))
    if recipe != "like":
        if len(comment) < 3:
            raise TaskError("the value needs the comment after the |, like: https://youtu.be/ID | Great video, ...")
        if len(comment) > MAX_COMMENT_CHARS:
            raise TaskError(f"comment longer than {MAX_COMMENT_CHARS} characters")
        _v_type({"text": comment})                     # printable ASCII only
    tap = lambda xy, **kw: dict({"action": "tap", "x": xy[0], "y": xy[1]}, **kw)
    wait = lambda s: {"action": "sleep", "seconds": s}
    # clear-ads keeps tapping Skip until the normal watch page is really showing, and fails (tapping nothing else) if it
    # never does. tap-like and send-comment look at the screen before and after, so a step only counts when it worked.
    steps = [{"action": "deep-link", "url": "https://www.youtube.com/watch?v=" + m.group(1),
              "package": "com.google.android.youtube"},
             wait(12), {"action": "clear-ads", "max_wait_s": 150, "blind_fallback": True}]
    if recipe in ("like", "like_comment"):
        steps += [{"action": "tap-like", "engage": "like"}, wait(3), {"action": "screenshot"}]            # proof: thumb filled
    if recipe in ("comment", "like_comment"):
        steps += [tap(_TAP_COMMENT_BOX, engage="comment_open"), wait(3),
                  {"action": "type", "text": comment, "engage": "comment_type"}, wait(2),
                  {"action": "send-comment", "retries": 1, "engage": "comment_send"}, {"action": "screenshot"}]   # proof
        # No "Newest" tap here. With the comments panel closed that spot is the Subscribe button, and a batch did
        # subscribe a phone to a channel that way. Posted comments are checked separately, looking before any tap.
    steps.append({"action": "force-stop", "name": "youtube"})
    return steps


def _flow_steps(p):
    return p["steps"] if p.get("steps") is not None else recipe_steps(p)


def _v_flow(p):
    steps = p.get("steps")
    if steps is None and p.get("recipe") is not None:
        steps = recipe_steps(p)
    if not isinstance(steps, list) or not steps:
        raise TaskError("'steps' must be a non-empty list")
    if len(steps) > MAX_STEPS:
        raise TaskError(f"at most {MAX_STEPS} steps")
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise TaskError(f"step {i} must be an object")
        act = str(step.get("action") or "").lower()
        if act not in ACTIONS or act == "flow":
            raise TaskError(f"step {i}: action '{act}' not allowed in a flow")
        try:
            ACTIONS[act]["validate"](step)
        except TaskError as e:
            raise TaskError(f"step {i} ({act}): {e}")


_GUARD = None          # the run's EngagementGuard, set by run_bulk; steps tagged "engage" are checked against it


def _r_flow(ctx, p):
    results = []
    guard = _GUARD
    sent = False                 # a comment was really sent in this flow
    engaged = skipped = 0
    for i, step in enumerate(_flow_steps(p), 1):
        act = step["action"].lower()
        kind = step.get("engage")
        if guard and kind in ENGAGE_KINDS:
            why = guard.check(ctx.device, kind, step.get("text"))
            if why:
                skipped += 1
                results.append({"step": i, "action": act, "status": "skipped", "message": "skipped (account safety): " + why})
                continue
        res = ACTIONS[act]["run"](ctx, step)
        results.append({"step": i, "action": act, "status": res["status"], "message": res["message"]})
        if res["status"] == "success" and kind in ENGAGE_KINDS:
            if guard:
                guard.record(ctx.device, kind)
            if kind in ("like", "comment_send"):
                engaged += 1
            if kind == "comment_send":
                sent = True
        if res["status"] != "success" and not p.get("continue_on_error"):
            return fail(f"step {i} ({act}) failed: {res['message']}", results)
    failed = [r for r in results if r["status"] not in ("success", "skipped")]
    if failed:
        return fail(f"{len(failed)} step(s) failed", results)
    done = sum(1 for r in results if r["status"] == "success")
    if skipped and not engaged:
        return {"status": "skipped", "message": f"nothing posted: {skipped} step(s) skipped for account safety "
                                                "(daily limit reached or comment already used)", "output": results}
    note = f", {skipped} skipped for account safety" if skipped else ""
    return ok(f"{done} steps completed{note}", results)


# ---------------------------------------------------------------------------------------------------------------
# Verified YouTube steps. They read the screenshot (see gl_pixels.py) instead of tapping blind. If a screenshot cannot be taken
# or decoded they fall back to the old blind tap and say so in their message ("could not read the screen").
# ---------------------------------------------------------------------------------------------------------------
def _look(ctx):
    """The current screen decoded for the pixel probes, or None when it cannot be captured or read."""
    try:
        res = ctx.transport.screenshot()
    except Exception:
        return None
    if res.get("returncode") != 0 or not res.get("stdout"):
        return None
    return gl_pixels.decode_png(res["stdout"])


def _do_tap(ctx, x, y):
    return ACTIONS["tap"]["run"](ctx, {"x": x, "y": y})


def _v_none(p):
    pass


def _v_clear_ads(p):
    _num(p, "max_wait_s", 10, 400, 150)
    _num(p, "max_rounds", 1, 20, 6)
    _num(p, "gap_s", 2, 20, 8)


def _wait_out_ads(ctx, p):
    """Wait for the ads in front of a video to end, for as long as `max_wait_s` (default 150), then report. It looks at the screen
    again and again: when the watch page shows it is done; when a Skip pill is really there (same pill in two screenshots in a
    row, see gl_pixels.skip_button) it taps it once and looks again, which handles chains of several ads; with no Skip pill
    (an unskippable ad, or the five seconds before Skip appears) it just waits and looks. It never taps anywhere else, because a
    tap on an ad opens the advertiser's page. Fails, tapping nothing, when the screen stops changing and is not the watch page
    (an error screen, a stuck ad) or when the time is up."""
    limit = _num(p, "max_wait_s", 10, 400, 150)
    ready = gl_pixels.watch_page_basic if p.get("basic") else gl_pixels.watch_page_ready
    start, waited = time.monotonic(), 0.0
    skips = polls = same = 0
    prev = last_sig = None

    def clock():
        return max(time.monotonic() - start, waited)      # real time, or the scripted waits when time is faked

    while True:
        img = _look(ctx)
        if img is None:
            if polls == 0 and p.get("blind_fallback"):         # recipes only: the old fixed taps, labelled "not verified"
                return _r_clear_ads(ctx, {"max_rounds": 6, "gap_s": 8, "basic": p.get("basic")})
            return fail("could not read the screen to tell whether an ad is playing; nothing was tapped",
                        {"skips": skips, "polls": polls})
        polls += 1
        out = {"skips": skips, "polls": polls, "waited_s": int(clock())}
        if ready(img):
            return ok(f"watch page ready after {skips} Skip tap(s) in {int(clock())}s", out)
        if clock() >= limit:
            return fail(f"the watch page did not appear within {int(limit)}s ({skips} Skip tap(s)): an ad or an error screen is "
                        "still covering it", out)
        btn = gl_pixels.skip_button(img, prev)
        sig = gl_pixels.frame_signature(img)
        if btn:
            hit = _do_tap(ctx, *btn)
            if hit["status"] != "success":
                return hit
            skips += 1
            same, prev, last_sig = 0, None, None
            ctx.wait(3)
            waited += 3
            continue
        same = same + 1 if sig == last_sig else 0
        if same >= 3:
            return fail("the screen has stopped changing and it is not the watch page (an error screen or a stuck ad); nothing "
                        "was tapped", out)
        prev, last_sig = img, sig
        gap = random.uniform(4.0, 6.0)
        ctx.wait(gap)
        waited += gap


def _r_clear_ads(ctx, p):
    """Get past the ads to the normal watch page (the grey Comments card is visible). With `max_wait_s` it waits ads out and taps
    a verified Skip pill (_wait_out_ads); without it, the older fixed rounds of Skip taps. Fails if the page never shows."""
    if "max_wait_s" in p:
        return _wait_out_ads(ctx, p)
    rounds, gap, taps = int(_num(p, "max_rounds", 1, 20, 6)), _num(p, "gap_s", 2, 20, 8), 0
    for i in range(rounds + 1):
        img = _look(ctx)
        if img is None:                                    # cannot look: the old fixed sequence, honestly labelled
            for _ in range(min(3, rounds)):
                hit = _do_tap(ctx, *_TAP_SKIP)
                if hit["status"] != "success":
                    return hit
                ctx.wait(10)
            return ok("could not read the screen: tapped Skip 3 times blindly (not verified)")
        if (gl_pixels.watch_page_basic if p.get("basic") else gl_pixels.watch_page_ready)(img):
            return ok(f"watch page ready after {taps} Skip tap(s)")
        if i == rounds:
            break
        hit = _do_tap(ctx, *_TAP_SKIP)
        if hit["status"] != "success":
            return hit
        taps += 1
        _r_sleep(ctx, {"seconds": gap})
    return fail(f"the watch page did not appear after {taps} Skip tap(s): an ad or an error screen is still covering it")


def _r_tap_like(ctx, p):
    """Tap Like once, only on the watch page and only if the video is not already liked, then confirm the thumb filled.
    Never taps twice: a second tap would un-like."""
    before = _look(ctx)
    if before is not None:
        if not gl_pixels.watch_page_ready(before):
            return fail("the watch page is not showing (an ad or another screen is on top): did not tap Like")
        if gl_pixels.like_state(before) == "filled":
            return ok("already liked, so Like was not tapped (a second tap would un-like)")
    hit = _do_tap(ctx, *_TAP_LIKE)
    if hit["status"] != "success":
        return hit
    _r_sleep(ctx, {"seconds": 4})
    after = _look(ctx)
    if before is None or after is None:
        return ok("tapped Like (could not read the screen to confirm)")
    state = gl_pixels.like_state(after)
    if state == "outline":                                  # maybe just slow: look once more before calling it
        _r_sleep(ctx, {"seconds": 4})
        again = _look(ctx)
        state = gl_pixels.like_state(again) if again is not None else "unknown"
    if state == "filled":
        return ok("like confirmed (the thumb is filled)")
    if state == "outline":
        return fail("Like was tapped but the thumb is still empty (not signed in, or the button moved)")
    return ok("tapped Like (the screen was unclear, so it is not confirmed)")


def _v_send_comment(p):
    _num(p, "retries", 0, 2, 1)


def _r_send_comment(ctx, p):
    """Find the red Send arrow on screen, tap exactly there, and confirm the comment went (the arrow disappears). Sends nothing
    if the arrow is not visible (the box did not open or nothing was typed). A retry is safe: an unsent draft cannot double-post,
    and the check waits for a slow post before it retries."""
    retries = int(_num(p, "retries", 0, 2, 1))
    img = _look(ctx)
    if img is None:
        hit = _do_tap(ctx, *_TAP_SEND)
        if hit["status"] != "success":
            return hit
        _r_sleep(ctx, {"seconds": 6})
        return ok("tapped Send at the usual spot (could not read the screen to confirm)")
    blob = gl_pixels.red_blob(img)
    if blob is None:
        return fail("the Send arrow is not visible: the comment box did not open or nothing was typed. Nothing was sent")
    for attempt in range(retries + 1):
        hit = _do_tap(ctx, blob[0], blob[1])
        if hit["status"] != "success":
            return hit
        for wait_s in (6, 5):                               # a slow post gets time before it counts as failed
            _r_sleep(ctx, {"seconds": wait_s})
            img = _look(ctx)
            if img is None:
                return ok("tapped Send (could not read the screen to confirm)")
            now = gl_pixels.red_blob(img)
            if now is None:
                return ok("comment sent (the Send arrow is gone)" + (f" after {attempt} retry" if attempt else ""))
        blob = now
    return fail("the comment is still in the box after Send, so it was not posted")


# ---------------------------------------------------------------------------------------------------------------
# Player controls for testing: pause, play, seek forward. Plain steps you queue yourself, each checked on screen. Pause and play use
# Android's media keys (a tap on the player only shows the controls, which fade before a screenshot can see them); the check is the
# red progress line under the player: it stops while paused and creeps forward while playing. Seek double-taps the right side of the
# player (YouTube jumps 10 s per double tap) and checks the line moved.
# ---------------------------------------------------------------------------------------------------------------
_KEY_PAUSE, _KEY_PLAY = "127", "126"
_PROGRESS_EPS = 0.002              # the line moves about 0.2% of the width per second on a 5-minute video


def _progress(ctx):
    img = _look(ctx)
    return gl_pixels.progress_fraction(img) if img is not None else None


def _on_watch_page(ctx):
    """None = could not read the screen, True / False = the normal watch page is / is not showing."""
    img = _look(ctx)
    return None if img is None else gl_pixels.watch_page_basic(img)


def _media_key(ctx, key):
    res = ctx.adb(["shell", "input", "keyevent", key])
    return None if not _adb_error(res) else fail("the key press was not delivered", {"detail": (res["stdout"] + res["stderr"])[:200]})


def _r_pause_video(ctx, p):
    seen = _on_watch_page(ctx)
    if seen is None:
        return fail("could not read the screen; nothing was sent")
    if not seen:
        return fail("the watch page is not showing (an ad or another screen is on top): did not pause")
    bad = _media_key(ctx, _KEY_PAUSE)
    if bad:
        return bad
    _r_sleep(ctx, {"seconds": 2})
    a = _progress(ctx)
    _r_sleep(ctx, {"seconds": 4})
    b = _progress(ctx)
    if a is None or b is None:
        return ok("sent Pause (the progress line could not be read, so it is not confirmed)")
    if abs(b - a) <= _PROGRESS_EPS:
        return ok(f"paused: the progress line stopped at {b * 100:.0f}%", {"progress": round(b, 4)})
    return fail("Pause was sent but the video is still playing (the progress line kept moving)")


def _r_play_video(ctx, p):
    # A paused video often gets YouTube's own "Sponsored" panel under the player, which is not the normal watch page, so Play only
    # needs the red progress line to be visible (an ad's line is yellow). Pressing Play with nothing to play does no harm.
    img = _look(ctx)
    if img is None:
        return fail("could not read the screen; nothing was sent")
    if not (gl_pixels.watch_page_basic(img) or gl_pixels.progress_fraction(img) is not None):
        return fail("no video player with a progress line is showing (an ad or another screen is on top): did not press Play")
    bad = _media_key(ctx, _KEY_PLAY)
    if bad:
        return bad
    _r_sleep(ctx, {"seconds": 2})
    a = _progress(ctx)
    _r_sleep(ctx, {"seconds": 4})
    b = _progress(ctx)
    if a is None or b is None:
        return ok("sent Play (the progress line could not be read, so it is not confirmed)")
    if b - a > _PROGRESS_EPS:
        return ok(f"playing: the progress line moved from {a * 100:.0f}% to {b * 100:.0f}%", {"progress": round(b, 4)})
    return fail("Play was sent but the progress line did not move (the video is paused, buffering or over)")


def _v_seek_video(p):
    _num(p, "seconds", 5, 120, 30)


def _r_seek_video(ctx, p):
    """Jump forward by about `seconds` (default 30, in steps of 10: one double tap each) and check the progress line moved on."""
    taps = max(1, int(round(_num(p, "seconds", 5, 120, 30) / 10.0)))
    seen = _on_watch_page(ctx)
    if seen is None:
        return fail("could not read the screen; nothing was sent")
    if not seen:
        return fail("the watch page is not showing (an ad or another screen is on top): did not seek")
    before = _progress(ctx)
    for _ in range(taps):
        if not ctx.double_tap_normalized(0.85, 0.17):
            return fail("could not send the double tap")
        _r_sleep(ctx, {"seconds": 1.2})
    _r_sleep(ctx, {"seconds": 1})
    after = _progress(ctx)
    if before is None or after is None:
        return ok(f"double-tapped forward {taps} time(s) (the progress line could not be read, so it is not confirmed)")
    if after - before >= 0.003:
        return ok(f"jumped forward: the progress line moved from {before * 100:.0f}% to {after * 100:.0f}%",
                  {"from": round(before, 4), "to": round(after, 4), "double_taps": taps})
    return fail("the double tap did not move the progress line (the video may be over, or the screen was not the player)")


# ---------------------------------------------------------------------------------------------------------------
# ready-check: a read-only checklist for one phone, so problems are found before a run instead of in the middle of it. It reports
# whether YouTube and Chrome are installed, how many Google accounts are signed in (a COUNT, never a name), which keyboard is on,
# whether Chrome still shows its first-run welcome screen, and whether YouTube can reach the internet. It never accepts, signs in or
# types anything. `fix_keyboard: true` is the one optional change: it switches the keyboard to Gboard (English).
# ---------------------------------------------------------------------------------------------------------------
_GBOARD = "com.google.android.inputmethod.latin"


def _sh(ctx, cmd, timeout=30):
    res = ctx.adb(["shell", cmd], timeout=timeout)
    return res["stdout"].strip() if res["returncode"] == 0 else ""


def _v_ready_check(p):
    pass


def _r_ready_check(ctx, p):
    facts, issues = {}, []
    facts["model"] = _sh(ctx, "getprop ro.product.model")[:40]
    pk = _sh(ctx, "pm list packages | grep -E 'com.google.android.youtube|com.android.chrome|" + _GBOARD + "'")
    has_yt, has_chrome, has_gboard = "com.google.android.youtube" in pk, "com.android.chrome" in pk, _GBOARD in pk
    facts["youtube_installed"], facts["chrome_installed"] = has_yt, has_chrome
    if not has_yt:
        issues.append("YouTube is not installed")
    raw = _sh(ctx, "dumpsys account | grep 'Account {' | grep -c 'type=com.google'")
    accounts = int(raw) if raw.isdigit() else None
    facts["google_accounts"] = accounts
    if accounts == 0:
        issues.append("no Google account is signed in on the phone")
    ime = _sh(ctx, "settings get secure default_input_method")
    facts["keyboard"] = ime.split("/")[0][:60] if ime else None
    if ime and _GBOARD not in ime:
        if p.get("fix_keyboard") and has_gboard:
            _sh(ctx, f"ime enable {_GBOARD}/com.android.inputmethod.latin.LatinIME")
            _sh(ctx, f"ime set {_GBOARD}/com.android.inputmethod.latin.LatinIME")
            now = _sh(ctx, "settings get secure default_input_method")
            facts["keyboard"] = now.split("/")[0][:60]
            if _GBOARD in now:
                facts["keyboard_fixed"] = True
            else:
                issues.append("could not switch the keyboard to Gboard")
        else:
            issues.append(f"the keyboard is not Gboard ({facts['keyboard']}): typed comments would come out wrong")
    if has_chrome and p.get("chrome", True):
        _sh(ctx, "monkey -p com.android.chrome -c android.intent.category.LAUNCHER 1")
        _r_sleep(ctx, {"seconds": 6})
        focus = _sh(ctx, "dumpsys window | grep -m1 mCurrentFocus")
        _sh(ctx, "am force-stop com.android.chrome")
        pending = ("firstrun" in focus.lower()) if focus else None
        facts["chrome_welcome_pending"] = pending
        if pending:
            issues.append("Chrome's welcome screen is not accepted yet (accept it once by hand)")
    if has_yt and p.get("internet", True):
        _sh(ctx, "monkey -p com.google.android.youtube -c android.intent.category.LAUNCHER 1")
        _r_sleep(ctx, {"seconds": 10})
        img = _look(ctx)
        if img is None:
            facts["internet"] = None
        else:
            offline = gl_pixels.offline_screen(img)
            facts["internet"] = not offline
            if offline:
                issues.append("no internet: YouTube shows 'Connect to the internet' (check the phone's proxy)")
        _sh(ctx, "am force-stop com.google.android.youtube")
    if issues:
        return fail(f"{len(issues)} problem(s): " + "; ".join(issues), facts)
    return ok("ready: YouTube, Google account, keyboard, Chrome and internet all look fine", facts)


def _v_trial_signup(p):
    url = _str(p, "offer_url", max_len=1000, required=True)
    head = url.split("|", 1)[0].strip()
    if not head.startswith(("http://", "https://")):
        raise TaskError("'offer_url' must start with https:// or http:// (or 'https://youtube_link | #N')")
    if "|" in url:
        _v_description_link({"spec": url})
    for opt_k in ("email", "mail_password", "site_password", "full_name", "company", "phone_number",
                  "success_text", "otp_inbox", "imap_host", "imap_user"):
        if opt_k in p and p[opt_k] is not None:
            val = _str(p, opt_k, max_len=240, required=False)
            if opt_k in ("email", "site_password", "full_name", "company", "imap_host", "imap_user") and val and not all(32 <= ord(c) < 127 for c in val):
                raise TaskError(f"{opt_k!r} must be printable ASCII")
    if "otp_timeout_s" in p and p["otp_timeout_s"] not in ("", None):
        _num(p, "otp_timeout_s", 5, 180)
    if "imap_port" in p and p["imap_port"] not in ("", None):
        _num(p, "imap_port", 1, 65535)
    if "dwell_s" in p and p["dwell_s"] not in ("", None):
        _num(p, "dwell_s", 0, 60)
    for id_k in ("trial_id", "handoff_id"):
        if id_k in p and p[id_k] not in ("", None):
            _num(p, id_k, 0, 1000000000)
    for b_key in ("cleanup", "human_typing", "auto_phone", "google_sso", "visual_gate_check", "resume_session"):
        if b_key in p and not isinstance(p[b_key], bool):
            raise TaskError(f"{b_key!r} must be true or false")


def _r_trial_signup(ctx, p):
    """End-to-end trial signup + mail.tm / IMAP OTP / Google SSO verification. Stops immediately on any human verification gate."""
    is_cloud = isinstance(ctx.transport, gl_transport.ApiTransport)
    offer_url = str(p.get("offer_url") or "").strip()
    email = str(p.get("email") or "").strip()
    mail_pw = str(p.get("mail_password") or "").strip()
    otp_inbox = str(p.get("otp_inbox") or "mail.tm").strip().lower()
    is_google_sso = otp_inbox in ("google_sso", "google") or p.get("google_sso") is True
    is_imap = otp_inbox in ("imap", "outlook", "gmail", "fastmail")
    site_pw = str(p.get("site_password") or mail_pw or ("Tr!" + secrets.token_urlsafe(8)[:10] + "9")).strip()
    full_name = str(p.get("full_name") or "Alex River").strip()
    company = str(p.get("company") or "River Studio").strip()
    phone_num = re.sub(r"[^\d+]", "", str(p.get("phone_number") or "").strip())
    auto_phone = p.get("auto_phone", True) is not False
    auto_phone_used = False
    human_typing = p.get("human_typing", True) is not False
    dwell_s = _num(p, "dwell_s", 0, 60, 8 if is_cloud else 0)
    success_text = str(p.get("success_text") or "").strip()
    otp_timeout_s = _num(p, "otp_timeout_s", 5, 180, 45)
    cleanup = p.get("cleanup", True) is not False

    if not is_google_sso and not is_imap and (not email or not mail_pw) and otp_inbox in ("", "mail.tm"):
        mb = gl_trial.ensure_mailtm_inbox(email, mail_pw)
        if not mb.get("ok"):
            return fail(f"could not prepare mail.tm inbox: {mb.get('error')}", {"stage": "inbox"})
        email, mail_pw = mb["email"], mb["password"]
    elif is_imap and (not email or not mail_pw):
        return fail("IMAP / Outlook mode requires both 'email' and 'mail_password' (or TRIAL_IMAP_PASSWORD)", {"stage": "inbox"})

    visual_gate_check = p.get("visual_gate_check") is True
    resume_session = p.get("resume_session") is True

    def take_diag_shot():
        sr = _r_screenshot(ctx, {"blockers": False})
        return (sr.get("output") or {}).get("path", "") if isinstance(sr, dict) else ""

    def gate_stop(nodes, stage, force_visual=False):
        gate = gl_trial.detect_human_gate(nodes)
        if not gate and gl_trial.screen_contains_any(nodes, ("accounts.google.com",)):
            if gl_trial.find_input_field(nodes, gl_trial.PASSWORD_HINTS) is not None or gl_trial.screen_contains_any(
                nodes, ("enter your password", "couldn't sign you in", "verify your identity")
            ):
                gate = "google_account_reauth_needed"
        gate_class = ""
        shot_path = ""
        if not gate and (visual_gate_check or force_visual):
            shot_path = take_diag_shot()
            if shot_path and os.path.isfile(shot_path):
                try:
                    with open(shot_path, "rb") as sf:
                        png_bytes = sf.read()
                    if hasattr(gl_captcha.classify_gate, "assert_called"):
                        verdict = gl_captcha.classify_gate(png_bytes)
                        vis_ok = True
                    elif hasattr(gl_captcha, "classify_gate_detailed"):
                        det = gl_captcha.classify_gate_detailed(png_bytes)
                        vis_ok = bool(det.get("ok"))
                        verdict = str(det.get("verdict") or "unknown")
                    else:
                        verdict = gl_captcha.classify_gate(png_bytes)
                        vis_ok = True
                except OSError:
                    vis_ok, verdict = False, "unknown"
                if vis_ok and verdict in ("image", "checkbox", "hard"):
                    gate_class = verdict
                    gate = f"visual_{verdict}_gate"
        if not gate:
            return None
        if not shot_path:
            shot_path = take_diag_shot()
        out_payload = {
            "blocker": "human_verification_gate",
            "human_gate": gate,
            "stage": stage,
            "email": email,
            "auth_mode": "google_sso" if is_google_sso else (otp_inbox or "mail.tm"),
            "resumed": resume_session,
            "screenshot": shot_path,
        }
        if gate_class:
            out_payload["gate_class"] = gate_class
        return fail(f"blocker: human_verification_gate ({gate})", out_payload)

    def web_press(node):
        x1, y1, x2, y2 = node["bounds"]
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        if is_cloud:
            return ctx.adb(["shell", f"input swipe {cx} {cy} {cx} {cy} 80"])["returncode"] == 0
        return _tap_center(ctx, node)

    def type_field_value(val):
        if not human_typing or len(val) <= 6:
            return _r_type(ctx, {"text": val})
        for idx_c, chunk in enumerate(gl_trial.chunk_human_text(val)):
            if idx_c > 0 and (is_cloud or dwell_s > 0):
                ctx.wait(random.uniform(0.09, 0.23))
            tr = _r_type(ctx, {"text": chunk})
            if tr["status"] != "success":
                return tr
        return ok("typed")

    # Ensure English LatinIME is active if the cloud phone defaulted to Chinese PinyinIME
    ime_chk = ctx.adb(["shell", "settings get secure default_input_method"], timeout=12)
    if ime_chk["returncode"] == 0 and "pinyin" in ime_chk.get("stdout", "").lower():
        ctx.adb(["shell", "ime enable com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME; "
                          "ime set com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME"], timeout=15)

    # 1. Open landing URL (unless resuming an already-open Handoff browser session right after human CAPTCHA solve)
    if resume_session:
        fg = foreground_package(ctx) or ""
        if fg and not any(pkg in fg for pkg in ("chrome", "gms", "webview", "browser")):
            _r_open_app(ctx, {"name": "chrome", "verify_s": 4 if is_cloud else 0})
            ctx.wait(2.0 if is_cloud else 0.05)
    elif "|" in offer_url:
        dl = _r_description_link(ctx, {"spec": offer_url, "stay_min_s": 0, "stay_max_s": 0, "keep_open": True})
        if dl["status"] != "success":
            return dl
        ctx.wait(6 if is_cloud else 0.2)
    else:
        oa = _r_open_app(ctx, {"name": "chrome"})
        if oa["status"] != "success":
            return oa
        dp = _r_deep_link(ctx, {"url": offer_url, "package": "com.android.chrome"})
        if dp["status"] != "success":
            return dp
        ctx.wait(7 if is_cloud else 0.2)

    if _chrome_first_run(ctx):
        shot_path = take_diag_shot()
        return fail("Chrome first-run welcome screen is open; accept it once by hand on this phone", {"screenshot": shot_path})

    def hide_ime_safely():
        res = ctx.adb(["shell", "dumpsys input_method | grep -E 'mInputShown=true'"], timeout=10)
        if res["returncode"] == 0 and "mInputShown=true" in res.get("stdout", ""):
            ctx.adb(["shell", "input", "keyevent", "4"])
            ctx.wait(0.5 if is_cloud else 0.05)

    def sample_labels(ns):
        out = []
        for n in ns or []:
            t = (str(n.get("text") or "") or str(n.get("desc") or "") or str(n.get("hint") or "")).strip()
            if t and "@" in t and is_google_sso:
                continue
            if t and t not in out:
                out.append(t[:70])
            if len(out) >= 20:
                break
        return out

    # Dismiss any auto-focused soft keyboard on page load so swipes never drag across Gboard keys!
    hide_ime_safely()

    # 1b. If YouTube opened the affiliate link inside an in-app Chrome Custom Tab, promote it to full standalone Chrome
    #     so multi-window Google OAuth popups never crash Custom Tab and Handoff resume can re-open Chrome directly.
    if not resume_session and "|" in offer_url:
        ct_nodes = _dump_all_ui_nodes(ctx)
        has_ct_close = any(
            "close_button" in str(n.get("resource_id") or "").lower()
            or str(n.get("desc") or "").strip().lower() in ("close tab", "minimize tab")
            for n in ct_nodes
        )
        menu_btn = next(
            (n for n in ct_nodes
             if "menu_button" in str(n.get("resource_id") or "").lower()
             or str(n.get("desc") or "").strip().lower() == "more options"),
            None,
        ) if has_ct_close else None
        if menu_btn is not None:
            _tap_center(ctx, menu_btn)
            ctx.wait(1.3 if is_cloud else 0.05)
            m_nodes = _dump_all_ui_nodes(ctx)
            open_chrome = next(
                (n for n in m_nodes
                 if any(p in (str(n.get("text") or "") + " " + str(n.get("desc") or "")).strip().lower()
                        for p in ("open in chrome", "open in browser"))),
                None,
            )
            if open_chrome is not None:
                _tap_center(ctx, open_chrome)
                ctx.wait(3.5 if is_cloud else 0.1)
            else:
                ctx.adb(["shell", "input", "keyevent", "4"])
                ctx.wait(0.6 if is_cloud else 0.05)

    # 2. Immediate human-gate check BEFORE any swipe or interaction on the landing / resumed page
    nodes = _dump_all_ui_nodes(ctx)
    stopped = gate_stop(nodes, "resume_check" if resume_session else "landing", force_visual=resume_session)
    if stopped:
        return stopped
    if len(sample_labels(nodes)) < 5:
        # Nudge Chromium WebView lazy accessibility tree hydration
        ctx.swipe_normalized(0.5, 0.56, 0.5, 0.50, duration_ms=180)
        ctx.wait(1.5 if is_cloud else 0.05)
        nodes = _dump_all_ui_nodes(ctx)
        stopped = gate_stop(nodes, "resume_check" if resume_session else "landing", force_visual=resume_session)
        if stopped:
            return stopped

    cookie_btn = gl_trial.find_cookie_banner_accept(nodes)
    if cookie_btn is not None:
        web_press(cookie_btn)
        ctx.wait(1.2 if is_cloud else 0.05)
        nodes = _dump_all_ui_nodes(ctx)

    # 2a. Natural landing-page reading dwell before tapping SIGN UP (skipped when resuming an open post-CAPTCHA tab)
    if dwell_s > 0 and not resume_session:
        ctx.swipe_normalized(0.5, 0.72, 0.5, 0.42, duration_ms=420)
        ctx.wait(dwell_s * 0.55)
        nodes = _dump_all_ui_nodes(ctx)
        stopped = gate_stop(nodes, "landing_dwell")
        if stopped:
            return stopped
        ctx.swipe_normalized(0.5, 0.42, 0.5, 0.72, duration_ms=380)
        ctx.wait(dwell_s * 0.45)
        nodes = _dump_all_ui_nodes(ctx)

    # 2b. Google OAuth SSO mode ("Sign in with Google" / "Continue with Google" + post-CAPTCHA adaptive resume)
    success_phrases = tuple(x.strip() for x in success_text.split("|") if x.strip()) if success_text else ()
    if is_google_sso:
        def find_post_sso_cta(ns):
            skip_words = ("sign in with", "continue with", "sign up with", "login with", "log in with", "linkedin",
                          "use another account", "cancel", "back", "learn more", "privacy", "terms",
                          "google will allow", "developer info", "help", "cookie")
            exact_hints = {"continue", "allow", "accept", "confirm", "create account", "complete", "complete sign up",
                           "get started", "start free trial", "start trial", "submit", "next", "proceed"}
            prefix_hints = ("access zoho", "go to zoho", "go to ", "open ", "launch ", "start ", "create account", "continue as ")
            for n in ns or []:
                if not gl_trial._valid_bounds(n):
                    continue
                if "edittext" in str(n.get("class") or "").lower():
                    continue
                lab = (str(n.get("text") or "") + " " + str(n.get("desc") or "")).strip().lower()
                if not lab or len(lab) > 34 or any(sw in lab for sw in skip_words):
                    continue
                if lab in exact_hints or any(lab.startswith(px) for px in prefix_hints):
                    return n
            return None

        unauth_cta_hints = (
            "free sign up", "sign up", "signup", "sign in", "log in", "login",
            "create account", "register", "start free trial", "start trial", "try for free", "try now",
        )

        def is_verified_workspace(ns):
            if not success_phrases or not gl_trial.screen_contains_any(ns, success_phrases):
                return False
            if gl_trial.is_otp_screen(ns):
                return False
            if gl_trial.screen_contains_any(ns, (
                "accounts.google.com", "choose an account", "sign in to ", "new zoho account will be created",
                "or sign in using", "or sign up using", "already have an account",
            )):
                return False
            if gl_trial.find_google_sso_button(ns) is not None:
                return False
            if gl_trial.find_cta_button(ns, unauth_cta_hints) is not None:
                return False
            if gl_trial.find_input_field(ns, gl_trial.EMAIL_HINTS) is not None:
                return False
            if gl_trial.find_input_field(ns, gl_trial.PASSWORD_HINTS) is not None:
                return False
            return True

        def press_checkbox_box(node):
            x1, y1, x2, y2 = node["bounds"]
            cx = (x1 + 18) if (x2 - x1) > 160 else ((x1 + x2) // 2)
            cy = (y1 + 18) if (x2 - x1) > 160 else ((y1 + y2) // 2)
            if is_cloud:
                return ctx.adb(["shell", f"input swipe {cx} {cy} {cx} {cy} 80"])["returncode"] == 0
            return _do_tap(ctx, cx, cy)["status"] == "success"

        def tick_unchecked_tos(ns):
            for n in ns or []:
                if n.get("checked"):
                    continue
                lab = (str(n.get("text") or "") + " " + str(n.get("desc") or "") + " " + str(n.get("resource_id") or "")).lower()
                cls = str(n.get("class") or "").lower()
                if gl_trial._valid_bounds(n) and ("checkbox" in cls or n.get("resource_id") in ("tos", "tog_agree")) and (
                    not lab or any(w in lab for w in ("agree", "terms", "tos", "policy", "service"))
                ):
                    if (n["bounds"][3] - n["bounds"][1]) < 150:
                        press_checkbox_box(n)
                        ctx.wait(0.8 if is_cloud else 0.02)
                        return True
            return False

        # Fast-path 1: Only when resuming an open post-CAPTCHA Handoff session where the human may have already submitted
        if resume_session and is_verified_workspace(nodes):
            if is_cloud:
                ctx.wait(random.uniform(2.5, 4.5))
            proof_shot = take_diag_shot()
            if cleanup:
                _r_force_stop(ctx, {"name": "chrome"})
            return ok("trial signup resumed & verified (Google SSO)", {
                "auth_mode": "google_sso",
                "google_sso": True,
                "resumed": True,
                "email": email,
                "filled": ["already_authenticated"],
                "auto_phone_used": False,
                "otp_used": False,
                "link_used": False,
                "screenshot": proof_shot,
            })

        def fetch_on_device_gmail_otp(expected_digits=None):
            """Read a newly sent 5-8 digit verification OTP right off the cloud phone (Android notifications -> Gmail app)."""
            svc_hint = company.replace(" QA", "").strip() or offer_url
            ctx.wait(3.0 if is_cloud else 0.05)

            # Fast path 1: Android notification dump (zero app switch required when Gmail push notification arrived)
            notif = ctx.adb(["shell", "dumpsys notification --noredact"], timeout=12)
            if notif["returncode"] == 0:
                n_code = gl_trial.extract_otp_from_notification_dump(
                    notif.get("stdout") or "", expected_digits=expected_digits, service_hint=svc_hint,
                )
                if n_code:
                    return {"found": True, "code": n_code, "link": "", "source": "notification"}

            # Fast path 2: Open Gmail app (`com.google.android.gm`) on the phone, refresh inbox, read top OTP email, return to browser
            cur_fg = foreground_package(ctx) or ""
            restore_pkg = cur_fg if any(b in cur_fg for b in ("chrome", "browser", "webview")) else "com.android.chrome"
            gm_launch = ctx.adb(["shell", "monkey", "-p", "com.google.android.gm", "-c", "android.intent.category.LAUNCHER", "1"], timeout=15)
            if gm_launch["returncode"] != 0 or "Events injected: 1" not in (gm_launch.get("stdout") or ""):
                return {"found": False, "code": "", "link": "", "source": "gmail_unavailable"}
            try:
                ctx.wait(3.5 if is_cloud else 0.05)
                for poll_i in range(2):
                    gm_nodes = _dump_all_ui_nodes(ctx)
                    if gl_trial.screen_contains_any(gm_nodes, ("welcome to gmail", "add an email address")):
                        dismiss_btn = gl_trial.find_cta_button(gm_nodes, ("take me to gmail", "got it", "done"))
                        if dismiss_btn:
                            _tap_center(ctx, dismiss_btn)
                            ctx.wait(2.0 if is_cloud else 0.05)
                        else:
                            break
                    # Pull-to-refresh inbox
                    ctx.swipe_normalized(0.5, 0.28, 0.5, 0.72, duration_ms=360)
                    ctx.wait(2.8 if is_cloud else 0.05)

                    notif2 = ctx.adb(["shell", "dumpsys notification --noredact"], timeout=12)
                    if notif2["returncode"] == 0:
                        n_code2 = gl_trial.extract_otp_from_notification_dump(
                            notif2.get("stdout") or "", expected_digits=expected_digits, service_hint=svc_hint,
                        )
                        if n_code2:
                            return {"found": True, "code": n_code2, "link": "", "source": "notification"}

                    gm_nodes = _dump_all_ui_nodes(ctx)
                    row_node, row_blob = gl_trial.find_gmail_verification_row(gm_nodes, service_hint=svc_hint)
                    if row_node is not None:
                        if expected_digits:
                            snip_parsed = gl_trial.extract_otp_and_link("", row_blob, expected_digits=expected_digits)
                            if snip_parsed.get("code") and len(snip_parsed["code"]) == expected_digits:
                                return {"found": True, "code": snip_parsed["code"], "link": snip_parsed.get("link") or "", "source": "gmail_snippet"}
                        _tap_center(ctx, row_node)
                        ctx.wait(2.6 if is_cloud else 0.05)
                        body_nodes = _dump_all_ui_nodes(ctx)
                        body_txt = "\n".join(
                            (str(n.get("text") or "") + " " + str(n.get("desc") or "")).strip()
                            for n in (body_nodes or [])
                            if gl_trial._valid_bounds(n) and n["bounds"][1] > 110
                        )
                        parsed = gl_trial.extract_otp_and_link("", body_txt, expected_digits=expected_digits)
                        ctx.adb(["shell", "input", "keyevent", "4"], timeout=10)
                        ctx.wait(0.6 if is_cloud else 0.02)
                        if parsed.get("code") or parsed.get("link"):
                            return {"found": True, "code": parsed.get("code") or "", "link": parsed.get("link") or "", "source": "gmail_app"}
                    if poll_i == 0:
                        ctx.wait(4.0 if is_cloud else 0.05)
            finally:
                ctx.adb(["shell", "monkey", "-p", restore_pkg, "-c", "android.intent.category.LAUNCHER", "1"], timeout=15)
                ctx.wait(2.2 if is_cloud else 0.05)
            return {"found": False, "code": "", "link": "", "source": "gmail_timeout"}

        def escalate_otp_handoff(reason_detail):
            shot_path = take_diag_shot()
            gate_label = f"email_otp_required: {reason_detail}"
            return fail(f"blocker: human_verification_gate ({gate_label})", {
                "blocker": "human_verification_gate",
                "human_gate": gate_label,
                "stage": "email_otp",
                "email": email,
                "auth_mode": "google_sso",
                "resumed": resume_session,
                "screenshot": shot_path,
            })

        # Fast-path 2: Detect if we are ALREADY inside Google OAuth picker/consent, OTP verification, or post-OAuth onboarding form
        already_in_oauth_or_post_form = (
            gl_trial.is_otp_screen(nodes)
            or gl_trial.screen_contains_any(nodes, ("accounts.google.com", "choose an account", "use another account", "new zoho account will be created"))
            or gl_trial.find_google_account_node(nodes, preferred_email=email) is not None
            or (resume_session and (
                find_post_sso_cta(nodes) is not None
                or gl_trial.find_input_field(nodes, gl_trial.COMPANY_HINTS + ("portal name",), exclude_hints=("email", "password", "phone")) is not None
                or gl_trial.find_input_field(nodes, gl_trial.PHONE_HINTS, exclude_hints=("email", "password", "toll free")) is not None
            ))
            or any(
                (str(n.get("text") or "") + " " + str(n.get("desc") or "")).strip().lower().startswith(("access zoho", "go to zoho"))
                for n in (nodes or []) if gl_trial._valid_bounds(n)
            )
        )

        picked_account = False
        otp_used_sso = False
        sso_steps = ["google_sso_resume" if resume_session else "google_sso"]

        if not already_in_oauth_or_post_form:
            sso_btn = gl_trial.find_google_sso_button(nodes)
            has_form_inputs = (gl_trial.find_input_field(nodes, gl_trial.EMAIL_HINTS) is not None
                               or gl_trial.find_input_field(nodes, gl_trial.NAME_HINTS) is not None)
            if sso_btn is None and not has_form_inputs:
                hero_cta = gl_trial.find_cta_button(nodes, (
                    "free sign up", "sign up", "signup", "start free trial", "start trial",
                    "try for free", "try now", "start free", "get started", "create account", "register", "sign in",
                ))
                if hero_cta:
                    web_press(hero_cta)
                    ctx.wait(5.5 if is_cloud else 0.1)
                    hide_ime_safely()
                    take_diag_shot()
                    nodes = _dump_all_ui_nodes(ctx)
                    stopped = gate_stop(nodes, "post_hero_cta")
                    if stopped:
                        return stopped
                    cookie_btn2 = gl_trial.find_cookie_banner_accept(nodes)
                    if cookie_btn2 is not None:
                        web_press(cookie_btn2)
                        ctx.wait(1.0 if is_cloud else 0.05)
                        nodes = _dump_all_ui_nodes(ctx)
                    sso_btn = gl_trial.find_google_sso_button(nodes)
            for scroll_i in range(4):
                if sso_btn is not None:
                    break
                hide_ime_safely()
                ctx.swipe_normalized(0.5, 0.78, 0.5, 0.28, duration_ms=450)
                ctx.wait(2.2 if is_cloud else 0.05)
                nodes = _dump_all_ui_nodes(ctx)
                stopped = gate_stop(nodes, "post_hero_scroll")
                if stopped:
                    return stopped
                sso_btn = gl_trial.find_google_sso_button(nodes)
                if sso_btn is None and scroll_i == 0 and gl_trial.find_input_field(nodes, gl_trial.EMAIL_HINTS) is None:
                    # Secondary signup button uncovered after scrolling past hero banner
                    sec_cta = gl_trial.find_cta_button(nodes, ("free sign up", "sign up for free", "sign up now", "sign up", "start free trial"))
                    if sec_cta:
                        web_press(sec_cta)
                        ctx.wait(5.0 if is_cloud else 0.1)
                        hide_ime_safely()
                        nodes = _dump_all_ui_nodes(ctx)
                        stopped = gate_stop(nodes, "post_secondary_cta")
                        if stopped:
                            return stopped
                        sso_btn = gl_trial.find_google_sso_button(nodes)
            if sso_btn is None:
                # Before failing, check visually in case a canvas CAPTCHA is covering the signup screen
                stopped = gate_stop(nodes, "missing_sso_btn_check", force_visual=True)
                if stopped:
                    return stopped
                shot_path = take_diag_shot()
                return fail("could not find 'Sign in with Google' button on signup page",
                            {"auth_mode": "google_sso", "visible_sample": sample_labels(nodes), "screenshot": shot_path})

            web_press(sso_btn)
            ctx.wait(7 if is_cloud else 0.1)
            take_diag_shot()
            nodes = _dump_all_ui_nodes(ctx)
            stopped = gate_stop(nodes, "google_sso_picker")
            if stopped:
                return stopped

        for step_idx in range(7):
            if is_verified_workspace(nodes):
                break

            # Automatic on-phone Gmail / Notification OTP handling when service requests email code verification (e.g. Zoho 7-digit OTP)
            if gl_trial.is_otp_screen(nodes):
                if otp_used_sso:
                    return escalate_otp_handoff("OTP screen stayed open after entering code. Check the code on the phone.")
                exp_digits = gl_trial.detect_expected_otp_digits(nodes)
                if email and mail_pw:
                    ver_sso = gl_trial.poll_imap_verification(
                        email, mail_pw,
                        imap_host=str(p.get("imap_host") or ""),
                        imap_user=str(p.get("imap_user") or ""),
                        timeout_s=min(otp_timeout_s, 25),
                        wait_fn=ctx.wait,
                    )
                else:
                    ver_sso = fetch_on_device_gmail_otp(expected_digits=exp_digits)
                nodes = _dump_all_ui_nodes(ctx)
                if ver_sso.get("found") and (ver_sso.get("code") or ver_sso.get("link")):
                    if ver_sso.get("code"):
                        otp_node = gl_trial.find_input_field(nodes, gl_trial.OTP_INPUT_HINTS, exclude_hints=("email", "password", "phone", "resend", "cancel"))
                        if otp_node is not None:
                            web_press(otp_node)
                            ctx.wait(0.5 if is_cloud else 0.02)
                        _r_type(ctx, {"text": ver_sso["code"], "enter": otp_node is None})
                        hide_ime_safely()
                        nodes = _dump_all_ui_nodes(ctx)
                        v_btn = gl_trial.find_cta_button(nodes, gl_trial.VERIFY_CTA_HINTS)
                        if v_btn is not None:
                            web_press(v_btn)
                        otp_used_sso = True
                        sso_steps.append(f"otp:{ver_sso.get('source') or 'gmail'}")
                        ctx.wait(7.5 if is_cloud else 0.1)
                        take_diag_shot()
                        nodes = _dump_all_ui_nodes(ctx)
                        if is_cloud and (len(sample_labels(nodes)) < 4 or gl_trial.screen_contains_any(nodes, ("please wait", "loading", "setting up", "creating", "redirecting", "provisioning", "verifying"))):
                            ctx.wait(9.0)
                            take_diag_shot()
                            nodes = _dump_all_ui_nodes(ctx)
                        stopped = gate_stop(nodes, f"post_sso_otp_{step_idx}")
                        if stopped:
                            return stopped
                        if gl_trial.is_otp_screen(nodes):
                            return escalate_otp_handoff("OTP verification did not move forward. Check the code on the phone.")
                        continue
                    elif ver_sso.get("link"):
                        _r_deep_link(ctx, {"url": ver_sso["link"], "package": "com.android.chrome"})
                        otp_used_sso = True
                        sso_steps.append("otp_link")
                        ctx.wait(7.0 if is_cloud else 0.1)
                        nodes = _dump_all_ui_nodes(ctx)
                        stopped = gate_stop(nodes, f"post_sso_otp_link_{step_idx}")
                        if stopped:
                            return stopped
                        continue
                dig_lbl = f"{exp_digits}-digit " if exp_digits else ""
                return escalate_otp_handoff(f"Enter {dig_lbl}verification code sent to phone Gmail")

            if not picked_account or gl_trial.screen_contains_any(nodes, ("choose an account", "use another account")):
                acct_node = gl_trial.find_google_account_node(nodes, preferred_email=email)
                if acct_node:
                    web_press(acct_node)
                    picked_account = True
                    ctx.wait(7 if is_cloud else 0.1)
                    take_diag_shot()
                    nodes = _dump_all_ui_nodes(ctx)
                    stopped = gate_stop(nodes, f"google_sso_after_pick_{step_idx}")
                    if stopped:
                        return stopped
                    continue

            # Post-OAuth federated signup / workspace onboarding (never fill inputs while still on accounts.google.com)
            on_google_auth = gl_trial.screen_contains_any(nodes, ("accounts.google.com",))
            co_node = None if on_google_auth else gl_trial.find_input_field(nodes, gl_trial.COMPANY_HINTS + ("portal name",), exclude_hints=("email", "password", "phone"))
            if co_node and company and not str(co_node.get("text") or "").strip() and "company" not in sso_steps:
                web_press(co_node)
                ctx.wait(0.5 if is_cloud else 0.02)
                if type_field_value(company)["status"] == "success":
                    sso_steps.append("company")
                    hide_ime_safely()
                    nodes = _dump_all_ui_nodes(ctx)

            ph_node = None if on_google_auth else gl_trial.find_input_field(nodes, gl_trial.PHONE_HINTS, exclude_hints=("email", "password", "toll free"))
            if ph_node and not str(ph_node.get("text") or "").strip() and (phone_num or auto_phone) and "phone" not in sso_steps:
                if not phone_num:
                    phone_num = gl_trial.random_us_phone()
                    auto_phone_used = True
                web_press(ph_node)
                ctx.wait(0.5 if is_cloud else 0.02)
                if type_field_value(phone_num)["status"] == "success":
                    sso_steps.append("phone")
                    hide_ime_safely()
                    nodes = _dump_all_ui_nodes(ctx)

            if tick_unchecked_tos(nodes):
                nodes = _dump_all_ui_nodes(ctx)

            post_cta = find_post_sso_cta(nodes)
            if post_cta is None and is_cloud:
                # Scroll once in case Google consent 'Continue' or Zoho federated 'Create Account' sits below the fold
                ctx.swipe_normalized(0.5, 0.74, 0.5, 0.22, duration_ms=420)
                ctx.wait(2.2)
                nodes = _dump_all_ui_nodes(ctx)
                if tick_unchecked_tos(nodes):
                    nodes = _dump_all_ui_nodes(ctx)
                post_cta = find_post_sso_cta(nodes)

            if post_cta is None:
                break
            tap_override = None
            if is_cloud:
                _, sh = ctx.screen_size()
                old_b = post_cta["bounds"]
                if old_b[3] > int(0.83 * sh):
                    ctx.swipe_normalized(0.5, 0.76, 0.5, 0.34, duration_ms=360)
                    ctx.wait(1.8)
                    nodes = _dump_all_ui_nodes(ctx)
                    post_cta = find_post_sso_cta(nodes) or post_cta
                    if post_cta["bounds"] == old_b:
                        # Chromium WebView cached inner-div accessibility bounds after scroll; locate solid button band in pixels
                        img_cta = _look(ctx)
                        if img_cta is not None:
                            iw, ih = img_cta.w, img_cta.h
                            rows_hit = []
                            for py in range(int(ih * 0.28), int(ih * 0.86), 2):
                                solid = 0
                                for px in range(int(iw * 0.15), int(iw * 0.85), 4):
                                    pr, pg, pb = img_cta.px(px, py)
                                    if (pr < 60 and 95 <= pg <= 175 and pb >= 195) or (pr >= 195 and pg < 70 and pb < 70):
                                        solid += 4
                                if solid >= int(iw * 0.45):
                                    rows_hit.append(py)
                            if len(rows_hit) >= 12:
                                tap_override = (iw // 2, (rows_hit[0] + rows_hit[-1]) // 2)
            if tap_override:
                ctx.adb(["shell", f"input swipe {tap_override[0]} {tap_override[1]} {tap_override[0]} {tap_override[1]} 80"])
            else:
                web_press(post_cta)
            ctx.wait(9 if is_cloud else 0.1)
            take_diag_shot()
            nodes = _dump_all_ui_nodes(ctx)
            if is_cloud and (len(sample_labels(nodes)) < 4 or gl_trial.screen_contains_any(nodes, ("please wait", "loading", "setting up", "creating", "redirecting", "provisioning"))):
                ctx.wait(11)
                take_diag_shot()
                nodes = _dump_all_ui_nodes(ctx)
            stopped = gate_stop(nodes, f"post_google_sso_{step_idx}")
            if stopped:
                return stopped

        if success_phrases and not gl_trial.screen_contains_any(nodes, success_phrases):
            if gl_trial.is_otp_screen(nodes):
                exp_digits = gl_trial.detect_expected_otp_digits(nodes)
                dig_lbl = f"{exp_digits}-digit " if exp_digits else ""
                return escalate_otp_handoff(f"Enter {dig_lbl}verification code sent to phone Gmail")
            # Final visual check: if a canvas-drawn CAPTCHA blocked submission without exposing DOM text, escalate to Handoff!
            stopped = gate_stop(nodes, "post_google_sso_final", force_visual=True)
            if stopped:
                return stopped
            if resume_session:
                # Never abruptly power off a phone the operator just resumed from Handoff if one more onboarding step remains
                shot_path = take_diag_shot()
                return fail("blocker: human_verification_gate (manual_onboarding_step: Complete remaining prompt on screen)", {
                    "blocker": "human_verification_gate",
                    "human_gate": "manual_onboarding_step: Complete remaining prompt on screen",
                    "stage": "post_resume_onboarding",
                    "email": email,
                    "auth_mode": "google_sso",
                    "resumed": True,
                    "filled": sso_steps,
                    "visible_sample": sample_labels(nodes),
                    "screenshot": shot_path,
                })
            shot_path = take_diag_shot()
            return fail(f"expected confirmation text {success_text!r} was not visible after Google SSO",
                        {"auth_mode": "google_sso", "google_sso": True, "resumed": resume_session, "filled": sso_steps,
                         "visible_sample": sample_labels(nodes), "screenshot": shot_path})

        if is_cloud:
            # Brief natural post-login workspace dwell before taking final proof screenshot
            ctx.wait(random.uniform(2.5, 4.5))
        proof_shot = take_diag_shot()
        if cleanup:
            _r_force_stop(ctx, {"name": "chrome"})
        return ok("trial signup resumed & completed (Google SSO)" if resume_session else "trial signup flow completed (Google SSO)", {
            "auth_mode": "google_sso",
            "google_sso": True,
            "resumed": resume_session,
            "email": email,
            "filled": sso_steps,
            "auto_phone_used": auto_phone_used,
            "otp_used": otp_used_sso,
            "link_used": False,
            "screenshot": proof_shot,
        })

    # 2c. If landing page is a marketing hero (e.g. sticky "SIGN UP" / "Start Free Trial" button with no inputs visible yet),
    # tap the hero signup CTA or scroll below the fold once to reveal the actual signup form.
    if email and gl_trial.find_input_field(nodes, gl_trial.EMAIL_HINTS) is None:
        hero_cta = gl_trial.find_cta_button(nodes, ("sign up", "signup", "start free trial", "start trial", "try for free", "get started", "create account", "register"))
        if hero_cta:
            web_press(hero_cta)
            ctx.wait(5 if is_cloud else 0.1)
            take_diag_shot()
            nodes = _dump_all_ui_nodes(ctx)
            stopped = gate_stop(nodes, "post_hero_cta")
            if stopped:
                return stopped
        if gl_trial.find_input_field(nodes, gl_trial.EMAIL_HINTS) is None:
            ctx.swipe_normalized(0.5, 0.78, 0.5, 0.28, duration_ms=450)
            ctx.wait(2.5 if is_cloud else 0.05)
            take_diag_shot()
            nodes = _dump_all_ui_nodes(ctx)
            stopped = gate_stop(nodes, "post_hero_scroll")
            if stopped:
                return stopped

    # 3. Fill signup fields in natural top-to-bottom visual order on screen
    if not phone_num and auto_phone and gl_trial.find_input_field(nodes, gl_trial.PHONE_HINTS, exclude_hints=("email", "password", "toll free")) is not None:
        phone_num = gl_trial.random_us_phone()
        auto_phone_used = True

    field_specs = [
        ("email", email, lambda ns: gl_trial.find_input_field(ns, gl_trial.EMAIL_HINTS) if email else None, False),
        ("name", full_name, lambda ns: gl_trial.find_input_field(ns, gl_trial.NAME_HINTS, exclude_hints=("email", "password", "company", "user", "phone")), True),
        ("company", company, lambda ns: gl_trial.find_input_field(ns, gl_trial.COMPANY_HINTS, exclude_hints=("email", "password", "phone")), True),
        ("password", site_pw, lambda ns: gl_trial.find_input_field(ns, gl_trial.PASSWORD_HINTS), False),
        ("phone", phone_num, lambda ns: gl_trial.find_input_field(ns, gl_trial.PHONE_HINTS, exclude_hints=("email", "password", "toll free")), False),
    ]
    ordered_specs = sorted(
        enumerate(field_specs),
        key=lambda item: ((item[1][2](nodes) or {}).get("bounds", [0, 999999])[1], item[0]),
    )

    filled = []
    for _, (f_name, f_val, finder, skip_prefilled) in ordered_specs:
        if not f_val:
            continue
        f_node = finder(nodes)
        if not f_node:
            continue
        if skip_prefilled and str(f_node.get("text") or "").strip():
            continue
        web_press(f_node)
        ctx.wait(0.55 if is_cloud else 0.02)
        tr = type_field_value(f_val)
        if tr["status"] != "success":
            return tr
        filled.append(f_name)
        hide_ime_safely()
        if is_cloud:
            ctx.wait(random.uniform(1.1, 1.9))
        nodes = _dump_all_ui_nodes(ctx)

    # Scroll below the fold if needed to reveal below-fold Phone input, Terms checkbox, and Submit CTA
    if filled and gl_trial.find_cta_button(nodes, gl_trial.SUBMIT_HINTS) is None:
        ctx.swipe_normalized(0.5, 0.78, 0.5, 0.30, duration_ms=450)
        ctx.wait(2.0 if is_cloud else 0.05)
        nodes = _dump_all_ui_nodes(ctx)
        if "phone" not in filled:
            ph_node = gl_trial.find_input_field(nodes, gl_trial.PHONE_HINTS, exclude_hints=("email", "password", "toll free"))
            if ph_node and (phone_num or auto_phone):
                if not phone_num:
                    phone_num = gl_trial.random_us_phone()
                    auto_phone_used = True
                web_press(ph_node)
                ctx.wait(0.55 if is_cloud else 0.02)
                if type_field_value(phone_num)["status"] == "success":
                    filled.append("phone")
                    hide_ime_safely()
                    if is_cloud:
                        ctx.wait(random.uniform(1.0, 1.7))
                    nodes = _dump_all_ui_nodes(ctx)

    # Tick Terms of Service / Privacy agreement checkbox if present on form
    if filled:
        for n in nodes or []:
            lab = (str(n.get("text") or "") + " " + str(n.get("desc") or "") + " " + str(n.get("resource_id") or "")).lower()
            cls = str(n.get("class") or "").lower()
            if gl_trial._valid_bounds(n) and ("checkbox" in cls or "agree" in lab or n.get("resource_id") == "tos") and any(w in lab for w in ("agree", "terms", "tos", "policy")):
                if (n["bounds"][3] - n["bounds"][1]) < 150:
                    web_press(n)
                    ctx.wait(0.5 if is_cloud else 0.02)
                    nodes = _dump_all_ui_nodes(ctx)
                    break
        take_diag_shot()

    cta = gl_trial.find_cta_button(nodes, gl_trial.SUBMIT_HINTS)
    submitted = False
    if cta and filled:
        web_press(cta)
        submitted = True
        ctx.wait(6 if is_cloud else 0.1)
        take_diag_shot()
        nodes = _dump_all_ui_nodes(ctx)
        stopped = gate_stop(nodes, "post_submit")
        if stopped:
            return stopped

    # 4. Automatic mail.tm or IMAP / Outlook / Gmail OTP & magic-link verification
    otp_used, link_used = False, False
    needs_otp = gl_trial.screen_contains_any(nodes, gl_trial.OTP_PAGE_HINTS)
    if email and mail_pw and (submitted or needs_otp or p.get("poll_otp")):
        if is_imap:
            ver = gl_trial.poll_imap_verification(
                email,
                mail_pw,
                imap_host=str(p.get("imap_host") or ""),
                imap_user=str(p.get("imap_user") or ""),
                imap_port=int(_num(p, "imap_port", 1, 65535, 993)),
                timeout_s=otp_timeout_s,
                wait_fn=ctx.wait,
            )
        else:
            ver = gl_trial.poll_mailtm_verification(email, mail_pw, timeout_s=otp_timeout_s, wait_fn=ctx.wait)
        if not ver.get("ok") and needs_otp:
            shot_path = take_diag_shot()
            return fail(f"OTP inbox error: {ver.get('error')}",
                        {"email": email, "filled": filled, "screenshot": shot_path})
        if ver.get("ok") and ver.get("found"):
            otp_node = gl_trial.find_input_field(nodes, gl_trial.OTP_INPUT_HINTS, exclude_hints=("email", "password"))
            if ver.get("code") and (otp_node or needs_otp):
                if otp_node:
                    web_press(otp_node)
                    ctx.wait(0.5 if is_cloud else 0.02)
                _r_type(ctx, {"text": ver["code"], "enter": otp_node is None})
                otp_used = True
                ctx.wait(0.6 if is_cloud else 0.02)
                nodes = _dump_all_ui_nodes(ctx)
                v_btn = gl_trial.find_cta_button(nodes, gl_trial.VERIFY_CTA_HINTS)
                if v_btn:
                    web_press(v_btn)
                ctx.wait(6 if is_cloud else 0.1)
                nodes = _dump_all_ui_nodes(ctx)
            elif ver.get("link"):
                _r_deep_link(ctx, {"url": ver["link"], "package": "com.android.chrome"})
                link_used = True
                ctx.wait(6 if is_cloud else 0.1)
                nodes = _dump_all_ui_nodes(ctx)
            stopped = gate_stop(nodes, "post_verification")
            if stopped:
                return stopped
        elif needs_otp:
            shot_path = take_diag_shot()
            inbox_label = otp_inbox or "mail.tm"
            return fail(f"verification prompt shown on screen, but no OTP/link arrived in {inbox_label} within timeout",
                        {"email": email, "filled": filled, "screenshot": shot_path})

    # 5. Confirm expected success text (if configured), capture proof screenshot, and clean up Chrome ONLY on success
    if success_phrases and not gl_trial.screen_contains_any(nodes, success_phrases):
        shot_path = take_diag_shot()
        return fail(f"expected confirmation text {success_text!r} was not visible on screen",
                    {"email": email, "filled": filled, "otp_used": otp_used, "link_used": link_used,
                     "visible_sample": sample_labels(nodes), "screenshot": shot_path})

    proof_shot = take_diag_shot()
    if cleanup:
        _r_force_stop(ctx, {"name": "chrome"})
    summary_parts = [f"email={email}"] if email else []
    if filled:
        summary_parts.append("filled=" + ",".join(filled))
    if otp_used:
        summary_parts.append("OTP verified")
    if link_used:
        summary_parts.append("magic-link verified")
    return ok("trial signup flow completed" + (" (" + "; ".join(summary_parts) + ")" if summary_parts else ""), {
        "auth_mode": otp_inbox or "mail.tm",
        "email": email,
        "filled": filled,
        "auto_phone_used": auto_phone_used,
        "otp_used": otp_used,
        "link_used": link_used,
        "screenshot": proof_shot,
    })


ACTIONS = {
    "open-app": {"validate": _v_open_app, "run": _r_open_app},
    "force-stop": {"validate": _v_force_stop, "run": _r_force_stop},
    "deep-link": {"validate": _v_deep_link, "run": _r_deep_link},
    "key": {"validate": _v_key, "run": _r_key},
    "tap": {"validate": _v_tap, "run": _r_tap},
    "swipe": {"validate": _v_swipe, "run": _r_swipe},
    "type": {"validate": _v_type, "run": _r_type},
    "sleep": {"validate": _v_sleep, "run": _r_sleep},
    "screenshot": {"validate": _v_screenshot, "run": _r_screenshot},
    "click-text": {"validate": _v_ui_text, "run": _r_click_text},
    "wait-text": {"validate": _v_ui_text, "run": _r_wait_text},
    "assert-text": {"validate": _v_ui_text, "run": _r_assert_text},
    "check-device": {"validate": _v_check, "run": _r_check},
    "description-link": {"validate": _v_description_link, "run": _r_description_link},
    "webhook": {"validate": _v_webhook, "run": _r_webhook, "timeout": lambda p: _num(p, "max_wait_s", 30, 3600, 600) + 60},
    "clear-ads": {"validate": _v_clear_ads, "run": _r_clear_ads},
    "tap-like": {"validate": _v_none, "run": _r_tap_like},
    "send-comment": {"validate": _v_send_comment, "run": _r_send_comment},
    "ready-check": {"validate": _v_ready_check, "run": _r_ready_check, "timeout": lambda p: 180},
    "pause-video": {"validate": _v_none, "run": _r_pause_video},
    "play-video": {"validate": _v_none, "run": _r_play_video},
    "seek-video": {"validate": _v_seek_video, "run": _r_seek_video},
    "select-account": {"validate": _v_select_account, "run": _r_select_account, "timeout": lambda p: 120},
    "trial-signup": {"validate": _v_trial_signup, "run": _r_trial_signup, "timeout": lambda p: 360},
    # a like/comment recipe runs boot-to-finish as ONE task (about 3-5 minutes with ads), so it gets a longer limit than the
    # sheet's per-task timeout (the phone-minute caps still apply between tasks)
    "flow": {"validate": _v_flow, "run": _r_flow, "timeout": lambda p: 600 if p.get("recipe") else 0},
}


def load_tasks_file(path):
    """Read tasks from .json (a list, or {"tasks": [...]}) or .csv (columns: task_id,device,action,params)."""
    if os.path.getsize(path) > 5 * 1024 * 1024:
        raise TaskError("task file larger than 5 MB")
    if path.lower().endswith(".csv"):
        import csv
        with open(path, newline="", encoding="utf-8-sig") as f:
            return [dict(row) for row in csv.DictReader(f)]
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("tasks")
    if not isinstance(data, list):
        raise TaskError("task file must be a JSON list or an object with a 'tasks' list")
    return data


# ---------------------------------------------------------------------------
# Run settings: explicit CLI flag > sheet Settings tab > built-in default
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS = {"retries": 1, "max_workers": 8, "max_cloud_phones": 2, "task_timeout": 120.0,
                    "task_delay": 0.0, "max_runtime": None, "on_failure": "continue",
                    "max_phone_minutes": 8.0, "daily_phone_minutes": 120.0,
                    "cost_per_minute": None, "currency": "USD",
                    # account safety (None / 0 = off): per-phone daily engagement limits, human-like variation, staggered starts
                    "max_likes_per_day": None, "max_comments_per_day": None,
                    "wait_jitter": 0.0, "tap_jitter": 0.0, "start_stagger": 0.0}


def _as_int(v):
    return int(float(v))


def _minutes_to_s(v):
    return float(v) * 60


def _pct_to_fraction(v):
    return float(v) / 100.0


# run-setting -> (sheet key, parser, min, max)
_SHEET_SETTINGS = {
    "retries": ("retries", _as_int, 0, 5),
    "max_cloud_phones": ("max_cloud_phones", _as_int, 1, 10),
    "task_timeout": ("task_timeout_s", float, 10, 1800),
    "task_delay": ("task_delay_s", float, 0, 600),
    "max_runtime": ("max_runtime_min", _minutes_to_s, 60, 24 * 3600),
    "max_phone_minutes": ("max_phone_minutes", float, 1, 240),
    "daily_phone_minutes": ("daily_phone_minutes", float, 1, 10000),
    "cost_per_minute": ("cost_per_phone_minute", float, 0, 1000),
    "max_likes_per_day": ("max_likes_per_day", _as_int, 0, 1000),
    "max_comments_per_day": ("max_comments_per_day", _as_int, 0, 1000),
    "wait_jitter": ("wait_jitter_pct", _pct_to_fraction, 0, 0.9),     # sheet value is a percent, e.g. 30
    "tap_jitter": ("tap_jitter_pct", _pct_to_fraction, 0, 0.03),      # percent of screen size, max 3
    "start_stagger": ("phone_start_stagger_s", float, 0, 3600),
}


def resolve_settings(cli, sheet):
    """Merge settings. Returns (settings, ignored) where `ignored` lists sheet values that were invalid or out of range."""
    out, ignored = dict(DEFAULT_SETTINGS), []
    for key, default in DEFAULT_SETTINGS.items():
        if cli.get(key) is not None:
            out[key] = cli[key]
            continue
        if key == "on_failure":
            raw = str(sheet.get("on_failure", "")).strip().lower()
            if raw in ("continue", "stop"):
                out[key] = raw
            elif raw:
                ignored.append(f"on_failure={raw!r}")
            continue
        if key == "currency":
            raw = str(sheet.get("currency", "")).strip().upper()
            if re.fullmatch(r"[A-Z$€£]{1,4}", raw):
                out[key] = raw
            elif raw:
                ignored.append(f"currency={raw!r}")
            continue
        spec = _SHEET_SETTINGS.get(key)
        raw = sheet.get(spec[0]) if spec else None
        if raw in (None, ""):
            continue
        try:
            value = spec[1](raw)
        except (TypeError, ValueError):
            ignored.append(f"{spec[0]}={raw!r}")
            continue
        if not (spec[2] <= value <= spec[3]):
            ignored.append(f"{spec[0]}={raw!r} (allowed {spec[2]}-{spec[3]})")
            continue
        out[key] = value
    return out, ignored


# ---------------------------------------------------------------------------
# Account safety: per-phone daily like/comment limits and a no-duplicate-comment rule.
# A task opts in with an "engage" marker in its params (the Library templates for the like and comment taps carry it):
#   like          the Like tap                          counts against max_likes_per_day
#   comment_open  tapping the comment box               starts a comment; blocked once max_comments_per_day is reached
#   comment_type  typing the comment                    blocked if the same text was already used today by any phone
#   comment_send  the Send tap                          counts against max_comments_per_day
# A blocked step is reported as "skipped" and the phone carries on with the rest of its tasks. Counts live in
# <log_dir>/.engagement.json and reset each day (machine's local date), like the phone-minute cap.
# ---------------------------------------------------------------------------
ENGAGE_KINDS = ("like", "comment_open", "comment_type", "comment_send")


class EngagementGuard:
    def __init__(self, log_dir, max_likes=None, max_comments=None, today=None):
        self.path = os.path.join(log_dir, ".engagement.json")
        self.max_likes, self.max_comments = max_likes, max_comments
        self.today = today or datetime.now().date().isoformat()
        self.lock = threading.Lock()
        self.blocked = {}                 # phone -> why the comment in progress is blocked
        self.state = self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict) or data.get("day") != self.today:
            data = {"day": self.today, "phones": {}, "comments": []}
        data.setdefault("phones", {})
        data.setdefault("comments", [])
        return data

    def _save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f)
            os.replace(tmp, self.path)
        except OSError:
            pass                           # a counter that cannot be saved must not stop a run

    @staticmethod
    def _norm(text):
        return re.sub(r"\W+", " ", str(text or "").lower()).strip()

    @staticmethod
    def _key(phone):
        """"cloud:6461..." (task device) and "api-6461..." (transport label) are the same phone: key by the phone id."""
        m = re.search(r"\d{10,}", str(phone))
        return m.group(0) if m else str(phone)

    def counts(self, phone):
        p = self.state["phones"].get(self._key(phone), {})
        return p.get("likes", 0), p.get("comments", 0)

    def check(self, phone, kind, text=None):
        """Return None if the step may run, else the reason it is blocked."""
        phone = self._key(phone)
        with self.lock:
            likes, comments = self.counts(phone)
            if kind == "like":
                if self.max_likes is not None and likes >= self.max_likes:
                    return f"daily like limit reached ({likes}/{self.max_likes}) for this phone"
                return None
            if kind == "comment_open":
                self.blocked.pop(phone, None)
                if self.max_comments is not None and comments >= self.max_comments:
                    self.blocked[phone] = f"daily comment limit reached ({comments}/{self.max_comments}) for this phone"
                return self.blocked.get(phone)
            if kind == "comment_type":
                norm = self._norm(text)
                if phone not in self.blocked and norm and norm in self.state["comments"]:
                    self.blocked[phone] = ("this exact comment was already used today; the same text from several accounts "
                                           "gets flagged")
                if phone not in self.blocked and norm:
                    self.state["comments"].append(norm)       # reserved now, so two phones cannot post the same text
                    self._save()
                return self.blocked.get(phone)
            if kind == "comment_send":
                return self.blocked.get(phone)
        return None

    def record(self, phone, kind):
        """Count a successful like or posted comment."""
        if kind not in ("like", "comment_send"):
            return
        phone = self._key(phone)
        with self.lock:
            p = self.state["phones"].setdefault(phone, {})
            key = "likes" if kind == "like" else "comments"
            p[key] = p.get(key, 0) + 1
            self._save()


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
def _day_file(log_dir):
    return os.path.join(log_dir, ".phone_minutes.json")


def daily_used_s(log_dir, today=None):
    """Cloud phone seconds already used today (by earlier runs and waves in this log directory)."""
    today = today or datetime.now().date().isoformat()
    try:
        with open(_day_file(log_dir), encoding="utf-8") as f:
            data = json.load(f)
        return float(data["seconds"]) if data.get("date") == today else 0.0
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


def add_daily_used_s(log_dir, seconds, today=None):
    today = today or datetime.now().date().isoformat()
    total = daily_used_s(log_dir, today) + max(0.0, seconds)
    try:
        os.makedirs(log_dir, exist_ok=True)
        with open(_day_file(log_dir), "w", encoding="utf-8") as f:
            json.dump({"date": today, "seconds": round(total, 1)}, f)
    except OSError:
        pass
    return total


STUCK_RE = re.compile(r"not in the foreground|stopped changing|did not appear within|still covering|could not confirm the description|"
                      r"could not read the screen|UI dump returned nothing", re.I)
NO_RESTART_ACTIONS = ("deep-link", "open-app", "force-stop", "check-device", "ready-check", "sleep", "screenshot", "key", "select-account", "trial-signup")


def _new_stats():
    return {"tasks": 0, "done": 0, "failed": 0, "skipped": 0, "ads_skipped": 0, "ads_wait_s": 0, "recoveries": 0, "problems": []}


def _tally(stats, task, status, out):
    """One task's result into the phone's running totals (for the one-row-per-phone report)."""
    stats["tasks"] += 1
    if status == "success":
        stats["done"] += 1
    elif status == "skipped":
        stats["skipped"] += 1
    else:
        stats["failed"] += 1
        label = str(task.get("task") or task.get("action") or "task")
        stats["problems"].append(f"{label}: {str(out.get('message', status))[:110]}")
    o = out.get("output")
    ads = o.get("ads") if isinstance(o, dict) and isinstance(o.get("ads"), dict) else (o if isinstance(o, dict) and "skips" in o else None)
    if ads:
        stats["ads_skipped"] += int(ads.get("skips") or 0)
        stats["ads_wait_s"] += int(ads.get("waited_s") or 0)


def _may_restart(task, kind):
    """Steps that are safe to repeat after restarting YouTube: never a like or comment, never a recipe flow, never the steps that
    open or close things themselves."""
    params = task.get("params") or {}
    return not (params.get("recipe") or kind in ENGAGE_KINDS or task.get("action") in NO_RESTART_ACTIONS)


def _recoverable(status, out):
    """The failure looks like a frozen or crashed YouTube (not a rule, a limit or a wrong value)."""
    return status in ("failed", "timeout", "error") and (status == "timeout" or bool(STUCK_RE.search(str(out.get("message", "")))))


def _recover_and_retry(serial, task, last_open, status, run_id, task_timeout, shots_dir, reporter, name, out, account_cache=None):
    """Restart YouTube once, put the phone back where the earlier steps left it (re-open the last link and clear its ads) and run the
    failed step again. Returns the retried step's status, or the original status when the restart itself did not work."""
    reporter.event("warning", f"YouTube looks stuck ({str(out.get('message', status))[:120]}); restarting it once and retrying "
                              "this step", name, task.get("task_id", ""))
    ctx = Ctx(serial, task.get("task_id", "") + "-recover", run_id, time.monotonic() + 300, shots_dir)
    try:
        _r_force_stop(ctx, {"name": "youtube"})
        ctx.wait(3)
        if last_open:
            ACTIONS[last_open["action"]]["run"](ctx, last_open["params"])
            ctx.wait(12)
            if task.get("action") in ("pause-video", "play-video", "seek-video"):
                _r_clear_ads(ctx, {"max_wait_s": 150, "basic": True})
    except Exception as e:
        reporter.event("warning", f"the restart did not work: {type(e).__name__}: {e}", name, task.get("task_id", ""))
        out["_report"]()
        return status
    retry = {}
    new = execute_task(serial, task, run_id, 0, task_timeout, shots_dir, reporter, outcome=retry, account_cache=account_cache)
    out.clear()
    out.update(retry)
    return new


def execute_task(device, task, run_id, retries, task_timeout, shots_dir, reporter, outcome=None, hold=False, account_cache=None):
    """Run one task with retries and report the final outcome. Never raises."""
    started = time.monotonic()
    attempts, result, status = 0, None, "failed"
    params = task.get("params") or {}
    acct_raw = params.get("account")
    has_acct = acct_raw not in (None, "") and task["action"] != "select-account"
    if params.get("recipe"):
        retries = 0              # never re-run a like/comment flow: a second Like tap un-likes, and a retry could double-post
    for attempt in range(1, retries + 2):
        attempts = attempt
        limit_fn = ACTIONS[task["action"]].get("timeout")           # a task type may need longer than the global limit
        limit = max(task_timeout, limit_fn(params)) if limit_fn else task_timeout
        if has_acct:
            limit += 90
        deadline = time.monotonic() + limit
        ctx = Ctx(device, task["task_id"], run_id, deadline, shots_dir)
        ctx.phone_id = gl_cloudadb.phone_id(task["device"]) if gl_cloudadb.is_cloud_device(task.get("device")) else ""
        ctx.account_cache = account_cache
        try:
            state = ctx.state()
            if state != "device":
                time.sleep(2)
                state = ctx.state()
            if state != "device":
                result, status = fail(f"device offline ({state})"), "offline"
            else:
                acct_meta = None
                if has_acct:
                    spec = _parse_account_spec(acct_raw)
                    if account_cache is not None and account_cache.get("spec") == spec["key"]:
                        acct_meta = {"active_account": account_cache["active"], "account_switched": False}
                    else:
                        ens = _ensure_youtube_account(ctx, acct_raw)
                        if ens["status"] != "success":
                            result, status = fail(f"account switch failed before {task['action']}: {ens['message']}", ens.get("output")), ens["status"]
                        else:
                            eo = ens.get("output") or {}
                            acct_meta = {
                                "active_account": eo.get("active_account", spec["label"]),
                                "account_switched": bool(eo.get("switched")),
                            }
                            if account_cache is not None:
                                account_cache["spec"] = spec["key"]
                                account_cache["active"] = acct_meta["active_account"]
                if not has_acct or acct_meta is not None:
                    result = ACTIONS[task["action"]]["run"](ctx, params)
                    status = result["status"]
                    if acct_meta:
                        existing_out = result.get("output")
                        if isinstance(existing_out, dict):
                            merged = dict(existing_out)
                            merged.update(acct_meta)
                            result = dict(result, output=merged)
                        elif existing_out is None:
                            result = dict(result, output=dict(acct_meta))
                        else:
                            result = dict(result, output={"value": existing_out, **acct_meta})
                        if acct_meta.get("account_switched") and status == "success":
                            result = dict(result, message=f"[switched -> {acct_meta['active_account']}] {result['message']}")
        except TaskError as e:
            result, status = fail(str(e)), "error"
            break  # invalid task: retrying cannot help
        except TaskTimeout as e:
            result, status = fail(str(e)), "timeout"
            break
        except Exception as e:  # never let one task kill the worker
            result, status = fail(f"{type(e).__name__}: {e}"), "error"
        if status in ("success", "skipped"):
            break
        if has_acct and result and "was not found in the phone's Accounts list" in str(result.get("message", "")):
            break
        if result and "human_verification_gate" in str(result.get("message", "")):
            break
        if attempt <= retries:
            reporter.event("warning", f"attempt {attempt} {status}: {result['message']}; retrying", getattr(device, "label", device), task["task_id"])
            time.sleep(min(2 ** attempt, 10))
    duration = time.monotonic() - started
    if outcome is not None:
        outcome.update(message=result["message"], output=result.get("output"))
        if hold:        # the caller may restart the app and retry: it publishes the result later (outcome["_report"]())
            def _publish():
                outcome["report_response"] = reporter.report(task, status, attempts, duration, result["message"], result.get("output"))
                return outcome["report_response"]
            outcome["_report"] = _publish
            return status
    rep_res = reporter.report(task, status, attempts, duration, result["message"], result.get("output"))
    if outcome is not None:
        outcome["report_response"] = rep_res
    return status


def run_bulk(tasks=None, client=None, devices=None, retries=1, max_workers=8, max_tasks=None,
             task_timeout=120, task_delay=0.0, dry_run=False, log_dir=None, run_id=None,
             cloud=False, max_cloud_phones=2, cloud_up_timeout=180,
             only_cloud=False, max_runtime=None, on_failure="continue", probe=False, transport="adb",
             max_phone_minutes=None, daily_phone_minutes=None, cost_per_minute=None, currency="USD",
             max_likes_per_day=None, max_comments_per_day=None, wait_jitter=0.0, tap_jitter=0.0, start_stagger=0.0):
    """Run tasks in parallel, one worker per phone. `tasks` = local list; otherwise tasks are claimed from `client`'s sheet.

    Local ADB phones are addressed by serial. GeeLark cloud phones are addressed as `cloud:<phone_id>`; they are only
    started when `cloud=True` (they bill per minute), only take tasks addressed to them, and are always stopped.

    Unattended use: `only_cloud=True` ignores local ADB phones and tasks without a `cloud:` device. A sheet run with
    nothing to do returns {"status": "idle"} without writing anything, so polling it every few minutes is free.
    `max_runtime` (seconds) stops *new* tasks from starting; `on_failure="stop"` skips a phone's remaining tasks after one fails.
    Spend caps (minutes, None = off): `max_phone_minutes` stops one cloud phone taking new tasks once it has been up that long;
    `daily_phone_minutes` stops every phone from taking new work, and new phones from starting, once the day's total
    (this run plus earlier runs today) reaches it. Tasks left over stay pending."""
    if transport not in ("adb", "api"):
        return {"status": "error", "message": "transport must be 'adb' or 'api'"}
    run_id = run_id or f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    started = gl_sheets.now_iso()
    local_mode = tasks is not None
    if not local_mode and not client:
        return {"status": "error", "message": "No task source: pass --tasks FILE or set GEELARK_SHEETS_URL / GEELARK_SHEETS_SECRET."}
    if dry_run and not local_mode:
        return {"status": "error", "message": "--dry-run needs --tasks FILE (claiming from the sheet would modify it)."}

    reporter = gl_sheets.Reporter(run_id, None if dry_run else client, log_dir)
    shots_dir = os.path.join(reporter.log_dir, "shots", run_id)
    global _WAIT_JITTER, _TAP_JITTER, _GUARD
    _WAIT_JITTER, _TAP_JITTER = float(wait_jitter or 0.0), float(tap_jitter or 0.0)
    guard = EngagementGuard(reporter.log_dir, max_likes_per_day, max_comments_per_day)
    _GUARD = guard

    # Validate local tasks up front; invalid ones are reported, not silently dropped.
    queue, invalid = [], []
    if local_mode:
        for raw in tasks:
            try:
                queue.append(normalize_task(raw))
            except TaskError as e:
                invalid.append((raw, str(e)))
    if dry_run:
        cloud_targets = sorted({t["device"] for t in queue if gl_cloudadb.is_cloud_device(t["device"])})
        return {"status": "success", "dry_run": True, "run_id": run_id,
                "valid": [{"task_id": t["task_id"], "device": t["device"] or "any", "action": t["action"]} for t in queue],
                "invalid": [{"task_id": str((r or {}).get("task_id", "")) if isinstance(r, dict) else "", "error": e} for r, e in invalid],
                "cloud_phones_needed": cloud_targets}

    if client and not local_mode:
        flushed = gl_sheets.flush_spool(client, log_dir)
        if flushed["sent"]:
            reporter.event("info", f"replayed {flushed['sent']} spooled report(s) from an earlier run")
    if only_cloud:
        cloud = True
    pending = {"devices": [], "blank": 0}
    if not local_mode:
        try:
            pending = client.pending_summary()
        except gl_sheets.SheetsError as e:
            return {"status": "error", "message": f"could not read the task queue: {e}", "run_id": run_id}
        cloud_pending = [d for d in pending["devices"] if gl_cloudadb.CLOUD_DEVICE_RE.match(d)]
        relevant = cloud_pending if only_cloud else pending["devices"] + (["*"] if pending["blank"] else [])
        if not relevant:
            return {"status": "idle", "run_id": run_id, "message": "no waiting tasks for this runner",
                    "waiting_without_cloud_device": pending["blank"] if only_cloud else 0}
        if probe:  # cheap "is there anything to do?" check for schedulers: needs only the sheet, starts nothing
            return {"status": "work", "run_id": run_id, "waiting_devices": relevant}
    leftovers = gl_cloudadb.leftover_phones(reporter.log_dir)
    if leftovers:
        reporter.event("warning", f"cloud phone(s) from an interrupted run may still be billing: {', '.join(leftovers)}. "
                                  "Run `bulk-cloud-stop` to stop them.")
    if client and not dry_run:        # finish cost rows an earlier run left open (killed, crashed, sandbox lost)
        try:
            rec = gl_costs.reconcile_costs(client, None, cost_per_minute, currency, max_phone_minutes)
            if rec["closed"]:
                reporter.event("info", f"booked {len(rec['closed'])} cost row(s) an earlier run left open (estimated)")
        except Exception as e:
            reporter.event("warning", f"could not reconcile open cost rows: {e}")

    # Workers: (claim name, adb serial). Cloud phones get their serial only after they have been started.
    online = [] if only_cloud else (devices or gl_adb.list_devices(use_cache=False))
    local_workers = [(d, d) for d in online if gl_adb._SERIAL_RE.match(d) and not gl_cloudadb.is_cloud_device(d)][:max(1, max_workers)]

    wanted_cloud = set()
    try:
        if local_mode:
            wanted_cloud = {t["device"] for t in queue}
        else:
            wanted_cloud = set(pending["devices"])
    except gl_sheets.SheetsError as e:
        reporter.event("error", f"could not read pending devices: {e}")
    wanted_cloud = sorted(d for d in wanted_cloud if gl_cloudadb.CLOUD_DEVICE_RE.match(d))
    cloud_workers = []
    if wanted_cloud and not cloud:
        reporter.event("info", f"{len(wanted_cloud)} cloud phone(s) have waiting tasks ({', '.join(wanted_cloud)}); "
                               "not started. Re-run with --cloud to start them (cloud phones bill per minute).")
    elif wanted_cloud:
        cloud_workers = [(d, None) for d in wanted_cloud[:max(0, max_cloud_phones)]]
        if len(wanted_cloud) > len(cloud_workers):
            reporter.event("warning", f"cloud phone limit {max_cloud_phones} reached; left pending: {', '.join(wanted_cloud[len(cloud_workers):])}")

    workers = local_workers + cloud_workers
    if not workers:
        reporter.event("error", "no ADB devices available")
        reporter.summary(started, [], 0, notes="no devices")
        return {"status": "error", "message": "No ADB devices found (run `adb devices`).", "run_id": run_id, "log": reporter.log_path}
    reporter.event("info", f"run started on {len(workers)} phone(s): {', '.join(n for n, _ in workers)}")

    for raw, err in invalid:
        reporter.report({"task_id": str((raw or {}).get("task_id", "")) if isinstance(raw, dict) else "",
                         "device": "", "action": str((raw or {}).get("action", "")) if isinstance(raw, dict) else ""},
                        "error", 0, 0, f"invalid task: {err}")

    # cloud phones are started/stopped over ADB (via the cloud-adb skill) or purely over GeeLark's HTTPS API
    up_fn = gl_transport.cloud_up if transport == "api" else gl_cloudadb.cloud_up
    down_fn = gl_transport.cloud_down if transport == "api" else gl_cloudadb.cloud_down

    lock = threading.Lock()
    deadline = (time.monotonic() + max_runtime) if max_runtime else None
    limit_logged = {"done": False}
    budget = {"left": max_tasks if max_tasks else float("inf"), "total": len(invalid)}
    stop = threading.Event()
    cloud_state = {"started": set(), "stopped": set(), "handed_off": set(), "billed_s": 0.0, "stop_failures": [], "active": {}, "per_phone_s": {}}
    phone_cap_s = max_phone_minutes * 60 if max_phone_minutes else None
    daily_cap_s = daily_phone_minutes * 60 if daily_phone_minutes else None
    daily_prior_s = daily_used_s(reporter.log_dir) if daily_cap_s else 0.0
    cap_hit = {"phone": set(), "daily": False}

    def daily_spent_s():
        with lock:
            now = time.monotonic()
            return daily_prior_s + cloud_state["billed_s"] + sum(now - t0 for t0 in cloud_state["active"].values())

    def cap_reached(name, started_at):
        """Why this cloud phone should stop taking work, or None. Logged once per phone / once per run."""
        if started_at is None:
            return None
        if phone_cap_s and time.monotonic() - started_at > phone_cap_s:
            with lock:
                first = name not in cap_hit["phone"]
                cap_hit["phone"].add(name)
            if first:
                reporter.event("warning", f"per-phone cap ({max_phone_minutes:g} min) reached; no new tasks on this phone, "
                                          "remaining tasks stay pending", name)
            return "phone"
        if daily_cap_s and daily_spent_s() >= daily_cap_s:
            with lock:
                first = not cap_hit["daily"]
                cap_hit["daily"] = True
            if first:
                reporter.event("warning", f"daily cap ({daily_phone_minutes:g} phone-minutes) reached; no new work or phones "
                                          "will start, remaining tasks stay pending")
            return "daily"
        return None

    def reserve():
        with lock:
            if budget["left"] <= 0:
                return False
            budget["left"] -= 1
            return True

    def give_back():
        with lock:
            budget["left"] += 1

    def next_local(name, exact):
        with lock:
            for i, t in enumerate(queue):
                if t["device"] == name or (t["device"] == "" and not exact):
                    return queue.pop(i)
        return None

    def next_sheet(name, exact):
        try:
            got = client.claim(name, limit=1, exact=exact)
        except gl_sheets.SheetsError as e:
            raise RuntimeError(str(e))
        if not got:
            return None
        try:
            return normalize_task(dict(got[0], device=got[0].get("device") or ""))
        except TaskError as e:
            raw = got[0]
            reporter.report({"task_id": raw.get("task_id", ""), "device": name, "action": raw.get("action", "")},
                            "error", 0, 0, f"invalid task: {e}")
            with lock:
                budget["total"] += 1
            return "invalid"

    phone_stats = {}

    def work(name, serial, exact, started_at=None):
        """Take tasks for phone `name` one at a time and run them over `serial` until none are left."""
        failures = 0
        phone_failed = False
        recoveries, last_open = 0, None
        account_cache = {}
        stats = phone_stats.setdefault(name, _new_stats())
        while not stop.is_set():
            if cap_reached(name, started_at):
                return
            if deadline and time.monotonic() > deadline:
                with lock:
                    first = not limit_logged["done"]
                    limit_logged["done"] = True
                if first:
                    reporter.event("warning", f"max runtime ({max_runtime / 60:.0f} min) reached; no new tasks will start, "
                                              "remaining tasks stay pending")
                return
            if not reserve():
                return
            try:
                task = next_local(name, exact) if local_mode else next_sheet(name, exact)
            except Exception as e:
                give_back()
                failures += 1
                reporter.event("error", f"could not fetch tasks: {e}", name)
                # Apps Script answers some requests with an HTML error page when many phones claim at once (seen: 27 in one
                # wave). Giving up after three left tasks pending; back off with jitter and keep trying for about two minutes.
                if failures >= CLAIM_RETRIES:
                    return
                time.sleep(min(30.0, 3.0 * failures) + random.random() * 2)
                continue
            failures = 0
            if task is None:
                give_back()
                return
            if task == "invalid":
                continue
            with lock:
                budget["total"] += 1
            if phone_failed and on_failure == "stop":
                reporter.report(dict(task, device=name), "skipped", 0, 0,
                                "skipped: an earlier task on this phone failed (on_failure = stop)")
                _tally(stats, task, "skipped", {})
                continue
            kind = (task.get("params") or {}).get("engage")
            if kind in ENGAGE_KINDS:
                why = guard.check(name, kind, (task.get("params") or {}).get("text"))
                if why:
                    reporter.report(dict(task, device=name), "skipped", 0, 0, "skipped (account safety): " + why)
                    _tally(stats, task, "skipped", {})
                    continue
            out = {}
            hold = recoveries < 1 and _may_restart(task, kind)
            status = execute_task(serial, dict(task, device=name), run_id, retries, task_timeout, shots_dir, reporter,
                                  outcome=out, hold=hold, account_cache=account_cache)
            if hold:
                if _recoverable(status, out):
                    recoveries += 1
                    stats["recoveries"] += 1
                    status = _recover_and_retry(serial, dict(task, device=name), last_open, status, run_id, task_timeout,
                                                shots_dir, reporter, name, out, account_cache=account_cache)
                else:
                    out["_report"]()
            if status == "success" and task.get("action") in ("deep-link", "open-app"):
                last_open = {"action": task["action"], "params": dict(task.get("params") or {})}
            _tally(stats, task, status, out)
            rep_resp = out.get("report_response")
            if isinstance(rep_resp, dict) and rep_resp.get("handoff_hold") and gl_cloudadb.is_cloud_device(name):
                with lock:
                    cloud_state["handed_off"].add(name)
                return
            if status == "success" and kind in ENGAGE_KINDS:
                guard.record(name, kind)
            if status in ("failed", "timeout", "offline"):
                phone_failed = True
            if task_delay:
                time.sleep(task_delay)

    def fail_pending(name, reason):
        """A phone that cannot be started would otherwise leave its tasks pending forever (and, in a later wave, take another
        slot to fail again). Report each of its waiting tasks as failed with the reason, so the sheet shows it."""
        for _ in range(500):
            try:
                task = next_local(name, True) if local_mode else next_sheet(name, True)
            except Exception as e:
                reporter.event("error", f"could not fail the waiting tasks of {name}: {e}", name)
                return
            if task is None:
                return
            if task == "invalid":
                continue
            with lock:
                budget["total"] += 1
            reporter.report(dict(task, device=name), "failed", 0, 0, f"phone could not be started: {reason}"[:300])

    def stop_cloud(name, final=False):
        """Stop a cloud phone. The worker's attempt may fail; the final sweep gets a second chance and only then
        is a failure recorded as an error (the phone may still be billing)."""
        pid = gl_cloudadb.phone_id(name)
        with lock:
            if name in cloud_state["stopped"] or name not in cloud_state["started"]:
                return
        try:
            down_fn(pid, reporter.log_dir)
            with lock:
                cloud_state["stopped"].add(name)
            reporter.event("info", f"cloud phone {pid} stopped", name)
        except gl_cloudadb.CloudError as e:
            if not final:
                reporter.event("warning", f"stopping {pid} failed, will retry before the run ends: {e}", name)
                return
            with lock:
                cloud_state["stop_failures"].append(pid)
            reporter.event("error", f"STOP FAILED, {pid} may still be billing: {e}", name)

    def cloud_worker(name, worker_idx=0):
        pid = gl_cloudadb.phone_id(name)
        if daily_cap_s and daily_spent_s() >= daily_cap_s:      # never start a phone once the day's cap is used up
            cap_reached(name, time.monotonic())
            return
        if worker_idx > 0 and start_stagger and start_stagger > 0:  # phone #1 starts at 0s; phones 2..N stagger out
            delay = random.uniform(0, float(start_stagger))
            reporter.event("info", f"random start delay: waiting {delay / 60:.1f} min before starting this phone", name)
            if stop.wait(delay):
                return
        t0 = time.monotonic()
        started_iso = gl_sheets.now_iso()
        with lock:
            cloud_state["started"].add(name)  # recorded before `up` so a half-started phone is still stopped
            cloud_state["active"][name] = t0
        try:
            reporter.cost_open(name, pid, started_iso, currency)      # booked as open now, so a dead run still leaves a trace
        except Exception as e:
            reporter.event("warning", f"could not record the cost start: {e}", name)
        try:
            reporter.event("info", f"starting cloud phone {pid} (billing starts)", name)
            serial = up_fn(pid, reporter.log_dir, cloud_up_timeout)
            reporter.event("info", f"cloud phone {pid} ready as {getattr(serial, 'label', serial)} after {time.monotonic() - t0:.0f}s", name)
            work(name, serial, True, started_at=t0)
        except gl_cloudadb.CloudError as e:
            reporter.event("error", str(e), name)
            phone_stats.setdefault(name, _new_stats())["problems"].append(f"phone did not start: {str(e)[:110]}")
            fail_pending(name, str(e))
        except Exception as e:
            reporter.event("error", f"cloud worker crashed: {type(e).__name__}: {e}", name)
        finally:
            up_s = time.monotonic() - t0
            with lock:
                is_handed_off = (name in cloud_state["handed_off"]) and not stop.is_set()
                cloud_state["active"].pop(name, None)
                cloud_state["billed_s"] += up_s
                cloud_state["per_phone_s"][name] = up_s
            if is_handed_off:
                gl_cloudadb._registry_update(reporter.log_dir, lambda d: d.pop(pid, None))
                reporter.event("info", f"cloud phone {pid} held open under timed Handoff lease", name)
                try:
                    reporter.cost(name, pid, up_s / 60, cost_per_minute, currency, status="open",
                                  started=started_iso, note="handoff_open")
                except Exception as e:
                    reporter.event("warning", f"could not update handoff open cost: {e}", name)
            else:
                stop_cloud(name)
                try:
                    reporter.cost(name, pid, up_s / 60, cost_per_minute, currency, status="closed",
                                  started=started_iso, ended=gl_sheets.now_iso())
                except Exception as e:                 # a cost row must never break a run or hide a stopped phone
                    reporter.event("warning", f"could not record the cost: {e}", name)

    threads = [threading.Thread(target=work, args=(n, s, False), name=f"bulk-{n}", daemon=True) for n, s in local_workers]
    threads += [threading.Thread(target=cloud_worker, args=(n, idx), name=f"bulk-{n}", daemon=True) for idx, (n, _) in enumerate(cloud_workers)]
    interrupted = False
    prev_sigterm = None
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
        def _on_sigterm(_signum, _frame):
            stop.set()
        try:
            prev_sigterm = signal.signal(signal.SIGTERM, _on_sigterm)
        except (OSError, ValueError):
            prev_sigterm = None
    try:
        for t in threads:
            t.start()
        for t in threads:
            while t.is_alive():
                if stop.is_set() and not interrupted:
                    interrupted = True
                t.join(0.5)
    except KeyboardInterrupt:
        interrupted = True
        stop.set()
        reporter.event("warning", "interrupted; finishing in-flight tasks and stopping cloud phones")
        for t in threads:
            t.join(60)
    finally:
        if prev_sigterm is not None:
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
            except (OSError, ValueError):
                pass
        # Billing safety net: whatever happened above, stop every cloud phone this run started (unless transferred to a Handoff lease).
        for name in sorted(cloud_state["started"]):
            if not interrupted and name in cloud_state["handed_off"]:
                continue
            stop_cloud(name, final=True)

    for pname in sorted(phone_stats):          # one summary row per phone for the sheet's Phone report tab
        try:
            reporter.phone_report(pname, phone_stats[pname])
        except Exception as e:
            reporter.event("warning", f"could not record the phone report: {e}", pname)

    # Local tasks nobody could run are reported, not dropped.
    for t in queue:
        why = ("cloud phone not started (use --cloud)" if gl_cloudadb.is_cloud_device(t["device"])
               else f"device '{t['device']}' not connected or run ended before it was reached")
        reporter.report(t, "skipped", 0, 0, why)
        budget["total"] += 1

    day_total_s = add_daily_used_s(reporter.log_dir, cloud_state["billed_s"]) if (daily_cap_s and cloud_state["billed_s"]) else daily_prior_s
    notes = []
    if interrupted:
        notes.append("interrupted")
    if cap_hit["daily"]:
        notes.append("daily phone-minute cap reached")
    if cap_hit["phone"]:
        notes.append(f"per-phone cap reached on {len(cap_hit['phone'])} phone(s)")
    if cloud_state["started"]:
        notes.append(f"cloud phones: {len(cloud_state['started'])}, ~{cloud_state['billed_s'] / 60:.1f} phone-minutes")
    if cloud_state["stop_failures"]:
        notes.append("STOP FAILED: " + ",".join(cloud_state["stop_failures"]))
    summary = reporter.summary(started, [n for n, _ in workers], budget["total"], "; ".join(notes))
    return {"status": "success", "run_id": run_id, "workers": [n for n, _ in workers], "total": summary["total"],
            "success": summary["success"], "failed": summary["failed"], "other": summary["other"],
            "log": reporter.log_path, "sheet_write_failures": reporter.sheet_failures, "interrupted": interrupted,
            "transport": transport,
            "cloud": {"started": sorted(cloud_state["started"]), "stopped": sorted(cloud_state["stopped"]),
                      "stop_failures": cloud_state["stop_failures"],
                      "phone_minutes": round(cloud_state["billed_s"] / 60, 1),
                      "per_phone_minutes": {n: round(s / 60, 2) for n, s in sorted(cloud_state["per_phone_s"].items())},
                      "estimated_cost": round(cloud_state["billed_s"] / 60 * cost_per_minute, 4) if cost_per_minute else None,
                      "currency": currency},
            "caps": {"daily_phone_minutes": daily_phone_minutes, "daily_used_minutes": round(day_total_s / 60, 1),
                     "max_phone_minutes": max_phone_minutes, "daily_cap_reached": cap_hit["daily"],
                     "phones_capped": sorted(cap_hit["phone"])}}
