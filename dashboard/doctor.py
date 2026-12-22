"""Auto-Healing Proxy & Fleet Health Doctor (standard library only).

Checks:
1. GeeLark OpenAPI connectivity, paid-plan status (code 40011), and wallet balance (/open/v1/pay/wallet).
2. Fleet phone readiness, running-phone state, and proxy IP collisions across all phones (no two phones share an IP).
3. Per-phone and spare-pool proxy reachability via GeeLark /open/v1/proxy/check (with TCP socket fallback when offline/40011).
4. Optional auto-healing: swaps dead proxies on stopped phones with verified unused proxies via /open/v1/phone/detail/update,
   updates the Phones and Warmup tables, logs every change to Reports, and posts Slack/webhook alerts when issues need attention.
"""

import argparse
import json
import os
import re
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from . import drafting as D

DOCTOR_PROGRESS_KEY = "DOCTOR_PROGRESS"
DOCTOR_STALE_S = 15 * 60          # a 'running' flag older than this was left by a server that died mid-check
_DOCTOR_LOCK_GUARD = threading.Lock()

PROXY_TYPE_IDS = {"socks5": 1, "http": 2, "https": 3}


def _truthy(v):
    return v is True or str(v).strip().lower() in ("true", "yes", "y", "1", "on", "checked")


def _blank(v):
    return v is None or str(v).strip() == ""


def default_tcp_probe(host, port, timeout=3.5):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, "TCP reachable"
    except OSError as e:
        return False, f"TCP unreachable: {e}"


def parse_proxy_spec(raw, default_scheme="http"):
    """Parse 'host:port', 'host:port:user:pass', or 'scheme://user:pass@host:port' into a dict (or None)."""
    s = str(raw or "").strip()
    if not s:
        return None
    if "://" in s:
        u = urlparse(s)
        if not u.hostname or not u.port:
            return None
        return {
            "scheme": (u.scheme or default_scheme).lower(),
            "server": u.hostname,
            "port": int(u.port),
            "username": u.username or "",
            "password": u.password or "",
        }
    if "@" in s:
        userinfo, _, hostport = s.rpartition("@")
        user, _, pw = userinfo.partition(":")
        host, _, port_s = hostport.rpartition(":")
        if host and port_s.isdigit():
            return {"scheme": default_scheme, "server": host.strip(), "port": int(port_s), "username": user, "password": pw}
    parts = s.split(":")
    if len(parts) == 2 and parts[0].strip() and parts[1].strip().isdigit():
        return {"scheme": default_scheme, "server": parts[0].strip(), "port": int(parts[1].strip()), "username": "", "password": ""}
    if len(parts) >= 4 and parts[0].strip() and parts[1].strip().isdigit():
        return {
            "scheme": default_scheme,
            "server": parts[0].strip(),
            "port": int(parts[1].strip()),
            "username": parts[2],
            "password": ":".join(parts[3:]),
        }
    return None


def format_proxy_spec(spec):
    if not spec or not spec.get("server") or not spec.get("port"):
        return ""
    scheme = str(spec.get("scheme") or "").lower()
    auth = f"{spec['username']}:{spec['password']}@" if spec.get("username") else ""
    prefix = f"{scheme}://" if (scheme and (auth or scheme != "http")) else ""
    return f"{prefix}{auth}{spec['server']}:{spec['port']}"


def mask_proxy_display(spec):
    if not spec or not spec.get("server") or not spec.get("port"):
        return ""
    scheme = str(spec.get("scheme") or "").lower()
    prefix = f"{scheme}://" if scheme and scheme != "http" else ""
    return f"{prefix}{spec['server']}:{spec['port']}"


class DoctorMixin:
    def _webhook_alert_url(self):
        return str(self.env.get("ALERT_WEBHOOK_URL") or self.settings_map().get("alert_webhook_url") or "").strip()

    def send_alert(self, title, lines, key="general", cooldown_min=30):
        """Send a Slack/Discord/webhook JSON alert with cooldown deduplication. Never raises or leaks secrets."""
        url = self._webhook_alert_url()
        msg_text = f"[{title}] " + "; ".join(str(x) for x in lines if x)
        self._event("warning", msg_text, "alert")
        if not url or not url.startswith(("https://", "http://")):
            return {"sent": False, "reason": "no_webhook_configured"}
        now_ms = int(self.clock().timestamp() * 1000)
        kv_key = f"LAST_ALERT_MS_{re.sub(r'[^A-Za-z0-9_]+', '_', key)}"
        last_ms = int(float(self.s.kv_get(kv_key, "0") or 0))
        if last_ms and cooldown_min > 0 and (now_ms - last_ms) < cooldown_min * 60000:
            return {"sent": False, "reason": "cooldown"}
        payload = json.dumps({
            "text": f"*{title}*\n" + "\n".join(f"• {x}" for x in lines if x),
            "title": title,
            "items": list(lines),
            "timestamp": self.now_iso(),
        })
        try:
            code, _ = self.http("POST", url, {"Content-Type": "application/json"}, payload, 15)
            if 200 <= code < 300:
                self.s.kv_set(kv_key, str(now_ms))
                return {"sent": True, "http_code": code}
            return {"sent": False, "reason": f"http_{code}"}
        except Exception as e:                                    # noqa: BLE001
            return {"sent": False, "reason": D.clip(D.scrub(e, url), 160)}

    def _probe_proxy(self, spec, api_available=True):
        """Check proxy connectivity via GeeLark /open/v1/proxy/check when available, else TCP socket probe."""
        if not spec or not spec.get("server") or not spec.get("port"):
            return {"ok": False, "message": "missing host:port", "outbound_ip": "", "location": "", "method": "none"}
        scheme = str(spec.get("scheme") or "socks5").lower()
        if scheme not in PROXY_TYPE_IDS:
            scheme = "socks5"
        if api_available and self._geelark_cred():
            payload = {
                "proxyType": scheme,
                "server": spec["server"],
                "port": int(spec["port"]),
                "proxyQueryChannel": "IP2Location",
            }
            if spec.get("username"):
                payload["username"] = spec["username"]
                payload["password"] = spec.get("password") or ""
            res = self._geelark_call("/open/v1/proxy/check", payload)
            code = res.get("code")
            if code == 0 and isinstance(res.get("data"), dict):
                data = res["data"]
                ok = bool(data.get("detectStatus"))
                loc = ", ".join(x for x in (data.get("countryName"), data.get("city")) if x)
                return {
                    "ok": ok,
                    "message": "OK" if ok else str(data.get("message") or "proxy check failed"),
                    "outbound_ip": str(data.get("outboundIP") or ""),
                    "location": loc,
                    "method": "geelark_api",
                }
            if code == 40011:
                api_available = False
            elif code is not None and code != 0:
                return {"ok": False, "message": f"{res.get('msg') or 'check error'} ({code})", "outbound_ip": "", "location": "",
                        "method": "geelark_api", "error": True}
        probe_fn = getattr(self, "tcp_probe", None) or default_tcp_probe
        ok, msg = probe_fn(spec["server"], int(spec["port"]))
        return {"ok": ok, "message": msg, "outbound_ip": "", "location": "", "method": "tcp"}

    def precheck_phone_proxies(self, labels, workers=5):
        """Free, read-only proxy test for the given phones just before work is scheduled on them.

        Uses the proxy GeeLark has on the cloud phone itself (what its own tasks connect through), falling back to the
        Phones-tab proxy. Returns {"checked": bool, "results": {label: probe}, "detail": str}. It fails open: when the
        phone list cannot be read, nothing is checked and nothing should be skipped.
        """
        wanted = {str(x).strip() for x in labels if str(x).strip()}
        if not wanted or not self._geelark_cred():
            return {"checked": False, "results": {}, "detail": "no phones or no GeeLark token"}
        cloud = {}
        page = 1
        while page <= 10:
            pr = self._geelark_call("/open/v1/phone/list", {"page": page, "pageSize": 100})
            if pr.get("code") != 0:
                return {"checked": False, "results": {},
                        "detail": f"could not read the GeeLark phone list ({pr.get('msg') or pr.get('code')})"}
            items = (pr.get("data") or {}).get("items") or []
            for it in items:
                cloud[str(it.get("id") or "")] = it
            if len(cloud) >= int((pr.get("data") or {}).get("total") or 0) or not items:
                break
            page += 1

        specs = {}
        for ph in self.s.rows("phones"):
            lab = str(ph.get("label") or "").strip()
            if lab not in wanted:
                continue
            c_px = (cloud.get(str(ph.get("phone_id") or "").strip()) or {}).get("proxy")
            c_px = c_px if isinstance(c_px, dict) else {}
            spec = None
            if c_px.get("server") and str(c_px.get("port") or "").isdigit():
                spec = {"scheme": str(c_px.get("type") or "socks5").lower(), "server": str(c_px["server"]),
                        "port": int(c_px["port"]), "username": str(c_px.get("username") or ""),
                        "password": str(c_px.get("password") or "")}
            else:
                spec = parse_proxy_spec(ph.get("proxy"))
            if spec:
                specs[lab] = spec          # a phone with no proxy anywhere is left to GeeLark (direct connection)

        results = {}
        if specs:
            with ThreadPoolExecutor(max_workers=max(1, min(workers, len(specs)))) as pool:
                futs = {lab: pool.submit(self._probe_proxy, spec) for lab, spec in specs.items()}
                for lab, fut in futs.items():
                    try:
                        results[lab] = fut.result()
                    except Exception as e:                        # noqa: BLE001
                        results[lab] = {"ok": False, "message": D.clip(str(e), 160), "error": True}
        return {"checked": True, "results": results, "detail": f"checked {len(results)} proxy(ies)"}

    def sync_geelark_proxies(self):
        """Pull saved proxies from GeeLark /open/v1/proxy/list into the dashboard's proxies table."""
        if not self._geelark_cred():
            return {"ok": False, "error": "geelark_token_not_set"}
        saved = []
        page = 1
        while page <= 20:
            res = self._geelark_call("/open/v1/proxy/list", {"page": page, "pageSize": 100})
            if res.get("code") != 0:
                return {"ok": False, "error": f"api_{res.get('code')}", "detail": str(res.get("msg") or "API error")}
            data = res.get("data") or {}
            batch = data.get("list") or []
            saved.extend(batch)
            if len(saved) >= int(data.get("total") or 0) or not batch:
                break
            page += 1

        used_by_ip = {}
        for ph in self.s.rows("phones"):
            sp = parse_proxy_spec(ph.get("proxy"))
            if sp and ph.get("label"):
                used_by_ip.setdefault(sp["server"].lower(), []).append(ph["label"])

        existing = {(str(r.get("server") or "").lower(), str(r.get("port") or "")): r for r in self.s.rows("proxies")}
        added, updated = 0, 0
        for it in saved:
            srv = str(it.get("server") or "").strip()
            prt = str(it.get("port") or "").strip()
            if not srv or not prt:
                continue
            scheme = str(it.get("scheme") or "socks5").lower()
            assigned = ", ".join(used_by_ip.get(srv.lower(), []))
            st = "in_use" if assigned else "unused"
            grp = ((it.get("proxyGroup") or {}).get("name") or "") if isinstance(it.get("proxyGroup"), dict) else ""
            cur = existing.get((srv.lower(), prt))
            vals = {
                "scheme": scheme,
                "server": srv,
                "port": prt,
                "username": str(it.get("username") or ""),
                "password": str(it.get("password") or ""),
                "assigned_phone": assigned,
                "status": cur.get("status") if (cur and cur.get("status") in ("healthy", "dead") and not assigned) else st,
            }
            if grp and (not cur or _blank(cur.get("note"))):
                vals["note"] = f"GeeLark group: {grp}"
            if cur:
                self.s.update_row("proxies", cur["id"], vals)
                updated += 1
            else:
                vals["enabled"] = True
                self.s.add_row("proxies", vals)
                added += 1
        return {"ok": True, "added": added, "updated": updated, "total_remote": len(saved)}

    def doctor_snapshot(self):
        raw = self.s.kv_get("LAST_DOCTOR_REPORT")
        if raw:
            try:
                return json.loads(raw)
            except ValueError:
                pass
        return None

    def _doctor_lock(self):
        with _DOCTOR_LOCK_GUARD:
            if getattr(self, "_doctor_run_lock", None) is None:
                self._doctor_run_lock = threading.Lock()
            return self._doctor_run_lock

    def _doctor_progress_update(self, **kw):
        """Merge kw into the live progress record that the Health page polls while a check runs."""
        prog = getattr(self, "_doctor_prog", None) or {}
        prog.update(kw)
        self._doctor_prog = prog
        self.s.kv_set(DOCTOR_PROGRESS_KEY, json.dumps(prog))

    def doctor_progress(self):
        """Progress of the running health check, or {"running": False}. Proxy fields are already masked."""
        try:
            prog = json.loads(self.s.kv_get(DOCTOR_PROGRESS_KEY) or "{}")
        except ValueError:
            prog = {}
        if not isinstance(prog, dict):
            prog = {}
        if prog.get("running") and time.time() - float(prog.get("started_ts") or 0) > DOCTOR_STALE_S:
            prog["running"] = False
            prog["step"] = "Interrupted (the server stopped during the check)"
        prog["running"] = bool(prog.get("running"))
        return prog

    def run_health_doctor(self, auto_heal=False, check_spare=True):
        """Full fleet health check + optional dead-proxy auto-swap. One check at a time; progress is recorded as it goes."""
        lock = self._doctor_lock()
        if not lock.acquire(blocking=False):
            return {"ok": False, "error": "doctor_running", "progress": self.doctor_progress(),
                    "detail": "A health check is already running. Its progress is shown on Health & Proxies."}
        try:
            self._doctor_prog = {}
            self._doctor_progress_update(running=True, heal=bool(auto_heal), started_at=self.now_iso(), started_ts=time.time(),
                                         step="Checking the GeeLark plan and balance", done=0, total=0, current="", phones=[])
            return self._run_health_doctor(auto_heal, check_spare)
        finally:
            try:
                self._doctor_progress_update(running=False, current="", finished_at=self.now_iso())
            finally:
                lock.release()

    def _run_health_doctor(self, auto_heal=False, check_spare=True):
        settings = self.settings_map()
        stamp = self.local_now(settings).strftime("%Y-%m-%d %H:%M")
        has_token = bool(self._geelark_cred())
        try:
            min_bal = float(settings.get("doctor_min_balance") or 2.0)
        except ValueError:
            min_bal = 2.0

        # 1. Billing & plan check
        api_status = "no_token"
        api_detail = "GEELARK_API_TOKEN is not set on the server"
        balance, gift_money, addon_min = None, None, None
        if has_token:
            w = self._geelark_call("/open/v1/pay/wallet", {})
            w_code = w.get("code")
            if w_code == 0 and isinstance(w.get("data"), dict):
                api_status = "ok"
                balance = float(w["data"].get("balance") or 0.0)
                gift_money = float(w["data"].get("giftMoney") or 0.0)
                addon_min = int(w["data"].get("availableTimeAddOn") or 0)
                api_detail = f"Connected (balance: {balance:.2f}, add-on: {addon_min} min)"
                if balance < min_bal:
                    api_status = "low_balance"
                    api_detail = f"Low balance: {balance:.2f} < {min_bal:.2f} minimum"
            elif w_code == 40011:
                api_status = "plan_expired"
                api_detail = "GeeLark paid plan required or subscription expired (API code 40011)"
            elif w_code in (40002, 40003):
                api_status = "auth_error"
                api_detail = f"GeeLark authentication failed ({w.get('msg') or w_code})"
            else:
                # Some accounts restrict /pay/wallet while /phone/list works: verify against /phone/list
                pl = self._geelark_call("/open/v1/phone/list", {"page": 1, "pageSize": 1})
                if pl.get("code") == 0:
                    api_status = "ok"
                    api_detail = "Connected (wallet endpoint restricted on this key)"
                elif pl.get("code") == 40011:
                    api_status = "plan_expired"
                    api_detail = "GeeLark paid plan required or subscription expired (API code 40011)"
                else:
                    api_status = "api_error"
                    api_detail = f"{pl.get('msg') or w.get('msg') or 'API error'} ({pl.get('code')})"

        api_ok = api_status in ("ok", "low_balance")

        # 2. Cloud phone power state & full proxy inventory (for collision prevention)
        self._doctor_progress_update(step="Reading the cloud phone list")
        cloud_phones = {}
        used_ips = {}
        if api_ok:
            page = 1
            while page <= 10:
                pr = self._geelark_call("/open/v1/phone/list", {"page": page, "pageSize": 100})
                if pr.get("code") != 0:
                    break
                items = (pr.get("data") or {}).get("items") or []
                for it in items:
                    pid = str(it.get("id") or "")
                    cloud_phones[pid] = it
                    px = it.get("proxy") if isinstance(it.get("proxy"), dict) else {}
                    srv = str(px.get("server") or "").strip().lower()
                    if srv:
                        used_ips.setdefault(srv, set()).add(str(it.get("serialName") or pid))
                if len(cloud_phones) >= int((pr.get("data") or {}).get("total") or 0) or not items:
                    break
                page += 1

        phones = self.s.rows("phones")
        ip_owners = {}
        for ph in phones:
            lab = str(ph.get("label") or "").strip()
            sp = parse_proxy_spec(ph.get("proxy"))
            if lab and sp:
                ip_low = sp["server"].lower()
                used_ips.setdefault(ip_low, set()).add(lab)
                if ph.get("enabled") and str(ph.get("group") or "").strip().lower() != "hold":
                    ip_owners.setdefault(ip_low, []).append(lab)

        # 3. Check spare proxy pool
        self._doctor_progress_update(step="Checking spare proxies")
        spare_candidates = []
        for sp_row in self.s.rows("proxies"):
            srv = str(sp_row.get("server") or "").strip()
            prt = str(sp_row.get("port") or "").strip()
            if not srv or not prt or not prt.isdigit():
                continue
            owners = sorted(used_ips.get(srv.lower(), set()))
            in_use = len(owners) > 0
            spec = {
                "scheme": str(sp_row.get("scheme") or "socks5").lower(),
                "server": srv,
                "port": int(prt),
                "username": str(sp_row.get("username") or ""),
                "password": str(sp_row.get("password") or ""),
            }
            upd = {"assigned_phone": ", ".join(owners)}
            if in_use:
                upd["status"] = "in_use"
            elif sp_row.get("enabled") and check_spare:
                chk = self._probe_proxy(spec, api_available=api_ok)
                upd["status"] = "healthy" if chk["ok"] else "dead"
                upd["last_checked"] = stamp
                if chk["outbound_ip"]:
                    upd["outbound_ip"] = chk["outbound_ip"]
                if chk["location"] and _blank(sp_row.get("location")):
                    upd["location"] = chk["location"]
                if chk["ok"]:
                    spare_candidates.append((sp_row, spec, chk))
            self.s.update_row("proxies", sp_row["id"], upd)

        # 4. Check each phone & optionally auto-swap dead proxies
        phone_results = []
        swapped = []
        issues = []
        if api_status == "plan_expired":
            issues.append(api_detail)
        elif api_status in ("low_balance", "auth_error", "api_error"):
            issues.append(api_detail)

        self._doctor_progress_update(step="Checking phone proxies", done=0,
                                     total=sum(1 for p in phones if str(p.get("label") or "").strip()))
        for ph in phones:
            lab = str(ph.get("label") or "").strip()
            if not lab:
                continue
            self._doctor_progress_update(current=lab, done=len(phone_results), phones=phone_results)
            in_hold = str(ph.get("group") or "").strip().lower() == "hold"
            enabled = bool(ph.get("enabled")) and not in_hold
            pid = str(ph.get("phone_id") or "").strip()
            c_info = cloud_phones.get(pid) or {}
            c_proxy = c_info.get("proxy") if isinstance(c_info.get("proxy"), dict) else {}
            spec = parse_proxy_spec(ph.get("proxy"))
            if spec and not spec.get("username") and c_proxy.get("server") == spec["server"]:
                spec["scheme"] = str(c_proxy.get("type") or spec["scheme"]).lower()
                spec["username"] = str(c_proxy.get("username") or "")
                spec["password"] = str(c_proxy.get("password") or "")

            power_code = c_info.get("status", 2)
            is_running = power_code not in (2, None, "")
            if not enabled:
                phone_results.append({
                    "phone": lab, "group": ph.get("group") or "", "ready": bool(ph.get("engage_ready")),
                    "proxy": mask_proxy_display(spec), "location": ph.get("proxy_location") or "",
                    "outbound_ip": "", "status": "hold" if in_hold else "disabled",
                    "note": "On hold" if in_hold else "Switched off",
                })
                continue

            collision = ip_owners.get(spec["server"].lower(), []) if spec else []
            has_collision = len(collision) > 1
            chk = self._probe_proxy(spec, api_available=api_ok) if spec else {"ok": False, "message": "No proxy configured", "outbound_ip": "", "location": ""}

            p_status = "healthy" if (chk["ok"] and not has_collision) else ("collision" if has_collision else "dead")
            note = chk["message"]
            if has_collision:
                note = f"Proxy IP shared with {', '.join(x for x in collision if x != lab)}"
            if not ph.get("engage_ready"):
                issues.append(f"{lab}: not marked engage_ready")

            # Auto-heal dead or colliding proxy using an unused healthy spare
            if auto_heal and p_status in ("dead", "collision"):
                if is_running:
                    note += " (cannot swap while cloud phone is running)"
                elif not spare_candidates:
                    note += " (no verified unused spare proxy available)"
                else:
                    want_loc = str(ph.get("proxy_location") or "").strip().lower()
                    pick_idx = next((i for i, (sr, _, sc) in enumerate(spare_candidates)
                                     if want_loc and want_loc in (str(sr.get("location") or "") + " " + sc.get("location", "")).lower()), 0)
                    sp_row, new_spec, sp_chk = spare_candidates.pop(pick_idx)
                    new_loc = sp_chk.get("location") or sp_row.get("location") or ph.get("proxy_location") or ""
                    can_apply_local = True
                    if api_ok and pid:
                        type_id = PROXY_TYPE_IDS.get(new_spec["scheme"], 1)
                        upd_res = self._geelark_call("/open/v1/phone/detail/update", {
                            "id": pid,
                            "proxyConfig": {
                                "typeId": type_id,
                                "server": new_spec["server"],
                                "port": int(new_spec["port"]),
                                "username": new_spec.get("username") or "",
                                "password": new_spec.get("password") or "",
                            },
                        })
                        if upd_res.get("code") != 0:
                            can_apply_local = False
                            note += f" (GeeLark swap failed: {upd_res.get('msg') or upd_res.get('code')})"
                    if can_apply_local:
                        used_ips.setdefault(new_spec["server"].lower(), set()).add(lab)
                        self.s.update_row("phones", ph["id"], {
                            "proxy": format_proxy_spec(new_spec),
                            "proxy_location": new_loc,
                        })
                        self.s.update_row("proxies", sp_row["id"], {
                            "status": "in_use",
                            "assigned_phone": lab,
                            "last_checked": stamp,
                        })
                        # Re-enable Warmup row if it had been skipped due to an unreachable proxy
                        for wr in self.s.rows("warmup"):
                            if str(wr.get("phone") or "").strip() == lab and "proxy" in str(wr.get("status") or "").lower():
                                self.s.update_row("warmup", wr["id"], {"enabled": True, "status": "Proxy auto-healed"})
                        spec = new_spec
                        chk = sp_chk
                        p_status = "swapped"
                        note = f"Auto-swapped to {mask_proxy_display(new_spec)}" + (" (synced to GeeLark)" if (api_ok and pid) else " (saved locally; sync to GeeLark when plan is active)")
                        swapped.append({"phone": lab, "new_proxy": mask_proxy_display(new_spec)})
                        self._event("info", f"Health Doctor swapped {lab} proxy -> {mask_proxy_display(new_spec)}", "doctor")

            if p_status in ("dead", "collision"):
                issues.append(f"{lab}: {note}")

            phone_results.append({
                "phone": lab,
                "group": ph.get("group") or "",
                "ready": bool(ph.get("engage_ready")),
                "proxy": mask_proxy_display(spec),
                "location": chk.get("location") or ph.get("proxy_location") or "",
                "outbound_ip": chk.get("outbound_ip") or "",
                "status": p_status,
                "note": note,
            })

        self._doctor_progress_update(step="Saving results", current="", done=len(phone_results), phones=phone_results)
        report = {
            "checked_at": self.now_iso(),
            "api_status": api_status,
            "api_detail": api_detail,
            "balance": balance,
            "gift_money": gift_money,
            "addon_minutes": addon_min,
            "summary": {
                "healthy_phones": sum(1 for r in phone_results if r["status"] in ("healthy", "swapped")),
                "proxy_issues": sum(1 for r in phone_results if r["status"] in ("dead", "collision")),
                "swapped": len(swapped),
                "unused_spares": len(spare_candidates),
                "not_ready": sum(1 for r in phone_results if r["status"] not in ("hold", "disabled") and not r["ready"]),
            },
            "phones": phone_results,
            "swapped": swapped,
            "issues": issues,
        }
        self.s.kv_set("LAST_DOCTOR_REPORT", json.dumps(report))
        self.s.kv_set("LAST_DOCTOR_MS", str(int(self.clock().timestamp() * 1000)))
        if issues:
            self.send_alert("GeeLark Fleet Health Doctor", issues[:10], key="doctor_issues")
        return {"ok": True, **report}

    def maybe_run_doctor(self, settings=None):
        settings = settings if settings is not None else self.settings_map()
        if not _truthy(settings.get("doctor_enabled", "FALSE")):
            return None
        try:
            interval_min = max(5, int(float(settings.get("doctor_interval_min") or 60)))
        except ValueError:
            interval_min = 60
        now_ms = int(self.clock().timestamp() * 1000)
        last_ms = int(float(self.s.kv_get("LAST_DOCTOR_MS", "0") or 0))
        if last_ms and (now_ms - last_ms) < interval_min * 60000:
            return None
        return self.run_health_doctor(auto_heal=_truthy(settings.get("doctor_auto_heal", "TRUE")))


def main(argv=None):
    from .engine import Engine
    from .server import DEFAULT_ENV_FILE, load_dotenv
    from .store import Store

    ap = argparse.ArgumentParser(description="GeeLark Fleet Health & Proxy Doctor")
    ap.add_argument("--db", default=os.environ.get("DASHBOARD_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "dashboard.db")))
    ap.add_argument("--env-file", default=os.environ.get("DASHBOARD_ENV", DEFAULT_ENV_FILE))
    ap.add_argument("--heal", action="store_true", help="auto-swap dead proxies using verified unused proxies")
    args = ap.parse_args(argv)

    env = dict(os.environ)
    load_dotenv(args.env_file, env)
    st = Store(args.db)
    eng = Engine(st, env=env)
    res = eng.run_health_doctor(auto_heal=args.heal)
    print(json.dumps({"api_status": res["api_status"], "api_detail": res["api_detail"], "summary": res["summary"], "swapped": res["swapped"], "issues": res["issues"]}, indent=2))
    st.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
