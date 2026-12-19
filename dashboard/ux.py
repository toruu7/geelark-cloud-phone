"""Backend endpoints for Studio UX upgrades (stdlib only):

1. Live Device Peek (`phone_peek`, `phone_screenshot`, `phone_power_off`)
2. 24-Hour Fleet Schedule & Stagger Timeline (`schedule_timeline`)
3. Pre-Flight Cost & Guardrail Impact Preview (`preflight_impact`)
4. Visual Proof Filmstrip / Client Audit Gallery (`proof_gallery`)
5. Floating Multi-Select Bulk Operations (`bulk_update`)
"""

import json
import os
import re
import urllib.request as _urlreq

from . import auth, drafting as D
from .doctor import PROXY_TYPE_IDS, format_proxy_spec, mask_proxy_display, parse_proxy_spec
from .timeutil import minutes_of, parse_iso

SHOT_REL_RE = re.compile(r"(?:^|[/\\])([A-Za-z0-9_.\-]+)[/\\]([A-Za-z0-9_.\-]+\.(?:png|jpg|jpeg))$", re.I)


def _norm_shot_url(raw):
    """Normalize a local shot reference (`logs/shots/run/file.png` or `run/file.png`) or HTTPS URL to a safe UI URL."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if s.startswith(("https://", "http://")):
        return s
    m = SHOT_REL_RE.search(s)
    if m and ".." not in m.group(1) and ".." not in m.group(2):
        return f"/api/artifacts/shots/{m.group(1)}/{m.group(2)}"
    return ""


class UxMixin:
    # ---------------------------------------------------------------------------------------------------------------
    # 1. Live Device Peek + Live Screenshot + Emergency Power Off
    # ---------------------------------------------------------------------------------------------------------------
    def _latest_phone_shot(self, label):
        lab = str(label or "").strip()
        if not lab:
            return {"url": "", "source": "", "timestamp": ""}

        # 1. Check active/recent Handoff screenshot
        h_row = self.s.one(
            "SELECT id, screenshot, done_at, qa_status FROM handoff WHERE phone=? AND COALESCE(screenshot,'')!='' ORDER BY id DESC LIMIT 1",
            (lab,),
        )
        if h_row:
            u = _norm_shot_url(h_row.get("screenshot"))
            if u:
                return {"url": u, "source": f"Handoff #{h_row['id']}", "timestamp": str(h_row.get("done_at") or "")}

        # 2. Check peek_<slug> live captures on disk
        shots_root = os.path.abspath(str(self.env.get("DASHBOARD_SHOTS_DIR") or os.path.join(os.path.dirname(__file__), "..", "logs", "shots")))
        sub_dir = "peek_" + re.sub(r"[^a-z0-9_\-]+", "_", lab.lower())
        peek_dir = os.path.join(shots_root, sub_dir)
        best_peek = None
        if os.path.isdir(peek_dir):
            try:
                for entry in os.scandir(peek_dir):
                    if entry.is_file() and entry.name.lower().endswith((".png", ".jpg", ".jpeg")):
                        mt = entry.stat().st_mtime
                        if best_peek is None or mt > best_peek[0]:
                            best_peek = (mt, f"/api/artifacts/shots/{sub_dir}/{entry.name}")
            except OSError:
                pass

        # 3. Check latest Reports row with output screenshot
        rep_rows = self.s.query(
            "SELECT timestamp, task, action, output FROM reports WHERE phone=? AND COALESCE(output,'') LIKE '%screenshot%' ORDER BY id DESC LIMIT 8",
            (lab,),
        )
        for rr in rep_rows:
            try:
                obj = json.loads(rr.get("output") or "{}")
            except ValueError:
                obj = {}
            if isinstance(obj, dict) and obj.get("screenshot"):
                u = _norm_shot_url(obj.get("screenshot"))
                if u:
                    rep_dt = parse_iso(rr.get("timestamp"))
                    if best_peek and (not rep_dt or best_peek[0] > rep_dt.timestamp()):
                        return {"url": best_peek[1], "source": "Live screen capture", "timestamp": ""}
                    return {"url": u, "source": str(rr.get("task") or rr.get("action") or "Task proof"), "timestamp": str(rr.get("timestamp") or "")}

        if best_peek:
            return {"url": best_peek[1], "source": "Live screen capture", "timestamp": ""}

        # 4. Check Trials evidence
        tr = self.s.one(
            "SELECT app, evidence, claimed_at FROM trials WHERE phone=? AND COALESCE(evidence,'')!='' ORDER BY id DESC LIMIT 1",
            (lab,),
        )
        if tr:
            u = _norm_shot_url(tr.get("evidence"))
            if u:
                return {"url": u, "source": f"Trial · {tr.get('app') or 'Proof'}", "timestamp": str(tr.get("claimed_at") or "")}

        # 5. Check Warmup screenshot URL
        wr = self.s.one(
            "SELECT youtube_shot, scheduled_time FROM warmup WHERE phone=? AND COALESCE(youtube_shot,'')!='' ORDER BY id DESC LIMIT 1",
            (lab,),
        )
        if wr:
            u = _norm_shot_url(wr.get("youtube_shot"))
            if u:
                return {"url": u, "source": "Warmup RPA capture", "timestamp": str(wr.get("scheduled_time") or "")}

        return {"url": "", "source": "", "timestamp": ""}

    def phone_peek(self, phone_label, actor=None):
        is_admin = str((actor or {}).get("role") or "") == "admin"
        lab = str(phone_label or "").strip()
        if not lab:
            return {"ok": False, "error": "missing_phone"}
        ph = self.s.one("SELECT * FROM phones WHERE LOWER(label)=LOWER(?) LIMIT 1", (lab,))
        if not ph:
            return {"ok": False, "error": "not_found", "detail": f'Phone "{lab}" is not configured in Fleet Phones.'}
        real_lab = str(ph["label"])
        settings = self.settings_map()
        today = self.today(settings)

        # Personas
        personas = []
        active_persona = None
        for p in self.personas_for_phone(real_lab, created_only=False):
            item = {
                "id": int(p["id"]),
                "slot": str(p.get("slot") or ""),
                "channel_name": str(p.get("channel_name") or ""),
                "handle": str(p.get("handle") or ""),
                "created": bool(p.get("created")),
                "active_on_phone": bool(p.get("active_on_phone")),
                "region": str(p.get("region") or ""),
            }
            personas.append(item)
            if item["created"] and item["active_on_phone"]:
                active_persona = item
        if not active_persona:
            active_persona = next((x for x in personas if x["created"]), None)

        # Quotas & runtime today
        max_likes = D.limit_of(settings.get("max_likes_per_day"))
        max_comments = D.limit_of(settings.get("max_comments_per_day"))
        likes_today = 0
        comments_today = 0
        for t in self.s.query(
            "SELECT task, status FROM tasks WHERE phone=? AND substr(COALESCE(batch,''),1,10)=?",
            (real_lab, today),
        ):
            tk = D.task_video_kind(str(t.get("task") or "").strip())
            if not tk or str(t.get("status") or "").lower() not in ("", "pending", "running", "success"):
                continue
            if D.wants_like(tk):
                likes_today += 1
            if D.wants_comment(tk):
                comments_today += 1

        pid = str(ph.get("phone_id") or "").strip()
        dev_key = f"cloud:{pid}" if pid and str(ph.get("type") or "cloud") == "cloud" else pid
        billed_row = self.s.one(
            "SELECT COALESCE(SUM(minutes),0) AS m FROM costs WHERE date=? AND (device=? OR phone_id=?)",
            (today, dev_key, pid or "__none__"),
        ) or {"m": 0.0}
        billed_today = round(float(billed_row["m"] or 0.0), 1)

        # Live queue & Handoff lease state
        q_tasks = self.s.query(
            "SELECT task_id, task, action, status, value, created_at, finished_at, result FROM tasks WHERE phone=? ORDER BY seq DESC LIMIT 8",
            (real_lab,),
        )
        running_task = next((t for t in q_tasks if str(t.get("status") or "").lower() == "running"), None)
        pending_count = sum(1 for t in q_tasks if str(t.get("status") or "").lower() in ("", "pending"))
        lease = self.s.one(
            "SELECT handoff_id, state, expires_at, claimed_by FROM phone_leases WHERE phone_label=? OR (phone_id!='' AND phone_id=?)",
            (real_lab, pid),
        )
        warmup_row = self.s.one("SELECT status, phone_state, scheduled_time, persona_channel FROM warmup WHERE phone=? LIMIT 1", (real_lab,))

        if lease and lease.get("state") in ("handoff_open", "claimed"):
            live_state = "handoff_open"
        elif running_task:
            live_state = "running"
        elif warmup_row and str(warmup_row.get("status") or "").lower() == "in progress":
            live_state = "running"
        elif pending_count > 0:
            live_state = "queued"
        elif not ph.get("enabled"):
            live_state = "disabled"
        elif str(ph.get("group") or "").strip().lower() == "hold":
            live_state = "hold"
        else:
            live_state = "ready" if ph.get("engage_ready") else "needs_check"

        spec = parse_proxy_spec(ph.get("proxy"))
        shot = self._latest_phone_shot(real_lab)

        return {
            "ok": True,
            "phone": {
                "id": int(ph["id"]),
                "label": real_lab,
                "enabled": bool(ph.get("enabled")),
                "type": str(ph.get("type") or "cloud"),
                "group": str(ph.get("group") or ""),
                "engage_ready": bool(ph.get("engage_ready")),
                "engage_note": str(ph.get("engage_note") or ""),
                "youtube_channel": str(ph.get("youtube_channel") or ""),
                "tiktok": str(ph.get("tiktok") or ""),
                "proxy_location": str(ph.get("proxy_location") or ""),
                "proxy_display": mask_proxy_display(spec) if is_admin else ("Configured" if spec else "None"),
                "has_proxy": bool(spec),
                "phone_id": pid if is_admin else "",
                "live_state": live_state,
            },
            "active_persona": active_persona,
            "personas": personas,
            "quotas": {
                "likes_used": likes_today,
                "likes_limit": int(max_likes) if max_likes is not None else None,
                "comments_used": comments_today,
                "comments_limit": int(max_comments) if max_comments is not None else None,
                "billed_min_today": billed_today,
            },
            "lease": dict(lease) if lease else None,
            "running_task": {
                "task": str(running_task.get("task") or running_task.get("action") or ""),
                "value": D.clip(str(running_task.get("value") or ""), 120),
            } if running_task else None,
            "pending_count": pending_count,
            "recent_tasks": [
                {
                    "task_id": str(t.get("task_id") or ""),
                    "task": str(t.get("task") or t.get("action") or ""),
                    "status": str(t.get("status") or "pending"),
                    "result": D.clip(str(t.get("result") or ""), 120),
                    "when": str(t.get("finished_at") or t.get("created_at") or ""),
                }
                for t in q_tasks[:5]
            ],
            "warmup": dict(warmup_row) if warmup_row else None,
            "screenshot": shot,
            "can_power_off": bool(is_admin or (lease and lease.get("state") in ("handoff_open", "claimed"))),
            "can_live_capture": bool(self._geelark_cred() and pid and str(ph.get("type") or "cloud") == "cloud"),
        }

    def phone_screenshot(self, phone_label, actor=None):
        lab = str(phone_label or "").strip()
        ph = self.s.one("SELECT * FROM phones WHERE LOWER(label)=LOWER(?) LIMIT 1", (lab,))
        if not ph:
            return {"ok": False, "error": "not_found", "detail": f'Phone "{lab}" not found.'}
        real_lab = str(ph["label"])
        # If there's an active open Handoff row for this phone, delegate to handoff_screenshot so Handoff stays synced too
        h_open = self.s.one("SELECT id FROM handoff WHERE phone=? AND done=0 ORDER BY id DESC LIMIT 1", (real_lab,))
        if h_open and self.s.one("SELECT 1 FROM phone_leases WHERE handoff_id=?", (int(h_open["id"]),)):
            res = self.handoff_screenshot(int(h_open["id"]), actor=actor)
            if res.get("ok") and res.get("screenshot"):
                res["url"] = _norm_shot_url(res["screenshot"])
            return res

        if not self._geelark_cred():
            return {"ok": False, "error": "geelark_token_not_set", "detail": "GEELARK_API_TOKEN is not configured on this server."}
        pid = str(ph.get("phone_id") or "").strip()
        if not pid:
            return {"ok": False, "error": "missing_phone_id", "detail": f"{real_lab} has no GeeLark profile ID."}

        req_res = self._geelark_call("/open/v1/phone/screenShot", {"id": pid})
        if req_res.get("code") != 0:
            return {"ok": False, "error": "screenshot_failed", "detail": str(req_res.get("msg") or "Cloud phone is currently powered off.")}
        task_id = str((req_res.get("data") or {}).get("taskId") or "")
        if not task_id:
            return {"ok": False, "error": "screenshot_failed", "detail": "Cloud phone did not return a screenshot taskId (it may be powered off)."}

        dl_url = ""
        for _ in range(9):
            self.sleep(1.6)
            polled = self._geelark_call("/open/v1/phone/screenShot/result", {"taskId": task_id})
            pdata = (polled.get("data") or {}) if polled.get("code") == 0 else {}
            if pdata.get("status") == 2 and pdata.get("downloadLink"):
                dl_url = str(pdata["downloadLink"])
                break
            if pdata.get("status") in (0, 3):
                return {"ok": False, "error": "screenshot_failed", "detail": "Cloud phone is powered off. Showing latest saved screenshot instead."}
        if not dl_url:
            return {"ok": False, "error": "screenshot_timeout", "detail": "Timed out waiting for live screenshot from GeeLark."}

        try:
            with _urlreq.urlopen(dl_url, timeout=25) as resp:
                img_bytes = resp.read()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "download_failed", "detail": D.clip(str(e), 140)}
        ext = "png" if img_bytes.startswith(b"\x89PNG") else ("jpg" if img_bytes.startswith(b"\xff\xd8\xff") else "")
        if not ext:
            return {"ok": False, "error": "bad_image", "detail": "Downloaded image was not valid PNG/JPEG."}

        shots_root = os.path.abspath(str(self.env.get("DASHBOARD_SHOTS_DIR") or os.path.join(os.path.dirname(__file__), "..", "logs", "shots")))
        sub_dir = "peek_" + re.sub(r"[^a-z0-9_\-]+", "_", real_lab.lower())
        os.makedirs(os.path.join(shots_root, sub_dir), exist_ok=True)
        fname = f"live_{int(self.clock().timestamp())}.{ext}"
        with open(os.path.join(shots_root, sub_dir, fname), "wb") as f:
            f.write(img_bytes)
        shot_ref = f"{sub_dir}/{fname}"
        return {"ok": True, "screenshot": shot_ref, "url": f"/api/artifacts/shots/{shot_ref}"}

    def phone_power_off(self, phone_label, actor=None):
        is_admin = str((actor or {}).get("role") or "") == "admin"
        lab = str(phone_label or "").strip()
        ph = self.s.one("SELECT * FROM phones WHERE LOWER(label)=LOWER(?) LIMIT 1", (lab,))
        if not ph:
            return {"ok": False, "error": "not_found", "detail": f'Phone "{lab}" not found.'}
        real_lab = str(ph["label"])
        pid = str(ph.get("phone_id") or "").strip()
        lease = self.s.one(
            "SELECT * FROM phone_leases WHERE phone_label=? OR (phone_id!='' AND phone_id=?)",
            (real_lab, pid),
        )
        if not is_admin and not lease:
            return {"ok": False, "error": "forbidden_role", "detail": "Operators can only power off phones currently held open in Handoff."}

        if lease and int(lease.get("handoff_id") or 0) > 0:
            return self.handoff_complete(int(lease["handoff_id"]), actor=actor)

        stopped = False
        msg = "Closed open session."
        if pid and self._geelark_cred():
            res = self._geelark_call("/open/v1/phone/stop", {"ids": [pid]}, priority=True)
            stopped = res.get("code") == 0
            msg = "Cloud phone powered off." if stopped else str(res.get("msg") or "Stop signal sent.")
        if pid:
            self._close_handoff_cost(pid, "", note=f"manual power-off ({(actor or {}).get('username') or 'admin'})")
            self.s.run("DELETE FROM phone_leases WHERE phone_id=? OR phone_label=?", (pid, real_lab))
        self._event("info", f"Emergency power-off requested for {real_lab} by {(actor or {}).get('username') or 'admin'}.", "device-peek")
        return {"ok": True, "stopped": stopped, "detail": msg}

    # ---------------------------------------------------------------------------------------------------------------
    # 2. 24-Hour Fleet Schedule & Stagger Timeline (`routine` & `warmup`)
    # ---------------------------------------------------------------------------------------------------------------
    def schedule_timeline(self, mode="routine", actor=None):
        settings = self.settings_map()
        local_now = self.local_now(settings)
        now_min = local_now.hour * 60 + local_now.minute
        today = self.today(settings)
        tz_name = str(self.tz(settings))
        max_parallel = max(1, int(D.limit_of(settings.get("max_cloud_phones")) or 3))

        if str(mode or "routine").lower() == "warmup":
            first_delay_m = max(0.0, float(D.limit_of(settings.get("warmup_first_delay_s")) or 60.0) / 60.0)
            stag_min_s = float(D.limit_of(settings.get("warmup_stagger_min_s")) or 120.0)
            stag_max_s = max(stag_min_s, float(D.limit_of(settings.get("warmup_stagger_max_s")) or 300.0))
            avg_stag_m = ((stag_min_s + stag_max_s) / 2.0) / 60.0
            platform = str(settings.get("warmup_platform") or "YouTube")

            w_rows = [r for r in self.s.rows("warmup") if r.get("enabled") and r.get("phone")]
            lanes = []
            cursor_m = now_min + first_delay_m
            for idx, r in enumerate(w_rows):
                cnt = max(1, int(D.limit_of(r.get("videos_or_min")) or 5))
                est_dur_m = round(max(2.0, cnt * (1.0 if platform.lower() == "tiktok" else 1.8) + 0.8), 1)
                sched_str = str(r.get("scheduled_time") or "").strip()
                parsed_start = None
                if sched_str:
                    m_hm = re.search(r"(\d{1,2}):(\d{2})", sched_str)
                    if m_hm:
                        parsed_start = int(m_hm.group(1)) * 60 + int(m_hm.group(2))
                if parsed_start is not None:
                    start_m = float(parsed_start)
                else:
                    start_m = cursor_m if idx == 0 else (now_min + first_delay_m + idx * avg_stag_m)
                end_m = min(1440.0, start_m + est_dur_m)
                st_low = str(r.get("status") or "").strip().lower()
                state = "done" if st_low == "completed" else ("running" if st_low in ("in progress", "waiting") else ("bad" if "fail" in st_low else "projected"))
                lanes.append({
                    "phone": str(r["phone"]),
                    "channel": str(r.get("persona_channel") or ""),
                    "start_min": round(start_m, 1),
                    "end_min": round(end_m, 1),
                    "duration_min": est_dur_m,
                    "state": state,
                    "label": f"{cnt} {'min' if platform.lower() == 'tiktok' else 'videos'}",
                })
            win_start = max(0, int(min([ln["start_min"] for ln in lanes]) - 12)) if lanes else max(0, now_min - 30)
            win_end = min(1440, int(max([ln["end_min"] for ln in lanes]) + 18)) if lanes else min(1440, now_min + 90)
            return {
                "ok": True,
                "mode": "warmup",
                "today": today,
                "timezone": tz_name,
                "now_min": now_min,
                "run_time_min": None,
                "max_parallel": max_parallel,
                "stagger_s": round((stag_min_s + stag_max_s) / 2.0),
                "window": [win_start, max(win_start + 45, win_end)],
                "lanes": lanes,
            }

        # Routine mode: expand today's routine dry-run + overlay actual task statuses today
        run_time_str = str(settings.get("run_time") or "10:00").strip()
        rt_m = minutes_of(run_time_str)
        if rt_m is None:
            rt_m = 600
        stagger_s = max(0.0, float(D.limit_of(settings.get("phone_start_stagger_s")) or 0.0))
        stagger_m = stagger_s / 60.0

        dry = self.enqueue(batch=today, dry_run=True)
        plan = dry.get("plan") or []
        by_phone = {}
        phone_order = []
        for item in plan:
            p = str(item.get("phone") or "").strip()
            if not p:
                continue
            if p not in by_phone:
                by_phone[p] = []
                phone_order.append(p)
            by_phone[p].append(item)

        # Today's actual tasks status per phone
        actual_by_phone = {}
        for t in self.s.query("SELECT phone, status FROM tasks WHERE substr(COALESCE(batch,''),1,10)=?", (today,)):
            pl = str(t.get("phone") or "").strip()
            if pl:
                actual_by_phone.setdefault(pl, []).append(str(t.get("status") or "pending").lower())

        # Wave slot simulation respecting max_parallel & phone_start_stagger_s
        slot_free_at = [float(rt_m)] * max_parallel
        lanes = []
        for idx, p in enumerate(phone_order):
            items = by_phone[p]
            est_sec = 40.0  # Android cloud boot & teardown overhead
            for it in items:
                try:
                    prm = json.loads(it.get("params") or "{}")
                except ValueError:
                    prm = {}
                est_sec += float(prm.get("seconds") or 45.0)
                if isinstance(prm.get("steps"), list):
                    for st in prm["steps"]:
                        if isinstance(st, dict) and st.get("seconds"):
                            est_sec += float(st.get("seconds") or 0)
            dur_m = round(max(1.8, est_sec / 60.0), 1)

            earliest_stagger = float(rt_m) + idx * stagger_m
            slot_idx = min(range(max_parallel), key=lambda i: slot_free_at[i])
            start_m = max(slot_free_at[slot_idx], earliest_stagger)
            end_m = min(1440.0, start_m + dur_m)
            slot_free_at[slot_idx] = end_m + 0.5

            sts = actual_by_phone.get(p) or []
            if any(s == "running" for s in sts):
                state = "running"
            elif sts and all(s in ("success", "skipped") for s in sts):
                state = "done"
            elif any(s in ("failed", "error") for s in sts):
                state = "bad"
            elif any(s in ("", "pending") for s in sts):
                state = "queued"
            else:
                state = "projected"

            lanes.append({
                "phone": p,
                "wave": (idx // max_parallel) + 1,
                "tasks": len(items),
                "start_min": round(start_m, 1),
                "end_min": round(end_m, 1),
                "duration_min": dur_m,
                "state": state,
                "label": f"{len(items)} task{'s' if len(items) != 1 else ''} · ~{dur_m:g}m",
            })

        pts = ([rt_m] + [ln["start_min"] for ln in lanes] + [ln["end_min"] for ln in lanes]) if lanes else [rt_m, now_min]
        win_start = max(0, int(min(pts) - 10))
        win_end = min(1440, int(max(pts) + 18))
        return {
            "ok": True,
            "mode": "routine",
            "today": today,
            "timezone": tz_name,
            "now_min": now_min,
            "run_time": run_time_str,
            "run_time_min": rt_m,
            "max_parallel": max_parallel,
            "stagger_s": int(stagger_s),
            "randomize_plan": bool(str(settings.get("randomize_plan") or "").strip().lower() in ("true", "1", "yes")),
            "window": [win_start, max(win_start + 45, win_end)],
            "lanes": lanes,
        }

    # ---------------------------------------------------------------------------------------------------------------
    # 3. Pre-Flight Cost & Guardrail Impact Pill
    # ---------------------------------------------------------------------------------------------------------------
    def preflight_impact(self, body, actor=None):
        settings = self.settings_map()
        snap = self.budget_snapshot(settings)
        paused = str(settings.get("paused") or "").strip().lower() in ("true", "1", "yes")
        today = snap["today"]
        kind = str((body or {}).get("kind") or "quick_task").strip().lower()
        conflicts = []
        if paused:
            conflicts.append("Automation is currently paused on Overview")

        phones_map = self.read_phones()
        groups = {}
        for lab, p in phones_map.items():
            if p["group"]:
                groups.setdefault(p["group"], []).append(lab)

        boot_phones = []
        tasks_count = 0
        est_min = 0.0

        if kind == "warmup":
            platform = str((body or {}).get("platform") or settings.get("warmup_platform") or "YouTube")
            req_phones = (body or {}).get("phones")
            w_rows = self.s.rows("warmup")
            for r in w_rows:
                pl = str(r.get("phone") or "").strip()
                if not pl:
                    continue
                if isinstance(req_phones, list) and req_phones:
                    if pl not in req_phones:
                        continue
                elif not r.get("enabled"):
                    continue
                boot_phones.append(pl)
                tasks_count += 1
                cnt = max(1, int(D.limit_of(r.get("videos_or_min")) or 5))
                est_min += cnt * (1.0 if platform.lower() == "tiktok" else 1.7) + 0.7
            if not boot_phones:
                conflicts.append("0 phones enabled in Warmup")

        elif kind == "routine":
            dry = self.enqueue(batch=today, dry_run=True)
            plan = dry.get("plan") or []
            seen = set()
            for it in plan:
                pl = str(it.get("phone") or "").strip()
                if pl and pl not in seen:
                    seen.add(pl)
                    boot_phones.append(pl)
                tasks_count += 1
                try:
                    prm = json.loads(it.get("params") or "{}")
                except ValueError:
                    prm = {}
                est_min += max(0.35, float(prm.get("seconds") or 40.0) / 60.0)
            est_min += len(boot_phones) * 0.6
            for pr in (dry.get("problems") or [])[:3]:
                conflicts.append(pr)

        elif kind == "videos":
            dry = self.queue_videos(dry_run=True, actor=actor)
            res = (dry.get("result") or {}) if isinstance(dry, dict) else {}
            plan = res.get("plan") or []
            seen = set()
            for it in plan:
                pl = str(it.get("phone") or "").strip()
                if pl and pl not in seen:
                    seen.add(pl)
                    boot_phones.append(pl)
                tasks_count += 1
                est_min += 1.4
            est_min += len(boot_phones) * 0.5
            for pr in (res.get("problems") or [])[:3]:
                conflicts.append(pr)

        else:
            # quick_task (single phone or group + Library task or Playbook)
            target = str((body or {}).get("phone") or "").strip()
            task_name = str((body or {}).get("task") or "").strip()
            dur_raw = str((body or {}).get("duration_s") or "").strip()
            account = str((body or {}).get("account") or "").strip()
            labels = [target] if target in phones_map else (groups.get(target) or [])
            for lab in labels:
                p_obj = phones_map.get(lab)
                if not p_obj:
                    continue
                if not p_obj["enabled"]:
                    conflicts.append(f"{lab} is switched off")
                    continue
                boot_phones.append(lab)

            pbs = self.read_playbooks()
            per_phone_tasks = len(pbs[task_name]) if task_name in pbs else (1 if task_name else 0)
            tasks_count = len(boot_phones) * per_phone_tasks
            dur_s = float(dur_raw) if dur_raw.replace(".", "", 1).isdigit() else 0.0
            if task_name in pbs:
                step_sec = sum(float(st["duration"]) if str(st.get("duration") or "").isdigit() else (dur_s or 35.0) for st in pbs[task_name])
            elif "shorts" in task_name.lower():
                step_sec = 125.0
            else:
                step_sec = dur_s if dur_s > 0 else 55.0
            est_min = len(boot_phones) * (0.6 + step_sec / 60.0)

            # Check daily like/comment caps
            v_kind = D.task_video_kind(task_name)
            if v_kind and boot_phones:
                if D.wants_comment(v_kind) and target not in phones_map:
                    conflicts.append("Comments require a single phone, not a group")
                max_likes = D.limit_of(settings.get("max_likes_per_day"))
                max_comments = D.limit_of(settings.get("max_comments_per_day"))
                if max_likes is not None or max_comments is not None:
                    likes_today, comments_today = {}, {}
                    for t in self.s.query("SELECT phone, task, account, status FROM tasks WHERE substr(COALESCE(batch,''),1,10)=?", (today,)):
                        tk = D.task_video_kind(str(t["task"] or "").strip())
                        if not tk or str(t["status"] or "").lower() not in ("", "pending", "running", "success"):
                            continue
                        ek = self._engagement_channel_key(str(t["phone"] or "").strip(), t.get("account"))
                        if D.wants_like(tk):
                            likes_today[ek] = likes_today.get(ek, 0) + 1
                        if D.wants_comment(tk):
                            comments_today[ek] = comments_today.get(ek, 0) + 1
                    for lab in boot_phones:
                        ek = self._engagement_channel_key(lab, account)
                        if D.wants_like(v_kind) and max_likes is not None and likes_today.get(ek, 0) >= max_likes:
                            conflicts.append(f"{lab} reached daily like cap ({int(max_likes)})")
                        if D.wants_comment(v_kind) and max_comments is not None and comments_today.get(ek, 0) >= max_comments:
                            conflicts.append(f"{lab} reached daily comment cap ({int(max_comments)})")

        est_min = round(max(0.0, est_min), 1)
        lim = snap["limit_min"]
        rem_now = snap["remaining_min"]
        rem_after = round(max(0.0, (rem_now or 0.0) - est_min), 1) if lim is not None else None
        over_budget = bool(lim is not None and (snap["used_min"] + snap["leased_min"] + est_min) > lim and est_min > 0)
        if over_budget:
            conflicts.append(f"Exceeds remaining daily phone budget ({rem_now:g}m left)")

        return {
            "ok": True,
            "kind": kind,
            "phones_count": len(boot_phones),
            "phones": boot_phones[:12],
            "tasks_count": tasks_count,
            "est_minutes": est_min,
            "budget": {
                "used_min": snap["used_min"],
                "leased_min": snap["leased_min"],
                "limit_min": lim,
                "remaining_now_min": rem_now,
                "remaining_after_min": rem_after,
                "over_budget": over_budget,
            },
            "conflicts": conflicts,
        }

    # ---------------------------------------------------------------------------------------------------------------
    # 4. Visual Proof Filmstrip / Client Audit Gallery
    # ---------------------------------------------------------------------------------------------------------------
    def proof_gallery(self, scope="all", kind="all", phone="", limit=36, actor=None):
        today = self.today()
        want_today = str(scope or "").lower() == "today"
        want_kind = str(kind or "all").lower()
        want_phone = str(phone or "").strip().lower()
        max_items = max(1, min(int(limit or 36), 120))

        seen_urls = set()
        items = []

        def push_item(url, p_label, k_tag, title, sub, ts, channel=""):
            if not url or url in seen_urls:
                return
            if want_phone and str(p_label or "").strip().lower() != want_phone:
                return
            if want_kind not in ("", "all") and k_tag != want_kind:
                return
            if want_today and ts and str(ts)[:10] != today:
                return
            seen_urls.add(url)
            items.append({
                "url": url,
                "phone": str(p_label or ""),
                "kind": k_tag,
                "title": str(title or "Visual Proof"),
                "subtitle": D.clip(str(sub or ""), 140),
                "timestamp": str(ts or ""),
                "channel": str(channel or ""),
            })

        # 1. Reports with screenshots (Likes, Comments, Readiness, Search, Playbooks)
        rep_rows = self.s.query(
            "SELECT id, timestamp, phone, task, action, status, message, output FROM reports "
            "WHERE COALESCE(output,'') LIKE '%screenshot%' ORDER BY id DESC LIMIT 160"
        )
        for r in rep_rows:
            try:
                obj = json.loads(r.get("output") or "{}")
            except ValueError:
                obj = {}
            if not isinstance(obj, dict) or not obj.get("screenshot"):
                continue
            u = _norm_shot_url(obj.get("screenshot"))
            if not u:
                continue
            t_name = str(r.get("task") or r.get("action") or "Task")
            tl = t_name.lower()
            if "like" in tl or "comment" in tl:
                k_tag = "engagement"
            elif "trial" in tl:
                k_tag = "trial"
            elif "ready" in tl or "check" in tl or "screenshot" in tl:
                k_tag = "check"
            else:
                k_tag = "browse"
            ch = str(obj.get("account") or obj.get("channel") or "")
            if not ch and r.get("phone"):
                ch = self.active_persona_display(r.get("phone"))
            push_item(u, r.get("phone"), k_tag, t_name, r.get("message") or r.get("status"), r.get("timestamp"), ch)

        # 2. Trials evidence
        for tr in reversed(self.s.rows("trials")):
            u = _norm_shot_url(tr.get("evidence"))
            if u:
                push_item(
                    u,
                    tr.get("phone"),
                    "trial",
                    f"Trial · {tr.get('app') or 'Signup'}",
                    tr.get("note") or tr.get("status") or "Verified trial session",
                    tr.get("claimed_at") or "",
                    tr.get("otp_inbox") or "",
                )

        # 3. Handoff screenshots
        for hr in reversed(self.s.rows("handoff")):
            u = _norm_shot_url(hr.get("screenshot"))
            if u:
                push_item(
                    u,
                    hr.get("phone"),
                    "handoff",
                    "CAPTCHA / Handoff Screen",
                    hr.get("qa_status") or hr.get("what_to_do") or "",
                    hr.get("done_at") or "",
                    hr.get("channel") or "",
                )

        # 4. Warmup RPA proof links
        for wr in reversed(self.s.rows("warmup")):
            u = _norm_shot_url(wr.get("youtube_shot"))
            if u:
                push_item(
                    u,
                    wr.get("phone"),
                    "warmup",
                    "Channel Warmup Proof",
                    wr.get("status") or wr.get("keywords") or "",
                    wr.get("scheduled_time") or "",
                    wr.get("persona_channel") or "",
                )

        items.sort(key=lambda x: x["timestamp"] or "", reverse=True)
        return {"ok": True, "today": today, "total": len(items), "items": items[:max_items]}

    # ---------------------------------------------------------------------------------------------------------------
    # 5. Floating Multi-Select Bulk Action Dock (`phones`, `warmup`, `personas`)
    # ---------------------------------------------------------------------------------------------------------------
    def bulk_update(self, body, actor=None):
        is_admin = str((actor or {}).get("role") or "") == "admin"
        table = str((body or {}).get("table") or "").strip().lower()
        op = str((body or {}).get("op") or "").strip().lower()
        raw_ids = (body or {}).get("ids") or []
        ids = [int(x) for x in raw_ids if str(x).isdigit()]
        if not ids:
            return {"ok": False, "error": "no_rows_selected", "detail": "Select at least one item first."}

        if table in ("phones", "personas") and not is_admin:
            return {"ok": False, "error": "forbidden_role", "detail": "Administrator role required for fleet bulk edits."}
        if table not in ("phones", "warmup", "personas"):
            return {"ok": False, "error": "invalid_table"}

        rows_by_id = {int(r["id"]): r for r in self.s.rows(table) if int(r["id"]) in ids}
        selected = [rows_by_id[i] for i in ids if i in rows_by_id]
        if not selected:
            return {"ok": False, "error": "not_found", "detail": "Selected rows no longer exist."}

        # ---- PHONES BULK OPS ----
        if table == "phones":
            if op == "move_group":
                grp = str((body or {}).get("group") or "").strip()
                for r in selected:
                    self.s.update_row("phones", r["id"], {"group": grp})
                return {"ok": True, "updated": len(selected), "group": grp}
            if op == "set_enabled":
                en = bool((body or {}).get("enabled", True))
                for r in selected:
                    self.s.update_row("phones", r["id"], {"enabled": en})
                return {"ok": True, "updated": len(selected), "enabled": en}
            if op == "readiness_check":
                labels = [str(r["label"]).strip() for r in selected if str(r.get("label") or "").strip()]
                res = self.queue_readiness(labels, fix_keyboard=bool((body or {}).get("fix_keyboard", False)))
                if res.get("ok") and (body or {}).get("run", True):
                    res["fire"] = self.wake_runner("readiness")
                return res
            if op == "queue_warmup":
                labels = [str(r["label"]).strip() for r in selected if str(r.get("label") or "").strip()]
                self.warmup_sync_phones()
                for wr in self.s.rows("warmup"):
                    if str(wr.get("phone") or "").strip() in labels:
                        self.s.update_row("warmup", wr["id"], {"enabled": True})
                if (body or {}).get("run"):
                    return self.warmup_start({"phones": labels})
                return {"ok": True, "updated": len(labels), "phones": labels}
            if op == "swap_proxy":
                # Auto-assign unused healthy spare proxies from the `proxies` table to selected phones
                used_servers = set()
                for ph in self.s.rows("phones"):
                    sp = parse_proxy_spec(ph.get("proxy"))
                    if sp and sp.get("server"):
                        used_servers.add(sp["server"].lower())
                api_ok = bool(self._geelark_cred())
                spares = []
                for sr in self.s.rows("proxies"):
                    srv = str(sr.get("server") or "").strip()
                    prt = str(sr.get("port") or "").strip()
                    if not sr.get("enabled") or not srv or not prt.isdigit() or srv.lower() in used_servers:
                        continue
                    spec = {
                        "scheme": str(sr.get("scheme") or "socks5").lower(),
                        "server": srv,
                        "port": int(prt),
                        "username": str(sr.get("username") or ""),
                        "password": str(sr.get("password") or ""),
                    }
                    chk = self._probe_proxy(spec, api_available=api_ok)
                    if chk.get("ok"):
                        spares.append((sr, spec, chk))
                if not spares:
                    return {"ok": False, "error": "no_spare_proxies", "detail": "No verified unused spare proxies available in Health & Proxies."}
                swapped = []
                stamp = self.local_now().strftime("%Y-%m-%d %H:%M")
                for r in selected:
                    if not spares:
                        break
                    sr, new_spec, chk = spares.pop(0)
                    pid = str(r.get("phone_id") or "").strip()
                    if api_ok and pid:
                        upd_res = self._geelark_call("/open/v1/phone/detail/update", {
                            "id": pid,
                            "proxyConfig": {
                                "typeId": PROXY_TYPE_IDS.get(new_spec["scheme"], 1),
                                "server": new_spec["server"],
                                "port": int(new_spec["port"]),
                                "username": new_spec.get("username") or "",
                                "password": new_spec.get("password") or "",
                            },
                        })
                        if upd_res.get("code") != 0:
                            continue
                    new_loc = chk.get("location") or sr.get("location") or r.get("proxy_location") or ""
                    self.s.update_row("phones", r["id"], {"proxy": format_proxy_spec(new_spec), "proxy_location": new_loc})
                    self.s.update_row("proxies", sr["id"], {"status": "in_use", "assigned_phone": r.get("label") or "", "last_checked": stamp})
                    swapped.append({"phone": r.get("label"), "proxy": mask_proxy_display(new_spec)})
                return {"ok": True, "updated": len(swapped), "swapped": swapped}

        # ---- WARMUP BULK OPS (Operator & Admin safe: only OPERATOR_WARMUP_COLS mutated) ----
        if table == "warmup":
            if op == "set_enabled":
                en = bool((body or {}).get("enabled", True))
                for r in selected:
                    self.s.update_row("warmup", r["id"], {"enabled": en})
                return {"ok": True, "updated": len(selected), "enabled": en}
            if op == "set_count":
                cnt = str(max(1, min(60, int(D.limit_of((body or {}).get("videos_or_min")) or 5))))
                for r in selected:
                    self.s.update_row("warmup", r["id"], {"videos_or_min": cnt})
                return {"ok": True, "updated": len(selected), "videos_or_min": cnt}
            if op == "set_keywords":
                kw = D.clip(str((body or {}).get("keywords") or "").strip(), 400)
                for r in selected:
                    self.s.update_row("warmup", r["id"], {"keywords": kw})
                return {"ok": True, "updated": len(selected)}
            if op == "start_selected":
                labels = [str(r["phone"]).strip() for r in selected if str(r.get("phone") or "").strip()]
                for r in selected:
                    if not r.get("enabled"):
                        self.s.update_row("warmup", r["id"], {"enabled": True})
                return self.warmup_start({
                    "platform": (body or {}).get("platform"),
                    "persona_mode": (body or {}).get("persona_mode"),
                    "phones": labels,
                })

        # ---- PERSONAS BULK OPS (Admin-only) ----
        if table == "personas":
            if op == "set_created":
                cr = bool((body or {}).get("created", True))
                for r in selected:
                    self.s.update_row("personas", r["id"], {"created": cr})
                return {"ok": True, "updated": len(selected), "created": cr}
            if op == "set_wave":
                wv = D.clip(str((body or {}).get("wave") or "").strip(), 60)
                for r in selected:
                    self.s.update_row("personas", r["id"], {"wave": wv})
                return {"ok": True, "updated": len(selected), "wave": wv}
            if op == "set_region":
                rg = D.clip(str((body or {}).get("region") or "").strip(), 60)
                for r in selected:
                    self.s.update_row("personas", r["id"], {"region": rg})
                return {"ok": True, "updated": len(selected), "region": rg}
            if op == "set_keywords":
                kw = D.clip(str((body or {}).get("warmup_keywords") or "").strip(), 400)
                for r in selected:
                    self.s.update_row("personas", r["id"], {"warmup_keywords": kw})
                return {"ok": True, "updated": len(selected)}
            if op == "activate_on_phone":
                all_p = self.s.rows("personas")
                touched_phones = set()
                for r in selected:
                    pl = str(r.get("phone") or "").strip()
                    if not pl or pl in touched_phones:
                        continue
                    touched_phones.add(pl)
                    for sib in all_p:
                        if str(sib.get("phone") or "").strip() == pl:
                            is_sel = sib["id"] == r["id"]
                            self.s.update_row("personas", sib["id"], {
                                "active_on_phone": is_sel,
                                "created": True if is_sel else bool(sib.get("created")),
                            })
                return {"ok": True, "updated": len(touched_phones)}

        return {"ok": False, "error": "unknown_bulk_op", "detail": f"Unsupported bulk operation: {table}.{op}"}
