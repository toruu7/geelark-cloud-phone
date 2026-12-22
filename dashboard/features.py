"""Extended sheet-tab features for the dashboard (standard library only):

* Personas & account resolution / active-channel sync
* Feed & randomised daily watch/browse plan
* Trials tracker & standard step-flow queue
* Warmup native GeeLark RPA launcher, status refresh, and phone stop
* Weekly QA Targets rotation & Handoff checklist (mail.tm disposable inbox + OTP fetch, stopping strictly before any human gate)
"""

import hashlib
import importlib.util
import json
import os
import random
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta

from . import drafting as D
from .store import EDITABLE
from .timeutil import iso, parse_iso

GEELARK_OPENAPI_BASE = "https://openapi.geelark.com"
MAILTM_API_BASE = "https://api.mail.tm"
WARMUP_TASK_STATUS = {1: "Waiting", 2: "In progress", 3: "Completed", 4: "Failed", 7: "Cancelled"}
WARMUP_PHONE_STATUS = {0: "Started (Running)", 1: "Starting", 2: "Shut down", 3: "Expired"}
AUTH_ERR_CODES = {40002, 40003, 40011, 40012, 40014, 41000, 41001}
PERSONA_SLOTS = ["Slot 1 - Main", "Slot 2 - Business", "Slot 3 - AI & Tech", "Slot 4 - Fitness & Lifestyle"]


def _truthy(v):
    return v is True or str(v).strip().lower() in ("true", "yes", "y", "1", "on", "checked")


def _blank(v):
    return v is None or str(v).strip() == ""


def _int_between(v, default, lo, hi):
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _norm_handle(h):
    s = str(h or "").strip().lower()
    return s[1:] if s.startswith("@") else s


def _persona_display(p):
    name = str(p.get("channel_name") or "").strip()
    handle = str(p.get("handle") or "").strip()
    if name and handle:
        return f"{name} ({handle if handle.startswith('@') else '@' + handle})"
    return name or handle


class FeaturesMixin:
    # ---------------------------------------------------------------------------------------------------------------
    # Personas & account resolution
    # ---------------------------------------------------------------------------------------------------------------
    def personas_for_phone(self, phone_name, created_only=False):
        target = str(phone_name or "").strip().lower()
        out = []
        for r in self.s.rows("personas"):
            if str(r.get("phone") or "").strip().lower() != target:
                continue
            if created_only and not r.get("created"):
                continue
            out.append(r)
        return out

    def active_persona_display(self, phone_name):
        rows = self.personas_for_phone(phone_name, created_only=True)
        for r in rows:
            if r.get("active_on_phone"):
                return _persona_display(r)
        return _persona_display(rows[0]) if rows else ""

    def resolve_account_for_phone(self, phone_name, raw_account):
        if _blank(raw_account):
            return ""
        want = str(raw_account).strip()
        want_low = want.lower()
        want_handle = _norm_handle(want)
        # Strip display format "Name (@handle)" or "Name (Slot ...)" when matching
        m_paren = re.match(r"^(.+?)\s*\(([^)]+)\)\s*$", want)
        paren_left = m_paren.group(1).strip().lower() if m_paren else ""
        paren_right = _norm_handle(m_paren.group(2)) if m_paren else ""

        all_phone = self.personas_for_phone(phone_name, created_only=False)
        for r in all_phone:
            slot = str(r.get("slot") or "").strip()
            slot_low = slot.lower()
            slot_prefix = slot_low.split("-")[0].strip() if "-" in slot_low else slot_low
            cname = str(r.get("channel_name") or "").strip()
            handle = str(r.get("handle") or "").strip()
            h_norm = _norm_handle(handle)
            matched = (
                (slot_low and (want_low == slot_low or (slot_prefix and want_low == slot_prefix)))
                or (cname and (want_low == cname.lower() or paren_left == cname.lower()))
                or (h_norm and (want_handle == h_norm or paren_right == h_norm))
            )
            if matched:
                if not r.get("created"):
                    raise ValueError(f'persona "{want}" is not marked created for {phone_name} in the Personas tab')
                return cname or handle or want

        if want_low.startswith("slot "):
            raise ValueError(f'persona "{want}" was not found (or not created) for {phone_name} in the Personas tab')
        return want

    def sync_persona_active(self, phone_name, active_account):
        if _blank(phone_name) or _blank(active_account):
            return False
        want = str(active_account).strip()
        want_low = want.lower()
        want_h = _norm_handle(want)
        m_paren = re.match(r"^(.+?)\s*\(([^)]+)\)\s*$", want)
        left_low = m_paren.group(1).strip().lower() if m_paren else ""
        right_h = _norm_handle(m_paren.group(2)) if m_paren else ""

        rows = self.personas_for_phone(phone_name, created_only=True)
        hit_id = None
        for r in rows:
            cname = str(r.get("channel_name") or "").strip().lower()
            h_norm = _norm_handle(r.get("handle"))
            if (cname and (cname == want_low or cname == left_low)) or (h_norm and (h_norm == want_h or h_norm == right_h)):
                hit_id = r["id"]
                break
        if hit_id is None:
            return False
        for r in self.personas_for_phone(phone_name, created_only=False):
            should = r["id"] == hit_id
            if bool(r.get("active_on_phone")) != should:
                self.s.update_row("personas", r["id"], {"active_on_phone": should})
        return True

    def personas_summary(self):
        rows = self.s.rows("personas")
        by_slot = {s: {"total": 0, "created": 0} for s in PERSONA_SLOTS}
        active = 0
        for r in rows:
            slot = str(r.get("slot") or "").strip()
            bucket = next((s for s in PERSONA_SLOTS if slot.lower().startswith(s.split("-")[0].strip().lower())), None)
            if bucket:
                by_slot[bucket]["total"] += 1
                if r.get("created"):
                    by_slot[bucket]["created"] += 1
            if r.get("created") and r.get("active_on_phone"):
                active += 1
        return {
            "total": len(rows),
            "created": sum(1 for r in rows if r.get("created")),
            "active": active,
            "slots": by_slot,
        }

    # ---------------------------------------------------------------------------------------------------------------
    # Feed & randomised daily plan
    # ---------------------------------------------------------------------------------------------------------------
    def plan_feed(self, batch=None):
        settings = self.settings_map()
        day = (batch or self.today(settings))[:10]
        rng = random.Random(f"geelark-feed:{day}")
        phones_rows = [r for r in self.s.rows("phones") if r.get("enabled") and r.get("label") and str(r.get("group") or "").strip().lower() != "hold"]
        feed_rows = [r for r in self.s.rows("feed") if r.get("enabled") and not _blank(r.get("video_link"))]

        run_prob = _int_between(settings.get("run_probability_pct"), 85, 0, 100)
        sess_min = _int_between(settings.get("sessions_min"), 1, 1, 5)
        sess_max = _int_between(settings.get("sessions_max"), 2, sess_min, 5)
        vids_min = _int_between(settings.get("videos_min"), 2, 1, 12)
        vids_max = _int_between(settings.get("videos_max"), 6, vids_min, 12)
        dwell_min = _int_between(settings.get("dwell_min_s"), 25, 10, 600)
        dwell_max = _int_between(settings.get("dwell_max_s"), 150, dwell_min, 600)
        like_prob = _int_between(settings.get("like_prob_pct"), 35, 0, 100)
        search_prob = _int_between(settings.get("search_prob_pct"), 25, 0, 100)
        repeat_days = _int_between(settings.get("repeat_window_days"), 10, 0, 90)
        max_likes_raw = str(settings.get("max_likes_per_day") or "").strip()
        max_likes = _int_between(max_likes_raw, 999, 0, 999) if max_likes_raw != "" else 999
        fallback_terms = [t.strip() for t in str(settings.get("search_terms") or "").split(",") if t.strip()]

        cutoff = iso(self.clock() - timedelta(days=repeat_days)) if repeat_days > 0 else ""
        recent_tasks = self.s.query(
            "SELECT phone, task, value FROM tasks WHERE status IN ('pending','running','success') AND (? = '' OR COALESCE(created_at, finished_at, '') >= ?)",
            (cutoff, cutoff),
        )
        watched_by_phone = {}
        likes_today = {}
        for t in recent_tasks:
            vid = D.video_id(str(t.get("value") or "").split("|")[0].strip())
            if vid and t.get("phone"):
                watched_by_phone.setdefault(t["phone"], set()).add(vid)
        for t in self.s.query("SELECT phone, task FROM tasks WHERE substr(COALESCE(batch,''),1,10)=? AND status!='expired'", (day,)):
            if t.get("task") in ("Like video", "Like + comment on video"):
                likes_today[t["phone"]] = likes_today.get(t["phone"], 0) + 1

        out_rows = []
        skipped_rest = []
        row_idx = 0
        for ph in phones_rows:
            label = str(ph["label"]).strip()
            group = str(ph.get("group") or "").strip()
            if rng.randint(1, 100) > run_prob:
                skipped_rest.append(label)
                continue

            personas = self.personas_for_phone(label, created_only=True)
            chosen_p = next((p for p in personas if p.get("active_on_phone")), personas[0] if personas else None)
            account = (chosen_p.get("channel_name") or chosen_p.get("handle") or "") if chosen_p else ""
            p_terms = [t.strip() for t in str((chosen_p or {}).get("warmup_keywords") or "").split(",") if t.strip()]
            terms = p_terms or fallback_terms

            pool = []
            for fr in feed_rows:
                target = str(fr.get("phone") or "").strip()
                if target in ("", "All", "all", label, group):
                    vid = D.video_id(fr["video_link"])
                    if not vid or vid not in watched_by_phone.get(label, set()):
                        pool.append(str(fr["video_link"]).strip())

            sessions = rng.randint(sess_min, sess_max)
            phone_likes = likes_today.get(label, 0)
            used_links = set()
            for _ in range(sessions):
                row_idx += 1
                out_rows.append({"_row": row_idx, "enabled": True, "phone": label, "task": "Open YouTube", "value": "", "duration_s": "", "account": account})
                if terms and rng.randint(1, 100) <= search_prob:
                    row_idx += 1
                    out_rows.append({"_row": row_idx, "enabled": True, "phone": label, "task": "Search YouTube", "value": rng.choice(terms), "duration_s": "", "account": account})
                avail = [u for u in pool if u not in used_links]
                if avail:
                    k = min(len(avail), rng.randint(vids_min, vids_max))
                    picks = rng.sample(avail, k)
                    for link in picks:
                        used_links.add(link)
                        dwell = str(rng.randint(dwell_min, dwell_max))
                        row_idx += 1
                        out_rows.append({"_row": row_idx, "enabled": True, "phone": label, "task": "Watch YouTube video", "value": link, "duration_s": dwell, "account": account})
                        if ph.get("engage_ready") and phone_likes < max_likes and rng.randint(1, 100) <= like_prob:
                            phone_likes += 1
                            row_idx += 1
                            out_rows.append({"_row": row_idx, "enabled": True, "phone": label, "task": "Like video", "value": link, "duration_s": "", "account": account})
                else:
                    row_idx += 1
                    out_rows.append({"_row": row_idx, "enabled": True, "phone": label, "task": "Browse YouTube Shorts (~2 min)", "value": "", "duration_s": "", "account": account})
                row_idx += 1
                out_rows.append({"_row": row_idx, "enabled": True, "phone": label, "task": "Take screenshot", "value": "", "duration_s": "", "account": account})
                row_idx += 1
                out_rows.append({"_row": row_idx, "enabled": True, "phone": label, "task": "Close YouTube", "value": "", "duration_s": "", "account": account})

        return {"day": day, "rows": out_rows, "rest_phones": skipped_rest, "feed_pool": len(feed_rows)}

    def queue_feed(self, dry_run=False, hold_others=False, run=False, actor=None):
        settings = self.settings_map()
        if _truthy(settings.get("paused")) and not dry_run:
            return {"ok": False, "error": "paused"}
        if not dry_run and hasattr(self, "check_admission_budget"):
            adm = self.check_admission_budget(extra_min=1.0, settings=settings)
            if not adm["ok"]:
                return adm
        if run and not dry_run:
            bad = self.runner_wake_check() if hasattr(self, "runner_wake_check") else self.fire_check()
            if bad:
                return {"ok": False, "stage": "fire", "fire": bad}
        local = self.local_now(settings)
        batch = local.strftime("%Y-%m-%d") + "-feed-" + local.strftime("%H%M%S")
        plan = self.plan_feed(batch=batch)
        if not plan["rows"]:
            return {"ok": False, "error": "nothing_planned", "rest_phones": plan["rest_phones"], "feed_pool": plan["feed_pool"]}
        uname = str((actor or {}).get("username") or "")
        res = self.enqueue(batch=batch, rows=plan["rows"], row_label="Feed plan", dry_run=dry_run, hold_others=hold_others,
                           created_by=uname, trigger_source="feed")
        out = {"ok": True, "dry_run": dry_run, "result": res, "rest_phones": plan["rest_phones"], "feed_pool": plan["feed_pool"]}
        if not dry_run and res.get("enqueued"):
            if run:
                out["fire"] = self.wake_runner("feed") if hasattr(self, "wake_runner") else self.fire_routine()
            elif hasattr(self, "runner_mode") and self.runner_mode() == "integrated":
                out["fire"] = self.wake_runner("feed")
        return out

    # ---------------------------------------------------------------------------------------------------------------
    # Trials tracker & standard flow queue (strictly standard open/confirm steps; no anti-bot bypass)
    # ---------------------------------------------------------------------------------------------------------------
    def trials_expiring_soon_count(self, within_days=3):
        today = self.today()
        cutoff = (self.local_now() + timedelta(days=within_days)).strftime("%Y-%m-%d")
        n = 0
        for r in self.s.rows("trials"):
            st = str(r.get("status") or "").strip().lower()
            exp = str(r.get("expires_at") or "").strip()[:10]
            if st in ("active", "claimed") and exp and today <= exp <= cutoff:
                n += 1
        return n

    def trial_prepare_inbox(self, row_id):
        row = self.s.one("SELECT * FROM trials WHERE id=?", (row_id,))
        if not row:
            return {"ok": False, "error": "not_found"}
        mb = self._ensure_mailtm_account(row.get("account_email"), row.get("password"))
        if not mb.get("ok"):
            return mb
        self.s.update_row("trials", row_id, {
            "account_email": mb["email"],
            "password": mb["password"],
            "otp_inbox": "mail.tm",
            "note": "Disposable mail.tm inbox ready",
        })
        return {"ok": True, "email": mb["email"], "reused": bool(mb.get("reused"))}

    def plan_trials(self, prepare_inboxes=False, only_id=None):
        phones = self.read_phones()
        lib_names = {str(r.get("name") or "").strip() for r in self.s.rows("library")}
        use_signup = "Signup & verify trial" in lib_names
        target_id = int(only_id) if only_id else None
        rows_out, marks = [], []
        for idx, r in enumerate(self.s.rows("trials"), 1):
            if target_id is not None and int(r["id"]) != target_id:
                continue
            if not r.get("enabled"):
                continue
            st = str(r.get("status") or "").strip().lower()
            if st in ("queued", "active", "claimed", "cancelled", "expired", "handoff_needed"):
                continue
            phone = str(r.get("phone") or "").strip()
            url = str(r.get("offer_url") or "").strip()
            if not phone or phone not in phones:
                marks.append({"id": r["id"], "row": idx, "status": "error", "note": f'"{phone}" is not a single phone in the Phones tab'})
                continue
            head_url = url.split("|", 1)[0].strip()
            if not head_url.startswith(("http://", "https://")):
                marks.append({"id": r["id"], "row": idx, "status": "error", "note": "offer_url must start with https:// or http://"})
                continue

            em = str(r.get("account_email") or "").strip()
            pw = str(r.get("password") or "").strip()
            inbox_raw = str(r.get("otp_inbox") or "").strip()
            inbox_mode = (inbox_raw or "mail.tm").lower()
            is_google_sso = inbox_mode in ("google_sso", "google")
            is_imap = inbox_mode in ("imap", "outlook", "gmail", "fastmail")
            imap_host = str(self.env.get("TRIAL_IMAP_HOST") or "").strip()
            imap_user = str(self.env.get("TRIAL_IMAP_USER") or "").strip()
            eff_pw = pw

            if is_google_sso:
                inbox = "google_sso"
            elif is_imap:
                inbox = inbox_mode
                if not em and imap_user:
                    em = imap_user
                eff_pw = pw or str(self.env.get("TRIAL_IMAP_PASSWORD") or "").strip()
                if not em:
                    marks.append({"id": r["id"], "row": idx, "status": "error",
                                  "note": f"{inbox_mode} mode requires an Account email / alias (or TRIAL_IMAP_USER in .env)"})
                    continue
                if not eff_pw:
                    marks.append({"id": r["id"], "row": idx, "status": "error",
                                  "note": f"{inbox_mode} mode requires a Password on the row (or TRIAL_IMAP_PASSWORD in .env)"})
                    continue
            else:
                inbox = inbox_raw or "mail.tm"
                if prepare_inboxes and (not em or (inbox.lower() in ("", "mail.tm") and not pw)):
                    mb = self._ensure_mailtm_account(em, pw)
                    if not mb.get("ok"):
                        marks.append({"id": r["id"], "row": idx, "status": "error", "note": "mail.tm inbox error: " + str(mb.get("error"))})
                        continue
                    em, pw, eff_pw, inbox = mb["email"], mb["password"], mb["password"], "mail.tm"
                    self.s.update_row("trials", r["id"], {"account_email": em, "password": pw, "otp_inbox": "mail.tm"})

            success_text = str(r.get("success_text") or "").strip()
            p_info = self._pick_warmup_persona(phone, "Slot 2 - Business") or self._pick_warmup_persona(phone, "Active on Phone")
            full_name = str((p_info or {}).get("channel_name") or "Alex River").strip()

            if use_signup:
                extra = {"otp_inbox": inbox or "mail.tm", "full_name": full_name, "trial_id": int(r["id"])}
                has_vision_key = bool(str(self.env.get("GEMINI_API_KEY") or "").strip() or str(self.env.get("OPENROUTER_VISION_MODEL") or "").strip())
                if _truthy(self.settings_map().get("visual_gate_check", "FALSE")) or (is_google_sso and has_vision_key):
                    extra["visual_gate_check"] = True
                if is_google_sso:
                    extra["google_sso"] = True
                if em:
                    extra["email"] = em
                ph_row = next((x for x in self.s.rows("phones") if str(x.get("label") or "").strip() == phone), None)
                ph_num = str((ph_row or {}).get("phone_number") or "").strip()
                if ph_num:
                    extra["phone_number"] = ph_num
                if eff_pw and not is_google_sso:
                    extra["mail_password"] = eff_pw
                if is_imap:
                    if imap_host:
                        extra["imap_host"] = imap_host
                    if imap_user:
                        extra["imap_user"] = imap_user
                if success_text:
                    extra["success_text"] = success_text
                if r.get("app"):
                    extra["company"] = str(r.get("app")).strip()[:40] + " QA"
                rows_out.append({
                    "_row": idx,
                    "_trial_id": r["id"],
                    "_extra_params": extra,
                    "enabled": True,
                    "phone": phone,
                    "task": "Signup & verify trial",
                    "value": url,
                    "duration_s": "",
                    "account": "",
                })
            else:
                steps = [
                    {"action": "open-app", "name": "chrome"},
                    {"action": "deep-link", "url": url, "package": "com.android.chrome"},
                    {"action": "sleep", "seconds": 12},
                ]
                if success_text:
                    steps.append({"action": "assert-text", "text": success_text})
                steps.extend([{"action": "screenshot"}, {"action": "force-stop", "name": "chrome"}])
                rows_out.append({
                    "_row": idx,
                    "_trial_id": r["id"],
                    "enabled": True,
                    "phone": phone,
                    "task": "Claim trial",
                    "value": json.dumps(steps),
                    "duration_s": "",
                    "account": "",
                })
            mode_tag = " (Google SSO)" if is_google_sso else (f" ({em})" if em else "")
            marks.append({"id": r["id"], "row": idx, "status": "queued", "note": f"Queued for {phone}{mode_tag}"})
        return {"rows": rows_out, "marks": marks}

    def queue_trials(self, dry_run=False, hold_others=False, force=False, run=False, actor=None, only_id=None):
        settings = self.settings_map()
        if _truthy(settings.get("paused")) and not dry_run:
            return {"ok": False, "error": "paused"}
        if not force and not _truthy(settings.get("trial_claim_enabled", "FALSE")) and not dry_run:
            return {"ok": False, "error": "trial_claim_disabled"}
        if not dry_run and hasattr(self, "check_admission_budget"):
            adm = self.check_admission_budget(extra_min=2.0, settings=settings)
            if not adm["ok"]:
                return adm
        if run and not dry_run:
            bad = self.runner_wake_check() if hasattr(self, "runner_wake_check") else self.fire_check()
            if bad:
                return {"ok": False, "stage": "fire", "fire": bad}
        plan = self.plan_trials(prepare_inboxes=not dry_run, only_id=only_id)
        if dry_run:
            return {"ok": True, "dry_run": True, "rows": len(plan["rows"]), "marks": plan["marks"]}
        if not plan["rows"]:
            for mk in plan["marks"]:
                self.s.update_row("trials", mk["id"], {"status": mk["status"], "note": mk["note"]})
            return {"ok": False, "error": "nothing_to_queue", "marks": plan["marks"]}
        local = self.local_now(settings)
        batch = local.strftime("%Y-%m-%d") + "-trials-" + local.strftime("%H%M%S")
        uname = str((actor or {}).get("username") or "")
        res = self.enqueue(batch=batch, rows=plan["rows"], row_label="Trials row", hold_others=hold_others,
                           created_by=uname, trigger_source="trials")
        for mk in plan["marks"]:
            vals = {"status": mk["status"], "note": mk["note"]}
            if mk["status"] == "queued":
                vals["batch"] = batch
            self.s.update_row("trials", mk["id"], vals)
        out = {"ok": True, "result": res, "marks": plan["marks"]}
        if res.get("enqueued"):
            if run:
                out["fire"] = self.wake_runner("trials") if hasattr(self, "wake_runner") else self.fire_routine()
            elif hasattr(self, "runner_mode") and self.runner_mode() == "integrated":
                out["fire"] = self.wake_runner("trials")
        return out

    @staticmethod
    def _normalize_shot_ref(run_id, raw_shot):
        s = str(raw_shot or "").strip().replace("\\", "/")
        if not s:
            return ""
        base = os.path.basename(s)
        if not re.fullmatch(r"[A-Za-z0-9_.\-]+\.(?:png|jpg|jpeg)", base, re.I):
            return ""
        rid = str(run_id or "").strip()
        if not rid and "/shots/" in s:
            parts = s.split("/shots/", 1)[1].split("/")
            if len(parts) >= 2:
                rid = parts[0]
        if rid and re.fullmatch(r"[A-Za-z0-9_.\-]+", rid):
            return f"{rid}/{base}"
        return base

    def _open_human_gate_handoff(self, task_row, body, trial_row=None):
        settings = self.settings_map()
        local = self.local_now(settings)
        msg = D.clip(body.get("message") or "", 400)
        raw_out = body.get("output")
        out_dict = {}
        if isinstance(raw_out, dict):
            out_dict = raw_out
        elif isinstance(raw_out, str) and raw_out.strip().startswith("{"):
            try:
                out_dict = json.loads(raw_out)
            except ValueError:
                out_dict = {}
        task_params = {}
        if task_row and task_row.get("params"):
            try:
                task_params = json.loads(task_row["params"]) if isinstance(task_row["params"], str) else dict(task_row["params"])
            except ValueError:
                task_params = {}
        phone = str((trial_row or {}).get("phone") or (task_row or {}).get("phone") or "").strip()
        device = str(body.get("device") or (task_row or {}).get("device") or "").strip()
        pid = device[6:] if device.startswith("cloud:") else ""
        if not pid and phone:
            ph = self.s.one("SELECT phone_id FROM phones WHERE label=?", (phone,))
            pid = str((ph or {}).get("phone_id") or "").strip()
        run_id = str(body.get("run_id") or "").strip()
        shot_raw = str(out_dict.get("screenshot") or "")
        shot_ref = self._normalize_shot_ref(run_id, shot_raw)
        hold_min = _int_between(settings.get("handoff_hold_minutes"), 5, 1, 30)
        now_dt = self.clock()
        leased_at = iso(now_dt)
        exp_iso = iso(now_dt + timedelta(minutes=hold_min))

        gate_desc = str(out_dict.get("human_gate") or msg or "human check").strip()
        auth_mode = str(out_dict.get("auth_mode") or (trial_row or {}).get("otp_inbox") or task_params.get("otp_inbox") or "").strip().lower()
        is_google_sso = auth_mode in ("google_sso", "google") or bool(task_params.get("google_sso"))
        em = str(out_dict.get("email") or (trial_row or {}).get("account_email") or "").strip()
        pw = str((trial_row or {}).get("password") or "").strip()
        app_name = str((trial_row or {}).get("app") or (task_row or {}).get("task") or "Verification").strip()
        offer_url = str((trial_row or {}).get("offer_url") or (task_row or {}).get("value") or "").strip()
        assignee = str(settings.get("weekly_qa_assignee") or (task_row or {}).get("created_by") or "").strip()
        trial_id = int((trial_row or {}).get("id") or task_params.get("trial_id") or 0)
        param_hid = int(task_params.get("handoff_id") or 0)

        is_otp_gate = "email_otp" in gate_desc.lower() or "otp" in gate_desc.lower()
        is_manual_step = "manual_onboarding_step" in gate_desc.lower()
        if is_otp_gate:
            what = (
                f"[Email OTP Handoff - {app_name}] Automatic Gmail check did not see the code yet ({gate_desc}). "
                f"1) Click \"I'm on it (+5 min)\" to keep {phone or device} open. "
                f"2) Open {phone or device} in GeeLark, check the Gmail app for the verification code, type it into Enter OTP, and tap Verify. "
                f"3) Click \"OTP Entered, Resume Trial\" here so the system confirms the workspace, saves a screenshot, and turns off the phone "
                f"(or click \"Complete & Power Off\" if the welcome screen is already open)."
            )
        elif is_manual_step:
            what = (
                f"[Onboarding Step Handoff - {app_name}] One quick prompt still needs your input on screen ({gate_desc}). "
                f"1) Click \"I'm on it (+5 min)\" to keep {phone or device} open. "
                f"2) Finish the prompt on {phone or device} in GeeLark. "
                f"3) Click \"Step Done, Resume Trial\" (or \"Complete & Power Off\" once the welcome screen loads)."
            )
        elif is_google_sso:
            what = (
                f"[Google Login Handoff - {app_name}] Paused at CAPTCHA or human verification ({gate_desc}). "
                f"1) Click \"I'm on it (+5 min)\" to hold {phone or device} open. "
                f"2) Open {phone or device} in GeeLark and solve only the verification prompt on screen. "
                f"3) Click \"CAPTCHA Solved, Resume Trial\" here so the system finishes Google sign-in, saves proof, and turns off the phone "
                f"(or click \"Complete & Power Off\" if the welcome screen is already open)."
            )
        else:
            what = (
                f"[{'Trial Handoff' if trial_row else 'Human Check'} - {app_name}] Paused at human verification ({gate_desc}). "
                f"1) Open {phone or device} in GeeLark within {hold_min} min (or click \"I'm on it (+5 min)\"), finish the check"
                + (f" and submit signup using {em}." if em else ".")
                + (" 2) Click \"CAPTCHA Solved, Resume Trial\" (or Fetch OTP) here to finish verification." if (trial_row or em) else "")
                + " 3) Click Complete & Power Off when done."
            )

        existing_h = None
        if param_hid > 0:
            existing_h = self.s.one("SELECT * FROM handoff WHERE id=? AND done=0", (param_hid,))
        if not existing_h and trial_id > 0:
            existing_h = self.s.one("SELECT * FROM handoff WHERE trial_id=? AND done=0 ORDER BY id DESC LIMIT 1", (trial_id,))

        if is_otp_gate:
            qa_msg = f"Waiting for email OTP on phone ({D.clip(gate_desc, 70)}), {hold_min}m window"
        elif is_manual_step:
            qa_msg = f"Waiting on final onboarding prompt ({hold_min}m window)"
        else:
            qa_msg = (
                f"CAPTCHA still on screen ({D.clip(gate_desc, 70)}), renewed {hold_min}m window"
                if existing_h and out_dict.get("resumed")
                else f"Paused at human check ({D.clip(gate_desc, 80)}), {hold_min}m window"
            )
        if existing_h:
            hid = int(existing_h["id"])
            upd_h = {
                "what_to_do": what,
                "qa_status": qa_msg,
                "trial_id": trial_id or int(existing_h.get("trial_id") or 0),
                "phone_id": pid or str(existing_h.get("phone_id") or ""),
                "lease_state": "handoff_open" if pid else "",
                "hold_expires_at": exp_iso if pid else "",
            }
            if shot_ref:
                upd_h["screenshot"] = shot_ref
            if em and _blank(existing_h.get("temp_email")):
                upd_h["temp_email"] = em
            self.s.update_row("handoff", hid, upd_h)
        else:
            hid = self.s.add_row("handoff", {
                "done": False,
                "phone": phone,
                "channel": self.active_persona_display(phone) if phone else "",
                "video_link": offer_url.split("|", 1)[0].strip(),
                "what_to_do": what,
                "assigned_to": assignee,
                "notes": (f"Auto-escalated from Trials row #{trial_id} " if trial_id else "Auto-escalated ")
                         + ("(Google Sign-In) " if is_google_sso else "")
                         + f"({local.strftime('%Y-%m-%d %H:%M')})",
                "temp_email": em,
                "temp_password": pw,
                "qa_status": qa_msg,
                "trial_id": trial_id,
                "phone_id": pid,
                "lease_state": "handoff_open" if pid else "",
                "hold_expires_at": exp_iso if pid else "",
                "claimed_by": "",
                "screenshot": shot_ref,
            })
        keep_claimer = str((existing_h or {}).get("claimed_by") or "")
        if pid:
            self.s.run(
                "INSERT INTO phone_leases(phone_id,phone_label,handoff_id,trial_id,lease_token,state,leased_at,expires_at,"
                "reserved_min,claimed_by,cost_run_id,stop_attempts,last_error) VALUES(?,?,?,?,?,?,?,?,?,?,?,0,'') "
                "ON CONFLICT(phone_id) DO UPDATE SET phone_label=excluded.phone_label, handoff_id=excluded.handoff_id, "
                "trial_id=excluded.trial_id, lease_token=excluded.lease_token, state='handoff_open', leased_at=excluded.leased_at, "
                "expires_at=excluded.expires_at, reserved_min=excluded.reserved_min, claimed_by=excluded.claimed_by, cost_run_id=excluded.cost_run_id, "
                "stop_attempts=0, last_error=''",
                (pid, phone, hid, trial_id, secrets.token_hex(8), "handoff_open", leased_at, exp_iso, float(hold_min), keep_claimer, run_id),
            )
        if hasattr(self, "send_alert"):
            title = "Trial Signup Paused for Human Verification" if trial_row else "Task Paused for Human Verification"
            self.send_alert(
                title,
                [f"{phone or pid} ({app_name}): {gate_desc}",
                 f"Handoff #{hid} open for {hold_min} min" + (" (Google Sign-In)" if is_google_sso else (f" with inbox {em}" if em else ""))],
                key=f"human_gate_{phone or pid}_{trial_id or hid}",
                cooldown_min=5,
            )
        return {"handoff_hold": bool(pid), "handoff_id": hid, "lease_expires_at": exp_iso if pid else "", "hold_minutes": hold_min}

    def on_trial_report(self, task_row, status, body):
        batch = str(task_row.get("batch") or "")
        phone = str(task_row.get("phone") or "")
        task_params = {}
        if task_row.get("params"):
            try:
                task_params = json.loads(task_row["params"]) if isinstance(task_row["params"], str) else dict(task_row["params"])
            except ValueError:
                task_params = {}
        param_tid = int(task_params.get("trial_id") or 0)
        param_hid = int(task_params.get("handoff_id") or 0)
        tr = self.s.one("SELECT * FROM trials WHERE id=?", (param_tid,)) if param_tid > 0 else None
        if not tr:
            matches = [r for r in self.s.rows("trials") if str(r.get("batch") or "") == batch and str(r.get("phone") or "") == phone]
            if not matches:
                return None
            tr = matches[0]
        settings = self.settings_map()
        default_days = _int_between(settings.get("trial_days_default"), 14, 1, 365)
        days = _int_between(tr.get("expires_in_days"), default_days, 1, 365)
        local = self.local_now(settings)
        msg = D.clip(body.get("message") or "", 400)
        raw_out = body.get("output")
        out_dict = {}
        if isinstance(raw_out, dict):
            out_dict = raw_out
        elif isinstance(raw_out, str) and raw_out.strip().startswith("{"):
            try:
                out_dict = json.loads(raw_out)
            except ValueError:
                out_dict = {}
        run_id = str(body.get("run_id") or "").strip()
        shot_raw = str(out_dict.get("screenshot") or "")
        norm_shot = self._normalize_shot_ref(run_id, shot_raw)
        out_txt = norm_shot or D.clip(str(shot_raw or raw_out or ""), 400)

        if status == "success":
            em = str(out_dict.get("email") or tr.get("account_email") or "").strip()
            upd = {
                "status": "active",
                "claimed_at": local.strftime("%Y-%m-%d"),
                "expires_at": (local + timedelta(days=days)).strftime("%Y-%m-%d"),
                "evidence": out_txt or msg or "screenshot captured",
                "note": msg or "Signup verified",
            }
            if em and _blank(tr.get("account_email")):
                upd["account_email"] = em
            self.s.update_row("trials", tr["id"], upd)
            # Auto-complete any open Handoff row & release any remaining lease for this trial
            open_h = self.s.query(
                "SELECT * FROM handoff WHERE done=0 AND (id=? OR (trial_id>0 AND trial_id=?))",
                (param_hid, int(tr["id"])),
            )
            stamp = local.strftime("%Y-%m-%d %H:%M")
            for hr in open_h:
                h_upd = {
                    "done": True,
                    "done_at": hr.get("done_at") or stamp,
                    "lease_state": "completed",
                    "hold_expires_at": "",
                    "qa_status": "Verified automatically after CAPTCHA & phone powered off",
                }
                if norm_shot:
                    h_upd["screenshot"] = norm_shot
                self.s.update_row("handoff", hr["id"], h_upd)
                self.s.run("DELETE FROM phone_leases WHERE handoff_id=?", (hr["id"],))
            return None

        is_human_gate = (
            "human_verification_gate" in msg.lower()
            or out_dict.get("blocker") == "human_verification_gate"
            or bool(out_dict.get("human_gate"))
        )
        if is_human_gate:
            gate_desc = str(out_dict.get("human_gate") or msg or "human check").strip()
            info = self._open_human_gate_handoff(task_row, body, trial_row=tr)
            self.s.update_row("trials", tr["id"], {
                "status": "handoff_needed",
                "evidence": out_txt,
                "note": f"Paused at human check ({D.clip(gate_desc, 80)}) -> Handoff #{info['handoff_id']}",
            })
            return info

        self.s.update_row("trials", tr["id"], {
            "status": "failed",
            "evidence": out_txt,
            "note": msg or "Task failed",
        })
        if param_hid > 0:
            h_cur = self.s.one("SELECT * FROM handoff WHERE id=? AND done=0", (param_hid,))
            if h_cur:
                h_upd = {
                    "lease_state": "",
                    "hold_expires_at": "",
                    "qa_status": f"Resume failed: {D.clip(msg or 'check Trials', 100)} (phone stopped)",
                }
                if norm_shot:
                    h_upd["screenshot"] = norm_shot
                self.s.update_row("handoff", param_hid, h_upd)
        return None

    # ---------------------------------------------------------------------------------------------------------------
    # Warmup (GeeLark OpenAPI native RPA tasks)
    # ---------------------------------------------------------------------------------------------------------------
    def _geelark_cred(self):
        tok = str(self.env.get("GEELARK_API_TOKEN") or "").strip()
        if tok:
            return tok
        app_id = str(self.env.get("GEELARK_APP_ID") or "").strip()
        api_key = str(self.env.get("GEELARK_API_KEY") or "").strip()
        if app_id and api_key:
            return f"{app_id}:{api_key}"
        return ""

    def _geelark_headers(self, cred):
        trace_id = str(uuid.uuid4()).upper()
        if ":" in cred:
            app_id, api_key = cred.split(":", 1)
            app_id, api_key = app_id.strip(), api_key.strip()
            ts = str(int(self.clock().timestamp() * 1000))
            nonce = trace_id[:6]
            sign = hashlib.sha256((app_id + trace_id + ts + nonce + api_key).encode("utf-8")).hexdigest().upper()
            return {"Content-Type": "application/json", "appId": app_id, "traceId": trace_id, "ts": ts, "nonce": nonce, "sign": sign}
        return {"Content-Type": "application/json", "Authorization": "Bearer " + cred, "traceId": trace_id}

    def _geelark_throttle(self, path, priority=False):
        lock = getattr(self, "_gl_rate_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._gl_rate_lock = lock
            self._gl_rate_ts = []
        is_prio = priority or path in ("/open/v1/phone/stop", "/open/v1/task/cancel")
        cap = 190 if is_prio else 150
        wait_s = 0.0
        with lock:
            now_m = time.monotonic()
            self._gl_rate_ts = [t for t in self._gl_rate_ts if now_m - t < 60.0]
            if len(self._gl_rate_ts) >= cap:
                wait_s = max(0.05, 60.0 - (now_m - self._gl_rate_ts[0]))
            self._gl_rate_ts.append(now_m + wait_s)
        if wait_s > 0:
            self.sleep(min(wait_s, 5.0))

    def _geelark_call(self, path, payload, priority=False):
        cred = self._geelark_cred()
        if not cred:
            return {"code": -1, "msg": "GEELARK_API_TOKEN is not set on the server"}
        self._geelark_throttle(path, priority=priority)
        secret_part = cred.split(":", 1)[1] if ":" in cred else cred
        try:
            code, text = self.http("POST", GEELARK_OPENAPI_BASE + path, self._geelark_headers(cred), json.dumps(payload), 30)
            body = json.loads(text or "{}")
            if isinstance(body, dict) and "code" in body:
                if "msg" in body:
                    body["msg"] = D.scrub(body["msg"], secret_part)
                return body
            return {"code": -1, "msg": f"HTTP {code}: {D.clip(D.scrub(text, secret_part), 200)}"}
        except Exception as e:                                    # noqa: BLE001
            return {"code": -1, "msg": D.clip(D.scrub(e, secret_part), 200)}

    def _pick_warmup_persona(self, phone_name, mode):
        created = self.personas_for_phone(phone_name, created_only=True)
        if not created:
            return None
        m = str(mode or "Active on Phone").strip().lower()
        if m.startswith("slot "):
            prefix = m.split("-")[0].strip()
            hit = next((p for p in created if str(p.get("slot") or "").strip().lower().startswith(prefix)), None)
            if hit:
                return hit
        if "rotate" in m:
            active_idx = next((i for i, p in enumerate(created) if p.get("active_on_phone")), -1)
            return created[(active_idx + 1) % len(created)]
        return next((p for p in created if p.get("active_on_phone")), created[0])

    def warmup_sync_phones(self, mode=None):
        settings = self.settings_map()
        persona_mode = mode or settings.get("warmup_persona_mode") or "Active on Phone"
        existing = {str(r.get("phone") or "").strip(): r for r in self.s.rows("warmup") if str(r.get("phone") or "").strip()}
        added, updated = 0, 0
        for ph in self.s.rows("phones"):
            label = str(ph.get("label") or "").strip()
            if not label:
                continue
            in_hold = str(ph.get("group") or "").strip().lower() == "hold"
            en = bool(ph.get("enabled")) and not in_hold
            p = self._pick_warmup_persona(label, persona_mode)
            p_disp = f"{p['channel_name']} ({p['slot']})" if p and p.get("channel_name") and p.get("slot") else (_persona_display(p) if p else "")
            kws = str((p or {}).get("warmup_keywords") or "").strip()
            cur = existing.get(label)
            if cur:
                vals = {"phone_id": ph.get("phone_id") or "", "enabled": en}
                if kws and _blank(cur.get("keywords")):
                    vals["keywords"] = kws
                elif kws and mode:
                    vals["keywords"] = kws
                if p_disp:
                    vals["persona_channel"] = p_disp
                if not cur.get("videos_or_min"):
                    vals["videos_or_min"] = "5"
                self.s.update_row("warmup", cur["id"], vals)
                updated += 1
            else:
                self.s.add_row("warmup", {
                    "enabled": en,
                    "phone": label,
                    "phone_id": ph.get("phone_id") or "",
                    "videos_or_min": "5",
                    "keywords": kws or "daily vlog, tech review",
                    "status": "Skipped: Hold group" if in_hold else "",
                    "persona_channel": p_disp,
                })
                added += 1
        return {"ok": True, "added": added, "updated": updated}

    def warmup_start(self, opts=None):
        opts = opts or {}
        settings = self.settings_map()
        if _truthy(settings.get("paused")):
            return {"ok": False, "error": "paused"}
        if not self._geelark_cred():
            return {"ok": False, "error": "geelark_token_not_set", "detail": "Set GEELARK_API_TOKEN on the server to launch GeeLark RPA warmups."}

        platform = str(opts.get("platform") or settings.get("warmup_platform") or "YouTube").strip()
        stag_min = _int_between(opts.get("stagger_min_s") or settings.get("warmup_stagger_min_s"), 130, 0, 3600)
        stag_max = _int_between(opts.get("stagger_max_s") or settings.get("warmup_stagger_max_s"), 170, stag_min, 3600)
        first_delay = _int_between(opts.get("first_delay_s") or settings.get("warmup_first_delay_s"), 60, 5, 3600)
        persona_mode = str(opts.get("persona_mode") or settings.get("warmup_persona_mode") or "Active on Phone").strip()
        only_phones = opts.get("phones")
        wanted_phones = None
        if isinstance(only_phones, list) and only_phones:
            wanted_phones = {str(p).strip().lower() for p in only_phones if str(p).strip()}
        elif isinstance(only_phones, str) and only_phones.strip():
            wanted_phones = {p.strip().lower() for p in only_phones.split(",") if p.strip()}

        if wanted_phones and not self.s.rows("warmup"):
            self.warmup_sync_phones(mode=persona_mode)

        all_warmup = self.s.rows("warmup")
        if wanted_phones:
            rows = [r for r in all_warmup if str(r.get("phone") or "").strip().lower() in wanted_phones and not _blank(r.get("phone_id"))]
            if not rows:
                return {"ok": False, "error": "no_matching_phones",
                        "detail": "None of the requested phones have a configured GeeLark phone_id in Warmup (run Sync Phones first)."}
        else:
            rows = [r for r in all_warmup if r.get("enabled") and not _blank(r.get("phone_id"))]
        if not rows:
            return {"ok": False, "error": "no_enabled_rows", "detail": "No enabled Warmup rows have a phone_id (click Sync from Phones first)."}

        # Proxy pre-check: GeeLark refuses to start a phone whose proxy is down ("Proxy check failed"), after the
        # phone is already booked. Test every proxy first (free) and skip the dead ones with the reason.
        skipped = []
        precheck = {"checked": False, "detail": "turned off (warmup_proxy_precheck)"}
        if _truthy(settings.get("warmup_proxy_precheck", "TRUE")) and not _truthy(opts.get("skip_proxy_check")) \
                and hasattr(self, "precheck_phone_proxies"):
            precheck = self.precheck_phone_proxies([r.get("phone") for r in rows])
            keep = []
            for r in rows:
                lab = str(r.get("phone") or "").strip()
                chk = (precheck.get("results") or {}).get(lab)
                if chk and not chk.get("ok") and not chk.get("error"):
                    reason = "proxy dead: " + D.clip(str(chk.get("message") or "connection failed"), 120)
                    skipped.append({"phone": lab, "reason": reason})
                    self.s.update_row("warmup", r["id"], {"status": "Skipped: " + reason, "task_id": "", "scheduled_time": ""})
                    self._auto_unready(lab, "Proxy failed its check before warmup (" + D.clip(str(chk.get("message") or ""), 80) + ")")
                else:
                    keep.append(r)
            if skipped:
                self._event("warning", "Warmup skipped " + ", ".join(x["phone"] for x in skipped) + ": proxy failed its check.", "warmup")
            rows = keep
            if not rows:
                return {"ok": False, "error": "all_proxies_dead", "skipped": skipped,
                        "detail": "Every selected phone failed its proxy check, so nothing was scheduled: "
                                  + ", ".join(x["phone"] for x in skipped) + ". Fix the proxies (Health & Proxies), then try again."}
        if hasattr(self, "check_admission_budget"):
            adm = self.check_admission_budget(extra_min=max(1.0, len(rows) * 1.5), settings=settings)
            if not adm["ok"]:
                return adm

        now_sec = int(self.clock().timestamp())
        tz = self.tz(settings)
        offset = first_delay
        scheduled, failed = 0, 0
        local = self.local_now(settings)
        batch = local.strftime("%Y-%m-%d") + "-warmup-" + local.strftime("%H%M%S")

        for idx, r in enumerate(rows):
            if idx > 0:
                offset += random.randint(stag_min, stag_max) if stag_max > stag_min else stag_min
            sched_ts = now_sec + offset
            sched_disp = datetime.fromtimestamp(sched_ts, tz=tz).strftime("%H:%M:%S")
            phone_label = str(r.get("phone") or "").strip()
            phone_id = str(r.get("phone_id") or "").strip()
            count_or_min = _int_between(r.get("videos_or_min"), 5, 1, 100)
            kws = [k.strip() for k in str(r.get("keywords") or "").split(",") if k.strip()][:10] or ["daily vlog", "tech review"]
            p = self._pick_warmup_persona(phone_label, persona_mode)
            p_name = str((p or {}).get("channel_name") or "").strip()
            p_disp = f"{p_name} ({p['slot']})" if p and p_name and p.get("slot") else (str(r.get("persona_channel") or "").strip())

            if platform.lower() == "tiktok":
                res = self._geelark_call("/open/v1/task/add", {
                    "planName": f"TT Warmup {phone_label}",
                    "taskType": 2,
                    "list": [{"scheduleAt": sched_ts, "envId": phone_id, "action": "search video", "keywords": kws, "duration": count_or_min}],
                })
                tids = ((res.get("data") or {}).get("taskIds") or []) if res.get("code") == 0 else []
                task_id = str(tids[0]) if tids else ""
            else:
                res = self._geelark_call("/open/v1/rpa/task/youTubeActiveAccount", {
                    "name": f"YT Warmup {phone_label}" + (f" ({p_name})" if p_name else ""),
                    "remark": f"Dashboard YouTube warmup ({count_or_min} videos)",
                    "scheduleAt": sched_ts,
                    "id": phone_id,
                    "browseVideoNum": count_or_min,
                    "keyword": kws,
                })
                task_id = str((res.get("data") or {}).get("taskId") or "") if res.get("code") == 0 else ""

            if task_id:
                scheduled += 1
                self.s.update_row("warmup", r["id"], {
                    "scheduled_time": sched_disp,
                    "task_id": task_id,
                    "status": "Waiting",
                    "duration_s": "",
                    "phone_state": "",
                    "youtube_shot": "",
                    "links": "",
                    "persona_channel": p_disp,
                })
                self.s.run(
                    "INSERT OR IGNORE INTO tasks(task_id,device,action,params,status,attempts,worker,result,batch,phone,task,value,account,created_at) "
                    "VALUES(?,?,?,?,?,0,?,?,?,?,?,?,?,?)",
                    (task_id, f"cloud:{phone_id}", "warmup",
                     json.dumps({"platform": platform, "videos_or_min": count_or_min, "keywords": kws, "mode": persona_mode}),
                     "pending", "geelark-rpa", f"Scheduled at {sched_disp}", batch, phone_label,
                     ("TT Warmup" if platform.lower() == "tiktok" else "YT Warmup") + (f" · {p_name}" if p_name else ""),
                     ", ".join(kws), p_disp, self.now_iso()),
                )
            else:
                failed += 1
                err_code = int(res.get("code") if res.get("code") is not None else -1)
                err_msg = f"{res.get('msg') or 'API error'} ({err_code})"
                self.s.update_row("warmup", r["id"], {"scheduled_time": sched_disp, "task_id": "", "status": "Error: " + D.clip(err_msg, 200)})
                if err_code in AUTH_ERR_CODES:
                    return {"ok": False, "error": f"api_{err_code}", "detail": err_msg}

        if scheduled:
            self.s.kv_set("LAST_BATCH", batch)
            self.s.kv_set("LAST_BATCH_AT", self.now_iso())
            self._event("info" if not failed else "warning", f"Scheduled {scheduled} {platform} warmup task(s) ({batch}).", "warmup")
        return {"ok": True, "scheduled": scheduled, "failed": failed, "batch": batch if scheduled else "",
                "skipped": skipped, "proxy_precheck": precheck.get("detail", "")}

    def _auto_unready(self, label, reason):
        """Untick a phone's ready flag because a check or a task showed it cannot work, and say why on the Phones tab."""
        lab = str(label or "").strip()
        if not lab:
            return
        note = D.clip(f"{reason} - set automatically {self.local_now().strftime('%Y-%m-%d %H:%M')}; fix it, then run Check Phones Ready", 300)
        self.s.run("UPDATE phones SET engage_ready=0, engage_note=? WHERE label=?", (note, lab))

    @staticmethod
    def _unready_reason(fail_desc):
        """The readiness problem a GeeLark failure message points to, or '' when it says nothing about the phone."""
        low = str(fail_desc or "").lower()
        if "not logged in" in low or "not signed in" in low or "login required" in low or "sign in required" in low:
            return "YouTube/Google is signed out on the phone (GeeLark: " + D.clip(str(fail_desc), 80) + ")"
        if "proxy" in low:
            return "Proxy failed during a task (GeeLark: " + D.clip(str(fail_desc), 80) + ")"
        return ""

    def warmup_refresh(self):
        if not self._geelark_cred():
            return {"ok": False, "error": "geelark_token_not_set", "detail": "Set GEELARK_API_TOKEN on the server to query GeeLark task status."}
        rows = [r for r in self.s.rows("warmup") if not _blank(r.get("task_id"))]
        if not rows:
            return {"ok": True, "updated": 0, "done": 0, "running": 0, "failed": 0}
        task_ids = [str(r["task_id"]).strip() for r in rows]
        phone_ids = list({str(r["phone_id"]).strip() for r in rows if not _blank(r.get("phone_id"))})

        t_resp = self._geelark_call("/open/v1/task/query", {"ids": task_ids})
        p_resp = self._geelark_call("/open/v1/phone/status", {"ids": phone_ids}) if phone_ids else {}
        task_map = {str(it.get("id")): it for it in ((t_resp.get("data") or {}).get("items") or [])}
        phone_map = {str(it.get("id")): WARMUP_PHONE_STATUS.get(it.get("status"), str(it.get("status")))
                     for it in ((p_resp.get("data") or {}).get("successDetails") or [])}

        done_c, run_c, fail_c = 0, 0, 0
        for r in rows:
            tid = str(r["task_id"]).strip()
            pid = str(r.get("phone_id") or "").strip()
            t = task_map.get(tid) or {}
            st_code = int(t.get("status") or 0) if str(t.get("status") or "").isdigit() else 0
            st_label = WARMUP_TASK_STATUS.get(st_code, str(t.get("status") or r.get("status") or "Unknown"))
            if st_code == 4 and t.get("failDesc"):
                st_label = f"Failed: {t['failDesc']}"
            if st_code == 3:
                done_c += 1
            elif st_code in (1, 2):
                run_c += 1
            elif st_code == 4:
                fail_c += 1
            cost_sec = str(t["cost"]) if t.get("cost") is not None else str(r.get("duration_s") or "")
            shot = str(r.get("youtube_shot") or "")
            links = str(r.get("links") or "")
            if st_code in (3, 4) and not shot:
                det = self._geelark_call("/open/v1/task/detail", {"id": tid})
                imgs = ((det.get("data") or {}).get("resultImages") or []) if det.get("code") == 0 else []
                if imgs:
                    shot = str(imgs[1] if len(imgs) > 1 else imgs[0])
                    links = shot
            self.s.update_row("warmup", r["id"], {
                "status": D.clip(st_label, 200),
                "duration_s": cost_sec,
                "phone_state": phone_map.get(pid, r.get("phone_state") or ""),
                "youtube_shot": shot,
                "links": links,
            })
            if st_code == 2:
                self.s.run("UPDATE tasks SET status='running', claimed_at=COALESCE(NULLIF(claimed_at,''),?) WHERE task_id=? AND status IN ('pending','')",
                           (self.now_iso(), tid))
            elif st_code in (3, 4, 7):
                t_row = self.s.one("SELECT * FROM tasks WHERE task_id=?", (tid,))
                was_done = bool(t_row and str(t_row.get("finished_at") or "").strip())
                q_status = "success" if st_code == 3 else ("expired" if st_code == 7 else "failed")
                now_ts = self.now_iso()
                self.s.run("UPDATE tasks SET status=?, finished_at=COALESCE(NULLIF(finished_at,''),?), result=? WHERE task_id=?",
                           (q_status, now_ts, D.clip(st_label, 400), tid))
                if not was_done and st_code == 4:
                    why = self._unready_reason(t.get("failDesc"))
                    if why:
                        self._auto_unready(str(r.get("phone") or (t_row or {}).get("phone") or ""), why)
                if not was_done and st_code in (3, 4):
                    dur_val = float(cost_sec) if str(cost_sec).replace(".", "", 1).isdigit() else 0.0
                    phone_label = str(r.get("phone") or (t_row or {}).get("phone") or "").strip()
                    task_label = str((t_row or {}).get("task") or "YT Warmup").strip()
                    batch_id = str((t_row or {}).get("batch") or ("warmup-" + self.today())).strip()
                    self.s.run(
                        "INSERT INTO reports(timestamp,run_id,task_id,device,action,status,attempts,duration_s,message,output,phone,task) "
                        "VALUES(?,?,?,?,?,?,1,?,?,?,?,?)",
                        (now_ts, batch_id, tid, f"cloud:{pid}", "warmup", "success" if st_code == 3 else "failed",
                         dur_val, D.clip(st_label, 400), shot, phone_label, task_label),
                    )
                    if dur_val > 0 and pid:
                        settings = self.settings_map()
                        mins = round(dur_val / 60.0, 2)
                        rate_raw = str(settings.get("cost_per_phone_minute") or "").strip()
                        try:
                            cost_val = round(mins * float(rate_raw), 4) if rate_raw else None
                        except ValueError:
                            cost_val = None
                        self.s.run(
                            "INSERT INTO costs(date,timestamp,run_id,device,phone_id,minutes,cost,currency,started,ended,status,note) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                            (self.today(settings), now_ts, batch_id, f"cloud:{pid}", pid, mins, cost_val,
                             str(settings.get("currency") or "USD"), (t_row or {}).get("created_at") or now_ts, now_ts,
                             "closed", f"{task_label} ({tid})"),
                        )
                    # Record a Runs summary row once every task in this warmup batch has finished
                    b_rows = self.s.query("SELECT * FROM tasks WHERE batch=?", (batch_id,))
                    if b_rows and all(x["status"] in ("success", "failed", "skipped", "expired", "error") for x in b_rows):
                        if not self.s.one("SELECT 1 AS x FROM runs WHERE run_id=?", (batch_id,)):
                            ok_n = sum(1 for x in b_rows if x["status"] == "success")
                            bad_n = sum(1 for x in b_rows if x["status"] in ("failed", "error"))
                            tot_m = (self.s.one("SELECT COALESCE(SUM(minutes),0) AS m FROM costs WHERE run_id=?", (batch_id,)) or {"m": 0})["m"]
                            started_ts = min((str(x.get("created_at") or now_ts) for x in b_rows), default=now_ts)
                            self.s.run(
                                "INSERT INTO runs(run_id,started,finished,workers,total,success,failed,other,notes) VALUES(?,?,?,?,?,?,?,?,?)",
                                (batch_id, started_ts, now_ts, f"{len(b_rows)} phones (GeeLark RPA)", len(b_rows),
                                 ok_n, bad_n, len(b_rows) - ok_n - bad_n, f"Warmup completed ({round(tot_m, 1)} phone-min)"),
                            )
        return {"ok": True, "updated": len(rows), "done": done_c, "running": run_c, "failed": fail_c}

    def warmup_cancel(self):
        if not self._geelark_cred():
            return {"ok": False, "error": "geelark_token_not_set"}
        rows = self.s.rows("warmup")
        active = [r for r in rows if not _blank(r.get("task_id")) and str(r.get("status") or "") in ("Waiting", "In progress", "")]
        active_ids = [str(r["task_id"]).strip() for r in active]
        phone_ids = list({str(r["phone_id"]).strip() for r in rows if not _blank(r.get("phone_id"))})
        if active_ids:
            self._geelark_call("/open/v1/task/cancel", {"ids": active_ids})
        if phone_ids:
            self._geelark_call("/open/v1/phone/stop", {"ids": phone_ids})
        for r in active:
            self.s.update_row("warmup", r["id"], {"status": "Cancelled", "phone_state": "Shut down"})
            self.s.run("UPDATE tasks SET status='expired', result='Cancelled from Warmup tab' WHERE task_id=?", (str(r["task_id"]).strip(),))
        return {"ok": True, "cancelled": len(active_ids)}

    # ---------------------------------------------------------------------------------------------------------------
    # Handoff & Weekly QA Targets (human-in-the-loop QA checklist + mail.tm OTP; stops strictly before human gate)
    # ---------------------------------------------------------------------------------------------------------------
    def update_handoff(self, row_id, values):
        cur = self.s.one("SELECT * FROM handoff WHERE id=?", (row_id,))
        if not cur:
            return
        vals = dict(values)
        if "done" in vals:
            now_done = _truthy(vals["done"])
            was_done = bool(cur.get("done"))
            if now_done and not was_done and _blank(vals.get("done_at")) and _blank(cur.get("done_at")):
                vals["done_at"] = self.local_now().strftime("%Y-%m-%d %H:%M")
                if _blank(vals.get("qa_status")) or "Idle" in str(cur.get("qa_status") or ""):
                    vals["qa_status"] = "Completed"
            elif not now_done and was_done and "done_at" not in vals:
                vals["done_at"] = ""
        self.s.update_row("handoff", row_id, vals)

    def queue_weekly_qa(self, count=None):
        settings = self.settings_map()
        n = _int_between(count if count is not None else settings.get("weekly_qa_count"), 1, 1, 10)
        assignee = str(settings.get("weekly_qa_assignee") or "").strip()
        today = self.today(settings)

        targets = [r for r in self.s.rows("qa_targets") if r.get("enabled") and not _blank(r.get("video_link"))]
        if not targets:
            return {"ok": False, "error": "no_qa_targets"}
        targets.sort(key=lambda r: (
            str(r.get("last_queued_at") or ""),
            _int_between(r.get("times_tested"), 0, 0, 999999),
            r.get("position") or 0,
        ))
        ready_phones = [r for r in self.s.rows("phones")
                        if r.get("enabled") and r.get("label") and r.get("engage_ready") and str(r.get("group") or "").strip().lower() != "hold"]
        if not ready_phones:
            ready_phones = [r for r in self.s.rows("phones")
                            if r.get("enabled") and r.get("label") and str(r.get("group") or "").strip().lower() != "hold"]
        if not ready_phones:
            return {"ok": False, "error": "no_ready_phones"}

        used_phones = set()
        queued = []
        for tgt in targets[:n]:
            last_ph = str(tgt.get("last_phone") or "").strip()
            pref_slot = str(tgt.get("preferred_slot") or "Slot 2 - Business").strip()
            chosen_phone, chosen_disp = "", ""
            for ph in ready_phones:
                lab = str(ph["label"]).strip()
                if lab in used_phones and len(used_phones) < len(ready_phones):
                    continue
                if lab == last_ph and len(ready_phones) > 1:
                    continue
                p = self._pick_warmup_persona(lab, pref_slot)
                chosen_phone = lab
                chosen_disp = _persona_display(p) if p else ""
                break
            if not chosen_phone:
                chosen_phone = str(ready_phones[0]["label"]).strip()
                p = self._pick_warmup_persona(chosen_phone, pref_slot)
                chosen_disp = _persona_display(p) if p else ""
            used_phones.add(chosen_phone)

            service = str(tgt.get("service") or "Affiliate QA").strip()
            link_num = str(tgt.get("link_num") or "#1").strip()
            aff_url = str(tgt.get("affiliate_url") or "").strip()
            what = (
                f"[Weekly QA - {service}] 1) Click Prep phone -> creates disposable temp_email, queues {chosen_phone} "
                f"on {chosen_disp or 'active channel'} to open the video on YouTube. "
                f"2) In GeeLark UI, open description & tap link {link_num} ({aff_url}), complete human check & sign up with temp_email. "
                f"3) Click Fetch OTP to read the verification code/link, browse 30-60s, clear Chrome site cookies & click Complete & stop."
            )
            hid = self.s.add_row("handoff", {
                "done": False,
                "phone": chosen_phone,
                "channel": chosen_disp,
                "video_link": tgt["video_link"],
                "what_to_do": what,
                "assigned_to": assignee,
                "notes": f"Queued {today} (7-day QA rotation)",
                "qa_status": "Idle. Click Prep Phone when ready",
            })
            tested = _int_between(tgt.get("times_tested"), 0, 0, 999999) + 1
            self.s.update_row("qa_targets", tgt["id"], {
                "last_queued_at": today,
                "last_phone": chosen_phone,
                "times_tested": str(tested),
            })
            queued.append({"handoff_id": hid, "phone": chosen_phone, "service": service, "video_link": tgt["video_link"]})

        self.s.kv_set("LAST_WEEKLY_QA_DATE", today)
        self._event("info", f"Queued {len(queued)} weekly QA check(s) into Handoff.", "weekly-qa")
        return {"ok": True, "queued": len(queued), "items": queued}

    def maybe_rotate_weekly_qa(self, settings=None):
        settings = settings if settings is not None else self.settings_map()
        if not _truthy(settings.get("weekly_qa_handoff", "TRUE")):
            return None
        if not any(r.get("enabled") and r.get("engage_ready") for r in self.s.rows("phones")):
            return None
        today = self.today(settings)
        last = str(self.s.kv_get("LAST_WEEKLY_QA_DATE") or "").strip()
        if last:
            try:
                days = (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(last[:10], "%Y-%m-%d")).days
                if days < 7:
                    return None
            except ValueError:
                pass
        elif any(not r.get("done") and not _blank(r.get("video_link")) for r in self.s.rows("handoff")):
            self.s.kv_set("LAST_WEEKLY_QA_DATE", today)
            return None
        return self.queue_weekly_qa()

    def _mailtm_request(self, method, path, payload=None, bearer=""):
        headers = {"Accept": "application/json"}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload)
        try:
            code, text = self.http(method, MAILTM_API_BASE + path, headers, body, 20)
            parsed = json.loads(text or "{}")
            return code, parsed
        except Exception as e:                                    # noqa: BLE001
            return 0, {"error": str(e)}

    def _ensure_mailtm_account(self, existing_email, existing_pw):
        em, pw = str(existing_email or "").strip(), str(existing_pw or "").strip()
        if em and pw:
            code, body = self._mailtm_request("POST", "/token", {"address": em, "password": pw})
            if code == 200 and isinstance(body, dict) and body.get("token"):
                return {"ok": True, "email": em, "password": pw, "reused": True}
        code, dom_body = self._mailtm_request("GET", "/domains")
        if not (200 <= code < 300):
            return {"ok": False, "error": f"mail.tm /domains HTTP {code}"}
        members = dom_body if isinstance(dom_body, list) else (dom_body.get("hydra:member") or []) if isinstance(dom_body, dict) else []
        active = [d for d in members if isinstance(d, dict) and d.get("domain") and d.get("isActive") is not False and not d.get("isPrivate")]
        if not active:
            return {"ok": False, "error": "no active mail.tm domain available"}
        domain = str(active[0]["domain"]).strip()
        email = "qa" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(8)) + "@" + domain
        password = "Qa!" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789") for _ in range(10))
        ac_code, _ = self._mailtm_request("POST", "/accounts", {"address": email, "password": password})
        if ac_code not in (200, 201):
            return {"ok": False, "error": f"mail.tm /accounts HTTP {ac_code}"}
        return {"ok": True, "email": email, "password": password, "reused": False}

    @staticmethod
    def _extract_otp_and_link(subject, text_body):
        combined = f"{subject or ''}\n{text_body or ''}"
        code = ""
        m = re.search(r"(?:code|otp|pin|verification|verify|confirm|passcode|security)[^0-9]{0,40}\b(\d{4,8})\b", combined, re.I)
        if m:
            code = m.group(1)
        else:
            nums = re.findall(r"\b\d{5,8}\b", combined)
            if nums:
                code = nums[0]
        link = ""
        for u in re.findall(r"https?://[^\s\"'<>)\]]+", combined, re.I):
            if re.search(r"(unsubscribe|privacy|terms|logo|avatar|\.png|\.jpg|\.jpeg|\.gif|\.svg|\.css)", u, re.I):
                continue
            if re.search(r"(verify|confirm|activate|accept|token|auth|signup|magic|login|zoho)", u, re.I):
                link = u
                break
        parts = []
        if code:
            parts.append(f"Code: {code}")
        if link:
            parts.append(f"Link: {link}")
        if subject:
            parts.append(("Email: " if not parts else "Subject: ") + str(subject)[:70])
        return " | ".join(parts) or "Message received"

    def handoff_prep(self, row_id):
        row = self.s.one("SELECT * FROM handoff WHERE id=?", (row_id,))
        if not row:
            return {"ok": False, "error": "not_found"}
        phone = str(row.get("phone") or "").strip()
        video = str(row.get("video_link") or "").strip()
        mailbox = self._ensure_mailtm_account(row.get("temp_email"), row.get("temp_password"))
        if not mailbox.get("ok"):
            self.s.update_row("handoff", row_id, {"prep_phone": False, "qa_status": "Mailbox error: " + str(mailbox.get("error"))})
            return mailbox

        # Queue standard YouTube open step (stops on YouTube watch page before any affiliate link or human check)
        queued_tasks = 0
        if phone and video and not _truthy(self.settings_map().get("paused")):
            local = self.local_now()
            batch = local.strftime("%Y-%m-%d") + "-handoff-" + local.strftime("%H%M%S")
            prep_rows = [{"_row": 1, "enabled": True, "phone": phone, "task": "Open link in YouTube", "value": video,
                          "duration_s": "", "account": row.get("channel") or ""}]
            res = self.enqueue(batch=batch, rows=prep_rows, row_label="Handoff prep", hold_others=False)
            queued_tasks = res.get("enqueued", 0)
            if queued_tasks and hasattr(self, "runner_mode") and self.runner_mode() == "integrated":
                self.wake_runner("handoff_prep")

        status_msg = f"Inbox ready ({mailbox['email']})" + (f"; queued YouTube open on {phone}" if queued_tasks else "")
        self.s.update_row("handoff", row_id, {
            "prep_phone": False,
            "temp_email": mailbox["email"],
            "temp_password": mailbox["password"],
            "qa_status": status_msg,
        })
        return {"ok": True, "temp_email": mailbox["email"], "queued": queued_tasks, "qa_status": status_msg}

    def handoff_otp(self, row_id):
        row = self.s.one("SELECT * FROM handoff WHERE id=?", (row_id,))
        if not row:
            return {"ok": False, "error": "not_found"}
        em = str(row.get("temp_email") or "").strip()
        pw = str(row.get("temp_password") or "").strip()
        imap_pw = pw or str(self.env.get("TRIAL_IMAP_PASSWORD") or "").strip()
        dom = em.lower().rpartition("@")[2]
        imap_domains = ("outlook.com", "hotmail.com", "live.com", "msn.com", "gmail.com",
                        "googlemail.com", "fastmail.com", "fastmail.fm", "yahoo.com", "icloud.com")
        use_imap = bool(em and imap_pw and (dom in imap_domains or (not pw and self.env.get("TRIAL_IMAP_PASSWORD"))))
        if use_imap:
            mod_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts", "gl_trial.py"))
            if os.path.isfile(mod_path):
                spec = importlib.util.spec_from_file_location("gl_trial", mod_path)
                gl_trial_mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(gl_trial_mod)
                ver = gl_trial_mod.poll_imap_verification(
                    em, imap_pw,
                    imap_host=str(self.env.get("TRIAL_IMAP_HOST") or ""),
                    imap_user=str(self.env.get("TRIAL_IMAP_USER") or ""),
                    timeout_s=5, poll_interval_s=5,
                )
                if not ver.get("ok"):
                    self.s.update_row("handoff", row_id, {"fetch_otp": False, "qa_status": str(ver.get("error") or "IMAP error")[:120]})
                    return {"ok": False, "error": str(ver.get("error") or "imap_error")}
                if not ver.get("found"):
                    self.s.update_row("handoff", row_id, {"fetch_otp": False, "qa_status": "No verification email in IMAP yet. Try again in 10s"})
                    return {"ok": True, "found": False, "otp_or_link": "", "qa_status": "No verification email yet"}
                parts = []
                if ver.get("code"):
                    parts.append(f"Code: {ver['code']}")
                if ver.get("link"):
                    parts.append(f"Link: {ver['link']}")
                if ver.get("subject"):
                    parts.append(("Email: " if not parts else "Subject: ") + str(ver["subject"])[:70])
                summary = " | ".join(parts) or "Message received"
                self.s.update_row("handoff", row_id, {"fetch_otp": False, "otp_or_link": summary, "qa_status": "OTP fetched (IMAP)"})
                return {"ok": True, "found": True, "otp_or_link": summary}

        if not em or not pw:
            return {"ok": False, "error": "no_mailbox", "detail": "Click Prep phone first to create a disposable temp_email."}
        code, tok_body = self._mailtm_request("POST", "/token", {"address": em, "password": pw})
        token = tok_body.get("token") if code == 200 and isinstance(tok_body, dict) else ""
        if not token:
            self.s.update_row("handoff", row_id, {"fetch_otp": False, "qa_status": f"mail.tm login failed (HTTP {code})"})
            return {"ok": False, "error": f"mailtm_http_{code}"}
        l_code, l_body = self._mailtm_request("GET", "/messages", bearer=token)
        msgs = l_body if isinstance(l_body, list) else (l_body.get("hydra:member") or []) if isinstance(l_body, dict) else []
        if not (200 <= l_code < 300) or not msgs:
            self.s.update_row("handoff", row_id, {"fetch_otp": False, "qa_status": "No verification email yet. Try again in 10s"})
            return {"ok": True, "found": False, "otp_or_link": "", "qa_status": "No verification email yet"}
        latest = msgs[0]
        m_code, m_body = self._mailtm_request("GET", f"/messages/{latest.get('id')}", bearer=token)
        text = ""
        if 200 <= m_code < 300 and isinstance(m_body, dict):
            text = str(m_body.get("text") or "")
            if not text and m_body.get("html"):
                html_raw = " ".join(m_body["html"]) if isinstance(m_body["html"], list) else str(m_body["html"])
                text = re.sub(r"<[^>]+>", " ", html_raw)
        summary = self._extract_otp_and_link(latest.get("subject") or "", text or latest.get("intro") or "")
        self.s.update_row("handoff", row_id, {"fetch_otp": False, "otp_or_link": summary, "qa_status": "OTP fetched"})
        return {"ok": True, "found": True, "otp_or_link": summary}

    def _close_handoff_cost(self, pid, run_id="", note="handoff closed"):
        if not pid:
            return
        row = None
        if run_id:
            row = self.s.one("SELECT * FROM costs WHERE run_id=? AND phone_id=? AND status='open'", (run_id, pid))
        if not row:
            row = self.s.one("SELECT * FROM costs WHERE phone_id=? AND status='open' ORDER BY id DESC LIMIT 1", (pid,))
        if not row:
            return
        started_dt = parse_iso(row.get("started")) or self.clock()
        elapsed_min = max(float(row.get("minutes") or 0.0), round(max(0.0, (self.clock() - started_dt).total_seconds()) / 60.0, 2))
        settings = self.settings_map()
        rate_raw = str(settings.get("cost_per_phone_minute") or "").strip()
        try:
            cost_val = round(elapsed_min * float(rate_raw), 4) if rate_raw else None
        except ValueError:
            cost_val = None
        self.s.run(
            "UPDATE costs SET timestamp=?, minutes=?, cost=?, ended=?, status='closed', note=? WHERE id=?",
            (self.now_iso(), elapsed_min, cost_val, self.now_iso(), D.clip(note, 200), row["id"]),
        )

    def handoff_claim(self, row_id, actor=None):
        row = self.s.one("SELECT * FROM handoff WHERE id=?", (int(row_id),))
        if not row:
            return {"ok": False, "error": "not_found"}
        if row.get("done"):
            return {"ok": False, "error": "already_done", "detail": "This Handoff item is already completed."}
        claimer = str((actor or {}).get("username") or "operator").strip()
        role = str((actor or {}).get("role") or "operator").strip()
        phone = str(row.get("phone") or "").strip()
        pid = str(row.get("phone_id") or "").strip()
        if not pid and phone:
            ph = self.s.one("SELECT phone_id FROM phones WHERE label=?", (phone,))
            pid = str((ph or {}).get("phone_id") or "").strip()
        lease = self.s.one("SELECT * FROM phone_leases WHERE handoff_id=? OR (phone_id!='' AND phone_id=?)", (int(row_id), pid))
        if lease and lease.get("state") in ("handoff_open", "claimed"):
            cur_claimer = str(lease.get("claimed_by") or "").strip()
            if cur_claimer and cur_claimer != claimer and role != "admin":
                return {"ok": False, "error": "already_claimed", "detail": f"Already claimed by {cur_claimer}."}
            cur_exp = parse_iso(lease.get("expires_at")) or self.clock()
            base_dt = cur_exp if cur_exp > self.clock() else self.clock()
            new_exp = iso(base_dt + timedelta(minutes=5))
            new_res = min(20.0, float(lease.get("reserved_min") or 5.0) + 5.0)
            self.s.run(
                "UPDATE phone_leases SET state='claimed', claimed_by=?, expires_at=?, reserved_min=? WHERE phone_id=?",
                (claimer, new_exp, new_res, lease["phone_id"]),
            )
            qa_st = f"Claimed by {claimer} (+5 min window)"
            self.s.update_row("handoff", int(row_id), {
                "lease_state": "claimed",
                "claimed_by": claimer,
                "hold_expires_at": new_exp,
                "assigned_to": row.get("assigned_to") or claimer,
                "qa_status": qa_st,
            })
            return {"ok": True, "claimed_by": claimer, "hold_expires_at": new_exp, "qa_status": qa_st}

        qa_st = f"Claimed by {claimer}"
        self.s.update_row("handoff", int(row_id), {
            "claimed_by": claimer,
            "assigned_to": row.get("assigned_to") or claimer,
            "qa_status": qa_st,
        })
        return {"ok": True, "claimed_by": claimer, "hold_expires_at": str(row.get("hold_expires_at") or ""), "qa_status": qa_st}

    def handoff_complete(self, row_id, actor=None):
        row = self.s.one("SELECT * FROM handoff WHERE id=?", (int(row_id),))
        if not row:
            return {"ok": False, "error": "not_found"}
        phone = str(row.get("phone") or "").strip()
        pid = str(row.get("phone_id") or "").strip()
        if not pid and phone:
            ph = self.s.one("SELECT phone_id FROM phones WHERE label=?", (phone,))
            pid = str((ph or {}).get("phone_id") or "").strip()
        lease = self.s.one("SELECT * FROM phone_leases WHERE handoff_id=? OR (phone_id!='' AND phone_id=?)", (int(row_id), pid))
        stopped = False
        if pid and self._geelark_cred():
            res = self._geelark_call("/open/v1/phone/stop", {"ids": [pid]}, priority=True)
            stopped = res.get("code") == 0
        if pid:
            self._close_handoff_cost(pid, (lease or {}).get("cost_run_id") or "", note=f"handoff #{row_id} completed")
            self.s.run("DELETE FROM phone_leases WHERE phone_id=? OR handoff_id=?", (pid, int(row_id)))
        else:
            self.s.run("DELETE FROM phone_leases WHERE handoff_id=?", (int(row_id),))
        stamp = self.local_now().strftime("%Y-%m-%d %H:%M")
        qa_st = "Completed (cloud phone stopped)" if stopped else "Completed"
        self.s.update_row("handoff", int(row_id), {
            "done": True,
            "done_at": row.get("done_at") or stamp,
            "qa_status": qa_st,
            "lease_state": "completed",
            "hold_expires_at": "",
        })
        trial_id = int(row.get("trial_id") or 0)
        if trial_id > 0:
            tr = self.s.one("SELECT * FROM trials WHERE id=?", (trial_id,))
            if tr and str(tr.get("status") or "").strip().lower() == "handoff_needed":
                settings = self.settings_map()
                default_days = _int_between(settings.get("trial_days_default"), 14, 1, 365)
                days = _int_between(tr.get("expires_in_days"), default_days, 1, 365)
                local = self.local_now(settings)
                who = str((actor or {}).get("username") or row.get("claimed_by") or "operator")
                self.s.update_row("trials", trial_id, {
                    "status": "active",
                    "claimed_at": local.strftime("%Y-%m-%d"),
                    "expires_at": (local + timedelta(days=days)).strftime("%Y-%m-%d"),
                    "note": f"Completed via Handoff #{row_id} ({who})",
                })
        return {"ok": True, "stopped": stopped, "done_at": row.get("done_at") or stamp, "qa_status": qa_st}

    def handoff_resume(self, row_id, actor=None):
        """Release the Handoff phone lease and resume `Signup & verify trial` (`resume_session=True`) right where the human solved the CAPTCHA."""
        row = self.s.one("SELECT * FROM handoff WHERE id=?", (int(row_id),))
        if not row:
            return {"ok": False, "error": "not_found"}
        if row.get("done"):
            return {"ok": False, "error": "already_done", "detail": "This Handoff item is already completed."}
        settings = self.settings_map()
        if _truthy(settings.get("paused")):
            return {"ok": False, "error": "paused"}
        if hasattr(self, "check_admission_budget"):
            adm = self.check_admission_budget(extra_min=1.5, settings=settings)
            if not adm["ok"]:
                return adm
        phone = str(row.get("phone") or "").strip()
        phones = self.read_phones()
        if not phone or phone not in phones:
            return {"ok": False, "error": "invalid_phone", "detail": f"Handoff row has no configured phone ({phone!r})."}
        pid = str(row.get("phone_id") or "").strip()
        if not pid:
            ph = self.s.one("SELECT phone_id FROM phones WHERE label=?", (phone,))
            pid = str((ph or {}).get("phone_id") or "").strip()

        trial_id = int(row.get("trial_id") or 0)
        tr = self.s.one("SELECT * FROM trials WHERE id=?", (trial_id,)) if trial_id > 0 else None
        if not tr:
            cands = [r for r in reversed(self.s.rows("trials"))
                     if str(r.get("phone") or "").strip() == phone
                     and str(r.get("status") or "").strip().lower() in ("handoff_needed", "handoff_expired", "failed", "queued")]
            if cands:
                tr = cands[0]
                trial_id = int(tr["id"])

        offer_url = str((tr or {}).get("offer_url") or row.get("video_link") or "https://example.com").strip()
        if not offer_url.startswith(("http://", "https://")):
            offer_url = "https://example.com"
        inbox_raw = str((tr or {}).get("otp_inbox") or "").strip()
        em = str((tr or {}).get("account_email") or row.get("temp_email") or "").strip()
        pw = str((tr or {}).get("password") or row.get("temp_password") or "").strip()
        is_google_sso = (inbox_raw.lower() in ("google_sso", "google")) or (not inbox_raw and not em)
        inbox_mode = "google_sso" if is_google_sso else (inbox_raw or "mail.tm")
        is_imap = inbox_mode.lower() in ("imap", "outlook", "gmail", "fastmail")
        eff_pw = pw or (str(self.env.get("TRIAL_IMAP_PASSWORD") or "").strip() if is_imap else "")

        p_info = self._pick_warmup_persona(phone, "Slot 2 - Business") or self._pick_warmup_persona(phone, "Active on Phone")
        full_name = str((p_info or {}).get("channel_name") or "Alex River").strip()
        ph_row = next((x for x in self.s.rows("phones") if str(x.get("label") or "").strip() == phone), None)
        ph_num = str((ph_row or {}).get("phone_number") or "").strip()
        success_text = str((tr or {}).get("success_text") or "Welcome | Get Started | Dashboard | Home").strip()
        app_name = str((tr or {}).get("app") or "Trial").strip()

        extra = {
            "otp_inbox": inbox_mode,
            "google_sso": bool(is_google_sso),
            "resume_session": True,
            "visual_gate_check": True,
            "handoff_id": int(row_id),
            "trial_id": int(trial_id),
            "full_name": full_name,
            "company": app_name[:40] + " QA",
            "success_text": success_text,
        }
        if ph_num:
            extra["phone_number"] = ph_num
        if em:
            extra["email"] = em
        if eff_pw and not is_google_sso:
            extra["mail_password"] = eff_pw
        if is_imap:
            if self.env.get("TRIAL_IMAP_HOST"):
                extra["imap_host"] = str(self.env["TRIAL_IMAP_HOST"]).strip()
            if self.env.get("TRIAL_IMAP_USER"):
                extra["imap_user"] = str(self.env["TRIAL_IMAP_USER"]).strip()

        # Release claim lock so the background worker can attach immediately to the already-open cloud phone
        if pid:
            self.s.run("DELETE FROM phone_leases WHERE phone_id=? OR handoff_id=?", (pid, int(row_id)))
        else:
            self.s.run("DELETE FROM phone_leases WHERE handoff_id=?", (int(row_id),))

        who = str((actor or {}).get("username") or row.get("claimed_by") or "operator")
        local = self.local_now(settings)
        batch = local.strftime("%Y-%m-%d") + "-resume-" + local.strftime("%H%M%S") + "-" + secrets.token_hex(2)
        res = self.enqueue(
            batch=batch,
            rows=[{
                "_row": 1,
                "_trial_id": int(trial_id),
                "_extra_params": extra,
                "enabled": True,
                "phone": phone,
                "task": "Signup & verify trial",
                "value": offer_url,
                "duration_s": "",
                "account": "",
            }],
            row_label="Handoff resume",
            hold_others=False,
            created_by=who,
            trigger_source="handoff_resume",
        )
        if not res.get("enqueued"):
            return {"ok": False, "error": "validation_failed", "detail": "; ".join(res.get("problems") or ["Could not queue resume task."])}

        qa_st = f"Resumed by {who}: finishing Google sign-in and verifying trial..." if is_google_sso else f"Resumed by {who}: finishing signup and verifying trial..."
        self.s.update_row("handoff", int(row_id), {
            "claimed_by": row.get("claimed_by") or who,
            "lease_state": "resuming",
            "hold_expires_at": "",
            "qa_status": qa_st,
        })
        if tr:
            self.s.update_row("trials", int(tr["id"]), {
                "status": "queued",
                "batch": batch,
                "note": f"Resuming after CAPTCHA solved in Handoff #{row_id} ({who})",
            })
        fire = None
        if hasattr(self, "wake_runner"):
            fire = self.wake_runner("handoff_resume")
        return {"ok": True, "batch": batch, "enqueued": res["enqueued"], "trial_id": trial_id, "qa_status": qa_st, "fire": fire}

    def handoff_screenshot(self, row_id, actor=None):
        """Capture a fresh live screenshot from a held-open cloud phone via GeeLark OpenAPI without needing ADB."""
        import urllib.request as _urlreq
        row = self.s.one("SELECT * FROM handoff WHERE id=?", (int(row_id),))
        if not row:
            return {"ok": False, "error": "not_found"}
        if not self._geelark_cred():
            return {"ok": False, "error": "geelark_token_not_set"}
        phone = str(row.get("phone") or "").strip()
        pid = str(row.get("phone_id") or "").strip()
        if not pid and phone:
            ph = self.s.one("SELECT phone_id FROM phones WHERE label=?", (phone,))
            pid = str((ph or {}).get("phone_id") or "").strip()
        if not pid:
            return {"ok": False, "error": "missing_phone_id", "detail": "Phone has no GeeLark profile ID."}

        req_res = self._geelark_call("/open/v1/phone/screenShot", {"id": pid})
        if req_res.get("code") != 0:
            return {"ok": False, "error": "screenshot_failed", "detail": str(req_res.get("msg") or "Phone may be shut down.")}
        task_id = str((req_res.get("data") or {}).get("taskId") or "")
        if not task_id:
            return {"ok": False, "error": "screenshot_failed", "detail": "No screenshot taskId returned."}

        dl_url = ""
        for _ in range(9):
            self.sleep(1.8)
            polled = self._geelark_call("/open/v1/phone/screenShot/result", {"taskId": task_id})
            pdata = (polled.get("data") or {}) if polled.get("code") == 0 else {}
            if pdata.get("status") == 2 and pdata.get("downloadLink"):
                dl_url = str(pdata["downloadLink"])
                break
            if pdata.get("status") in (0, 3):
                return {"ok": False, "error": "screenshot_failed", "detail": "GeeLark could not capture the screen (phone may be off)."}
        if not dl_url:
            return {"ok": False, "error": "screenshot_timeout", "detail": "Timed out waiting for cloud phone screenshot."}

        try:
            with _urlreq.urlopen(dl_url, timeout=25) as resp:
                img_bytes = resp.read()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "download_failed", "detail": D.clip(str(e), 140)}
        ext = "png" if img_bytes.startswith(b"\x89PNG") else ("jpg" if img_bytes.startswith(b"\xff\xd8\xff") else "")
        if not ext:
            return {"ok": False, "error": "bad_image", "detail": "Downloaded screenshot was not a valid PNG/JPEG."}

        shots_root = os.path.abspath(str(self.env.get("DASHBOARD_SHOTS_DIR") or os.path.join(os.path.dirname(__file__), "..", "logs", "shots")))
        sub_dir = f"handoff_{int(row_id)}"
        os.makedirs(os.path.join(shots_root, sub_dir), exist_ok=True)
        fname = f"live_{int(self.clock().timestamp())}.{ext}"
        with open(os.path.join(shots_root, sub_dir, fname), "wb") as f:
            f.write(img_bytes)
        shot_ref = f"{sub_dir}/{fname}"
        self.s.update_row("handoff", int(row_id), {"screenshot": shot_ref})
        return {"ok": True, "screenshot": shot_ref}

    def reap_phone_leases(self):
        now = self.clock()
        reaped, failed = [], []
        leases = self.s.query("SELECT * FROM phone_leases WHERE state IN ('handoff_open', 'claimed', 'stopping')")
        for ls in leases:
            exp_dt = parse_iso(ls.get("expires_at"))
            if exp_dt and exp_dt > now:
                continue
            pid = str(ls.get("phone_id") or "").strip()
            hid = int(ls.get("handoff_id") or 0)
            tid = int(ls.get("trial_id") or 0)
            self.s.run("UPDATE phone_leases SET state='stopping' WHERE phone_id=?", (pid,))
            stop_ok = True
            err_msg = ""
            if pid and self._geelark_cred():
                res = self._geelark_call("/open/v1/phone/stop", {"ids": [pid]}, priority=True)
                stop_ok = (res.get("code") == 0)
                if not stop_ok:
                    err_msg = str(res.get("msg") or f"code {res.get('code')}")
            if stop_ok:
                if pid:
                    self._close_handoff_cost(pid, ls.get("cost_run_id") or "", note="handoff timeout -> auto-stopped")
                self.s.run("DELETE FROM phone_leases WHERE phone_id=?", (pid,))
                if hid > 0:
                    hrow = self.s.one("SELECT * FROM handoff WHERE id=?", (hid,))
                    if hrow and not hrow.get("done"):
                        self.s.update_row("handoff", hid, {
                            "lease_state": "expired",
                            "hold_expires_at": "",
                            "qa_status": "Timed out (phone powered off automatically)",
                        })
                if tid > 0:
                    tr = self.s.one("SELECT * FROM trials WHERE id=?", (tid,))
                    if tr and str(tr.get("status") or "").strip().lower() == "handoff_needed":
                        self.s.update_row("trials", tid, {
                            "status": "handoff_expired",
                            "note": f"Handoff #{hid} timed out; cloud phone powered off automatically",
                        })
                self._event("info", f"Handoff lease expired on {ls.get('phone_label') or pid}; cloud phone powered off automatically.", "handoff-reaper")
                reaped.append(pid)
            else:
                attempts = int(ls.get("stop_attempts") or 0) + 1
                self.s.run(
                    "UPDATE phone_leases SET state='stopping', stop_attempts=?, last_error=? WHERE phone_id=?",
                    (attempts, D.clip(err_msg, 200), pid),
                )
                failed.append({"phone_id": pid, "attempts": attempts, "error": err_msg})
                if attempts >= 3 and hasattr(self, "send_alert"):
                    self.send_alert(
                        "URGENT: Handoff Cloud Phone Stop Failed",
                        [f"Phone {ls.get('phone_label') or pid} failed /open/v1/phone/stop {attempts} times: {err_msg}"],
                        key=f"handoff_stop_fail_{pid}",
                        cooldown_min=10,
                    )
        return {"ok": True, "reaped": reaped, "failed": failed}
