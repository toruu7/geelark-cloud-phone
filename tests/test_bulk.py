#!/usr/bin/env python3
"""Tests for bulk automation: task validation, ADB actions, parallel runner, sheet client and reporting.
Everything runs against a fake ADB and a fake sheet; no phone or network is touched."""

import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch, MagicMock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT_DIR = os.path.join(ROOT, "scripts")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gl_adb
import gl_bulk
import gl_sheets

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


class FakeAdb:
    """Records calls and returns canned results per device."""

    def __init__(self, devices=("A", "B"), focus="com.google.android.youtube"):
        self.devices = list(devices)
        self.focus = focus
        self.calls = []
        self.state = {d: "device" for d in devices}
        self.fail_next = {}   # device -> number of upcoming `monkey` calls to fail
        self.ui_xml = ""
        self.lock = threading.Lock()

    def run_adb(self, args, device=None, timeout=None):
        with self.lock:
            self.calls.append((device, [str(a) for a in args]))
        a = [str(x) for x in args]
        if a[:2] == ["shell", "monkey"]:
            with self.lock:
                if self.fail_next.get(device, 0) > 0:
                    self.fail_next[device] -= 1
                    return {"returncode": 1, "stdout": "", "stderr": "boom"}
            return {"returncode": 0, "stdout": "Events injected: 1", "stderr": ""}
        if a[:3] == ["shell", "dumpsys", "window"]:
            return {"returncode": 0, "stdout": f"mCurrentFocus=Window{{abc u0 {self.focus}/com.x.Main}}", "stderr": ""}
        if a[:3] == ["shell", "wm", "size"]:
            return {"returncode": 0, "stdout": "Physical size: 1000x2000", "stderr": ""}
        if a[:2] == ["exec-out", "uiautomator"]:
            return {"returncode": 0, "stdout": self.ui_xml, "stderr": ""}
        if a[:3] == ["shell", "getprop", "ro.product.model"]:
            return {"returncode": 0, "stdout": "Pixel", "stderr": ""}
        if a[:2] == ["shell", "am"] and "start" in a and any("BAD" in x for x in a):
            return {"returncode": 0, "stdout": "Error: Activity not started, unable to resolve Intent", "stderr": ""}
        return {"returncode": 0, "stdout": "", "stderr": ""}

    def get_state(self, device):
        return self.state.get(device, "offline")

    def list_devices(self, use_cache=True):
        return list(self.devices)

    def calls_for(self, device, *prefix):
        return [c for d, c in self.calls if d == device and c[:len(prefix)] == list(prefix)]


class FakeSheet:
    def __init__(self, tasks=None, claim_error=False):
        self.queue = list(tasks or [])
        self.reports, self.logs, self.summaries, self.costs, self.phone_reports = [], [], [], [], []
        self.cost_rows = {}
        self.claim_error = claim_error
        self.lock = threading.Lock()
        self.reject_writes = False

    flaky_claims = 0           # the next N claims fail with an HTML error page, then claiming works again

    def claim(self, worker, limit=1, exact=False):
        if self.claim_error:
            raise gl_sheets.SheetsError("claim failed: unauthorized")
        if self.flaky_claims > 0:
            self.flaky_claims -= 1
            raise gl_sheets.SheetsError("claim failed: non_json_response <!DOCTYPE html>")
        with self.lock:
            for i, t in enumerate(self.queue):
                dev = t.get("device") or ""
                if dev == worker or (dev == "" and not exact):
                    return [self.queue.pop(i)]
        return []

    def pending_devices(self):
        return sorted({t.get("device") for t in self.queue if t.get("device")})

    def pending_summary(self):
        return {"devices": self.pending_devices(), "blank": len([t for t in self.queue if not t.get("device")])}

    def settings(self):
        return {}

    def call(self, verb, **payload):
        if self.reject_writes:
            return {"ok": False, "error": "request_failed"}
        with self.lock:
            if verb == "costs_open":
                return {"ok": True, "rows": [dict(c) for c in self.cost_rows.values() if c.get("status") == "open"]}
            if verb == "cost":                      # same upsert rule as the sheet script
                key = (payload.get("run_id"), payload.get("phone_id"))
                old = self.cost_rows.get(key)
                if not (old and payload.get("status") == "open" and old.get("status") != "open"):
                    self.cost_rows[key] = dict(payload)
            {"report": self.reports, "log": self.logs, "summary": self.summaries, "cost": self.costs,
             "phone_report": self.phone_reports}[verb].append(payload)
        return {"ok": True}

    def ping(self):
        return {"ok": True}


def adb_patches(fake):
    return [
        patch.object(gl_adb, "run_adb", side_effect=fake.run_adb),
        patch.object(gl_adb, "get_state", side_effect=fake.get_state),
        patch.object(gl_adb, "list_devices", side_effect=fake.list_devices),
        patch.object(gl_adb, "run_adb_bytes", return_value={"returncode": 0, "stdout": PNG, "stderr": ""}),
        patch("time.sleep"),
    ]


class PatchedCase(unittest.TestCase):
    def use_fake(self, fake):
        for p in adb_patches(fake):
            p.start()
            self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return fake


class TestTaskValidation(unittest.TestCase):
    def test_valid_task_defaults(self):
        t = gl_bulk.normalize_task({"action": "open-app", "params": '{"name":"youtube"}'})
        self.assertEqual(t["action"], "open-app")
        self.assertEqual(t["device"], "")
        self.assertTrue(t["task_id"])

    def test_rejects_unknown_and_dangerous_actions(self):
        for act in ("shell", "adb", "rm", "", "install"):
            with self.assertRaises(gl_bulk.TaskError):
                gl_bulk.normalize_task({"action": act})

    def test_params_must_be_json_object_and_small(self):
        for bad in ("not json", "[1,2]", '"x"', "x" * (gl_bulk.MAX_PARAMS_BYTES + 1)):
            with self.assertRaises(gl_bulk.TaskError):
                gl_bulk.normalize_task({"action": "sleep", "params": bad})

    def test_device_serial_validated(self):
        with self.assertRaises(gl_bulk.TaskError):
            gl_bulk.normalize_task({"action": "check-device", "device": "x; rm -rf /"})
        gl_bulk.normalize_task({"action": "check-device", "device": "98.98.125.37:21127"})

    def test_per_action_parameter_rules(self):
        bad = [
            ("open-app", {}), ("open-app", {"name": "not a package!"}), ("deep-link", {"url": "javascript alert"}),
            ("deep-link", {"url": "no-scheme.com"}), ("key", {"name": "power"}), ("tap", {"x": 2, "y": 0.5}),
            ("tap", {"x": "a", "y": 1}), ("swipe", {"x1": 0, "y1": 0, "x2": 1}), ("type", {"text": "héllo"}),
            ("type", {"text": "x" * 501}), ("sleep", {"seconds": 99999}), ("click-text", {}),
            ("flow", {}), ("flow", {"steps": []}), ("flow", {"steps": [{"action": "flow", "steps": []}]}),
            ("flow", {"steps": [{"action": "key", "name": "nope"}]}),
        ]
        for action, params in bad:
            with self.assertRaises(gl_bulk.TaskError, msg=f"{action} {params}"):
                gl_bulk.normalize_task({"action": action, "params": params})

    def test_good_parameters_accepted(self):
        good = [
            ("open-app", {"name": "tiktok"}), ("open-app", {"name": "com.example.app"}),
            ("deep-link", {"url": "https://youtube.com/watch?v=a&t=3"}), ("deep-link", {"url": "tiktok://user/1"}),
            ("key", {"name": "back", "repeat": 3}), ("tap", {"x": 0.5, "y": 0.5}), ("type", {"text": "hello world"}),
            ("sleep", {"seconds": 2}), ("screenshot", {}), ("assert-text", {"text": "Home"}),
            ("flow", {"steps": [{"action": "key", "name": "home"}, {"action": "sleep", "seconds": 1}]}),
        ]
        for action, params in good:
            gl_bulk.normalize_task({"action": action, "params": params})

    def test_load_tasks_file_json_and_csv(self):
        with tempfile.TemporaryDirectory() as d:
            jp = os.path.join(d, "t.json")
            json.dump({"tasks": [{"action": "key", "params": {"name": "home"}}]}, open(jp, "w"))
            self.assertEqual(len(gl_bulk.load_tasks_file(jp)), 1)
            cp = os.path.join(d, "t.csv")
            open(cp, "w", encoding="utf-8").write('task_id,device,action,params\nt1,A,key,"{""name"": ""home""}"\n')
            rows = gl_bulk.load_tasks_file(cp)
            self.assertEqual(rows[0]["task_id"], "t1")
            self.assertEqual(gl_bulk.normalize_task(rows[0])["params"], {"name": "home"})
            json.dump({"nope": 1}, open(jp, "w"))
            with self.assertRaises(gl_bulk.TaskError):
                gl_bulk.load_tasks_file(jp)


class TestActions(PatchedCase):
    def ctx(self, device="A"):
        import time
        return gl_bulk.Ctx(device, "t1", "run", time.monotonic() + 60, os.path.join(self.tmp.name, "shots"))

    def run_action(self, fake, action, params, device="A"):
        return gl_bulk.ACTIONS[action]["run"](self.ctx(device), params)

    def test_deep_link_is_shell_quoted(self):
        fake = self.use_fake(FakeAdb())
        url = "https://y.com/w?v=1&t=3; reboot"
        res = self.run_action(fake, "deep-link", {"url": url})
        self.assertEqual(res["status"], "success")
        sent = fake.calls_for("A", "shell", "am", "start")[0]
        self.assertEqual(sent[-1], gl_adb.shell_quote(url))
        self.assertTrue(sent[-1].startswith("'") and sent[-1].endswith("'"))

    def test_deep_link_reports_unresolvable_intent(self):
        fake = self.use_fake(FakeAdb())
        res = self.run_action(fake, "deep-link", {"url": "https://BAD.example/x"})
        self.assertEqual(res["status"], "failed")

    def test_type_quotes_and_encodes_spaces(self):
        fake = self.use_fake(FakeAdb())
        self.run_action(fake, "type", {"text": "a b;$(x)", "enter": True})
        typed = fake.calls_for("A", "shell", "input", "text")[0]
        self.assertEqual(typed[-1], gl_adb.shell_quote("a%sb;$(x)"))
        self.assertTrue(fake.calls_for("A", "shell", "input", "keyevent"))

    def test_open_app_verifies_foreground(self):
        fake = self.use_fake(FakeAdb(focus="com.google.android.youtube"))
        self.assertEqual(self.run_action(fake, "open-app", {"name": "youtube"})["status"], "success")

    def test_open_app_fails_when_other_app_has_focus(self):
        fake = self.use_fake(FakeAdb(focus="com.android.settings"))
        res = gl_bulk._r_open_app(gl_bulk.Ctx("A", "t", "r", 10 ** 12, "x"), {"name": "youtube", "verify_s": 1})
        self.assertEqual(res["status"], "failed")
        self.assertIn("com.android.settings", res["message"])

    def test_open_app_launch_failure(self):
        fake = self.use_fake(FakeAdb())
        fake.fail_next["A"] = 1
        self.assertEqual(self.run_action(fake, "open-app", {"name": "youtube"})["status"], "failed")

    def test_key_repeat_and_tap_swipe_use_screen_size(self):
        fake = self.use_fake(FakeAdb())
        self.assertEqual(self.run_action(fake, "key", {"name": "back", "repeat": 2})["status"], "success")
        self.assertEqual(len(fake.calls_for("A", "shell", "input", "keyevent")), 2)
        res = self.run_action(fake, "tap", {"x": 0.5, "y": 0.25})
        self.assertEqual(res["output"]["coords"], [500, 500])
        self.assertEqual(self.run_action(fake, "swipe", {"x1": 0.5, "y1": 0.8, "x2": 0.5, "y2": 0.2})["status"], "success")

    def test_screenshot_saved_and_validated(self):
        fake = self.use_fake(FakeAdb())
        res = self.run_action(fake, "screenshot", {})
        self.assertEqual(res["status"], "success")
        self.assertTrue(os.path.exists(res["output"]["path"]))
        with patch.object(gl_adb, "run_adb_bytes", return_value={"returncode": 0, "stdout": b"garbage", "stderr": ""}):
            self.assertEqual(self.run_action(fake, "screenshot", {})["status"], "failed")

    def test_ui_tree_click_and_assert(self):
        fake = self.use_fake(FakeAdb())
        fake.ui_xml = ('<?xml version="1.0"?><hierarchy><node text="Skip" content-desc="" clickable="true" '
                       'bounds="[100,200][300,260]"/><node text="Other" content-desc="" bounds="[0,0][10,10]"/></hierarchy>'
                       "UI hierchary dumped to: /dev/tty")
        res = self.run_action(fake, "click-text", {"text": "skip"})
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["output"]["coords"], [200, 230])
        self.assertTrue(fake.calls_for("A", "shell", "input", "tap", "200", "230"))
        self.assertEqual(self.run_action(fake, "assert-text", {"text": "Other"})["status"], "success")
        self.assertEqual(self.run_action(fake, "assert-text", {"text": "Missing"})["status"], "failed")
        self.assertEqual(self.run_action(fake, "assert-text", {"text": "Missing", "absent": True})["status"], "success")

    def test_ui_parser_rejects_doctype_and_garbage(self):
        self.assertEqual(gl_bulk.parse_ui_nodes('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><hierarchy></hierarchy>'), [])
        self.assertEqual(gl_bulk.parse_ui_nodes("nonsense"), [])
        self.assertEqual(gl_bulk.parse_ui_nodes('<?xml version="1.0"?><hierarchy><node'), [])

    def test_flow_stops_on_first_failure_and_reports_steps(self):
        fake = self.use_fake(FakeAdb())
        steps = [{"action": "key", "name": "home"}, {"action": "assert-text", "text": "Nope"}, {"action": "key", "name": "back"}]
        res = self.run_action(fake, "flow", {"steps": steps})
        self.assertEqual(res["status"], "failed")
        self.assertEqual([s["status"] for s in res["output"]], ["success", "failed"])
        res2 = self.run_action(fake, "flow", {"steps": steps, "continue_on_error": True})
        self.assertEqual(len(res2["output"]), 3)

    def test_check_device(self):
        fake = self.use_fake(FakeAdb())
        res = self.run_action(fake, "check-device", {})
        self.assertEqual(res["output"]["model"], "Pixel")
        fake.state["A"] = "offline"
        self.assertEqual(self.run_action(fake, "check-device", {})["status"], "failed")

    def test_sleep_respects_deadline(self):
        self.use_fake(FakeAdb())
        import time
        ctx = gl_bulk.Ctx("A", "t", "r", time.monotonic() - 1, "x")
        with self.assertRaises(gl_bulk.TaskTimeout):
            gl_bulk.ACTIONS["sleep"]["run"](ctx, {"seconds": 5})


class TestRunner(PatchedCase):
    def run_local(self, fake, tasks, **kw):
        self.use_fake(fake)
        sheet = FakeSheet()
        res = gl_bulk.run_bulk(tasks=tasks, client=sheet, log_dir=self.tmp.name, retries=kw.pop("retries", 1), **kw)
        return res, sheet

    def test_tasks_run_in_parallel_on_their_devices(self):
        fake = FakeAdb(devices=("A", "B"))
        tasks = [{"task_id": f"a{i}", "device": "A", "action": "key", "params": {"name": "home"}} for i in range(3)]
        tasks += [{"task_id": f"b{i}", "device": "B", "action": "key", "params": {"name": "back"}} for i in range(2)]
        res, sheet = self.run_local(fake, tasks)
        self.assertEqual((res["total"], res["success"], res["failed"]), (5, 5, 0))
        self.assertEqual(len(fake.calls_for("A", "shell", "input", "keyevent")), 3)
        self.assertEqual(len(fake.calls_for("B", "shell", "input", "keyevent")), 2)
        self.assertEqual(len(sheet.reports), 5)
        self.assertEqual(len(sheet.summaries), 1)
        self.assertEqual(sheet.summaries[0]["success"], 5)

    def test_any_device_tasks_are_shared(self):
        fake = FakeAdb(devices=("A", "B"))
        tasks = [{"task_id": f"t{i}", "action": "key", "params": {"name": "home"}} for i in range(6)]
        res, sheet = self.run_local(fake, tasks)
        self.assertEqual(res["success"], 6)
        self.assertEqual({r["task_id"] for r in sheet.reports}, {f"t{i}" for i in range(6)})

    def test_retry_then_success_records_attempts(self):
        fake = FakeAdb(devices=("A",))
        fake.fail_next["A"] = 1
        res, sheet = self.run_local(fake, [{"task_id": "r", "action": "open-app", "params": {"name": "youtube"}}])
        self.assertEqual(res["success"], 1)
        self.assertEqual(sheet.reports[0]["attempts"], 2)
        self.assertTrue(any(l["level"] == "warning" for l in sheet.logs))

    def test_failure_after_retries_is_reported_failed(self):
        fake = FakeAdb(devices=("A",))
        fake.fail_next["A"] = 5
        res, sheet = self.run_local(fake, [{"task_id": "r", "action": "open-app", "params": {"name": "youtube"}}], retries=2)
        self.assertEqual((res["success"], res["failed"]), (0, 1))
        self.assertEqual(sheet.reports[0]["attempts"], 3)
        self.assertEqual(sheet.reports[0]["status"], "failed")

    def test_invalid_tasks_are_reported_not_dropped(self):
        fake = FakeAdb(devices=("A",))
        tasks = [{"task_id": "bad", "action": "shell", "params": {"cmd": "id"}},
                 {"task_id": "ok", "action": "key", "params": {"name": "home"}}]
        res, sheet = self.run_local(fake, tasks)
        self.assertEqual((res["total"], res["success"], res["failed"]), (2, 1, 1))
        bad = [r for r in sheet.reports if r["task_id"] == "bad"][0]
        self.assertEqual(bad["status"], "error")
        self.assertIn("unknown action", bad["message"])
        self.assertFalse(fake.calls_for("A", "shell", "id"))

    def test_offline_device_reported_as_other(self):
        fake = FakeAdb(devices=("A",))
        fake.state["A"] = "offline"
        res, sheet = self.run_local(fake, [{"task_id": "o", "action": "key", "params": {"name": "home"}}], retries=0)
        self.assertEqual(sheet.reports[0]["status"], "offline")
        self.assertEqual((res["failed"], res["other"]), (0, 1))

    def test_tasks_for_missing_device_are_skipped_and_reported(self):
        fake = FakeAdb(devices=("A",))
        res, sheet = self.run_local(fake, [{"task_id": "z", "device": "Z", "action": "key", "params": {"name": "home"}}])
        self.assertEqual(sheet.reports[0]["status"], "skipped")
        self.assertEqual(res["other"], 1)
        self.assertEqual(res["total"], 1)

    def test_max_tasks_caps_work(self):
        fake = FakeAdb(devices=("A", "B"))
        tasks = [{"task_id": f"t{i}", "action": "key", "params": {"name": "home"}} for i in range(10)]
        res, sheet = self.run_local(fake, tasks, max_tasks=4)
        self.assertEqual(res["success"], 4)

    def test_worker_survives_unexpected_exception(self):
        fake = FakeAdb(devices=("A",))
        tasks = [{"task_id": "x", "action": "key", "params": {"name": "home"}}, {"task_id": "y", "action": "key", "params": {"name": "back"}}]
        self.use_fake(fake)
        real = gl_bulk.ACTIONS["key"]["run"]
        calls = {"n": 0}

        def flaky(ctx, p):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ValueError("kaboom")
            return real(ctx, p)
        sheet = FakeSheet()
        with patch.dict(gl_bulk.ACTIONS["key"], {"run": flaky}):
            res = gl_bulk.run_bulk(tasks=tasks, client=sheet, log_dir=self.tmp.name, retries=0)
        statuses = {r["task_id"]: r["status"] for r in sheet.reports}
        self.assertEqual(statuses, {"x": "error", "y": "success"})
        self.assertEqual(res["total"], 2)

    def test_timeout_status(self):
        fake = FakeAdb(devices=("A",))
        res, sheet = self.run_local(fake, [{"task_id": "s", "action": "sleep", "params": {"seconds": 100}}], task_timeout=0.0, retries=2)
        self.assertEqual(sheet.reports[0]["status"], "timeout")
        self.assertEqual(sheet.reports[0]["attempts"], 1)  # timeouts are not retried
        self.assertEqual(res["failed"], 1)

    def test_no_devices(self):
        res, sheet = self.run_local(FakeAdb(devices=()), [{"action": "key", "params": {"name": "home"}}])
        self.assertEqual(res["status"], "error")
        self.assertTrue(any(l["level"] == "error" for l in sheet.logs))

    def test_dry_run_touches_nothing(self):
        fake = self.use_fake(FakeAdb())
        sheet = FakeSheet()
        res = gl_bulk.run_bulk(tasks=[{"action": "key", "params": {"name": "home"}}, {"action": "shell"}],
                               client=sheet, dry_run=True, log_dir=self.tmp.name)
        self.assertTrue(res["dry_run"])
        self.assertEqual((len(res["valid"]), len(res["invalid"])), (1, 1))
        self.assertEqual(fake.calls, [])
        self.assertEqual((sheet.reports, sheet.logs, sheet.summaries), ([], [], []))

    def test_dry_run_requires_task_file(self):
        self.use_fake(FakeAdb())
        res = gl_bulk.run_bulk(tasks=None, client=FakeSheet(), dry_run=True, log_dir=self.tmp.name)
        self.assertEqual(res["status"], "error")

    def test_no_task_source(self):
        self.use_fake(FakeAdb())
        self.assertEqual(gl_bulk.run_bulk(tasks=None, client=None, log_dir=self.tmp.name)["status"], "error")

    def test_local_log_always_written(self):
        fake = FakeAdb(devices=("A",))
        res, _ = self.run_local(fake, [{"task_id": "l", "action": "key", "params": {"name": "home"}}])
        kinds = [json.loads(line)["kind"] for line in open(res["log"], encoding="utf-8")]
        self.assertIn("task", kinds)
        self.assertIn("summary", kinds)

    def test_sheet_queue_claim_run_report(self):
        fake = self.use_fake(FakeAdb(devices=("A", "B")))
        rows = [{"task_id": "s1", "device": "", "action": "open-app", "params": '{"name":"youtube"}'},
                {"task_id": "s2", "device": "B", "action": "key", "params": '{"name":"home"}'},
                {"task_id": "s3", "device": "", "action": "teleport", "params": ""}]
        sheet = FakeSheet(rows)
        res = gl_bulk.run_bulk(client=sheet, log_dir=self.tmp.name)
        by_id = {r["task_id"]: r for r in sheet.reports}
        self.assertEqual(by_id["s1"]["status"], "success")
        self.assertEqual(by_id["s2"]["status"], "success")
        self.assertEqual(by_id["s3"]["status"], "error")
        self.assertEqual((res["total"], res["success"], res["failed"]), (3, 2, 1))
        self.assertEqual(sheet.queue, [])

    def test_sheet_claim_failure_stops_worker_and_is_logged(self):
        self.use_fake(FakeAdb(devices=("A",)))
        sheet = FakeSheet([{"task_id": "x", "action": "key", "params": '{"name":"home"}'}], claim_error=True)  # waiting task => not idle
        with patch.object(gl_bulk.time, "sleep"):                  # no real backoff in the test
            res = gl_bulk.run_bulk(client=sheet, log_dir=self.tmp.name)
        self.assertEqual(res["total"], 0)
        self.assertEqual(len([l for l in sheet.logs if "could not fetch tasks" in l["message"]]), gl_bulk.CLAIM_RETRIES)

    def test_transient_claim_failures_are_retried_and_the_tasks_still_run(self):
        # Apps Script sometimes answers a claim with an HTML page; a worker must ride that out, not abandon its phone
        self.use_fake(FakeAdb(devices=("A",)))
        sheet = FakeSheet([{"task_id": "x", "device": "A", "action": "key", "params": '{"name":"home"}'}])
        sheet.flaky_claims = gl_bulk.CLAIM_RETRIES - 2
        with patch.object(gl_bulk.time, "sleep"):
            res = gl_bulk.run_bulk(client=sheet, log_dir=self.tmp.name)
        self.assertEqual((res["total"], res["success"]), (1, 1))
        self.assertEqual(sheet.queue, [])

    def test_failed_sheet_writes_are_spooled_then_flushed(self):
        fake = self.use_fake(FakeAdb(devices=("A",)))
        sheet = FakeSheet()
        sheet.reject_writes = True
        res = gl_bulk.run_bulk(tasks=[{"task_id": "p", "action": "key", "params": {"name": "home"}}], client=sheet, log_dir=self.tmp.name)
        self.assertGreater(res["sheet_write_failures"], 0)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, gl_sheets.SPOOL_NAME)))
        self.assertEqual(res["success"], 1)  # task still ran and is in the local log
        sheet.reject_writes = False
        flushed = gl_sheets.flush_spool(sheet, self.tmp.name)
        self.assertEqual(flushed["remaining"], 0)
        self.assertGreater(flushed["sent"], 0)
        self.assertEqual(sheet.reports[0]["task_id"], "p")
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, gl_sheets.SPOOL_NAME)))


class _Resp:
    def __init__(self, text):
        self._t = text.encode()

    def read(self):
        return self._t

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestSheetsClient(unittest.TestCase):
    URL = "https://script.google.com/macros/s/ABC/exec"

    def setUp(self):
        p = patch("time.sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_url_must_be_apps_script_https(self):
        for bad in ("http://script.google.com/x", "https://evil.com/exec", "https://script.google.com.evil.com/x", "", None):
            with self.assertRaises(gl_sheets.SheetsError):
                gl_sheets.SheetsClient(bad, "secret")
        gl_sheets.SheetsClient(self.URL, "secret")
        gl_sheets.SheetsClient("https://script.googleusercontent.com/macros/echo", "secret")

    def test_secret_required_and_from_env(self):
        with self.assertRaises(gl_sheets.SheetsError):
            gl_sheets.SheetsClient(self.URL, "")
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(gl_sheets.SheetsClient.from_env())
        with patch.dict(os.environ, {"GEELARK_SHEETS_URL": self.URL, "GEELARK_SHEETS_SECRET": "s3cret"}):
            self.assertIsNotNone(gl_sheets.SheetsClient.from_env())

    def test_call_sends_secret_in_body_not_url_and_parses(self):
        c = gl_sheets.SheetsClient(self.URL, "s3cret")
        with patch("urllib.request.urlopen", return_value=_Resp('{"ok": true, "tasks": [{"task_id": "1"}]}')) as uo:
            self.assertEqual(c.claim("A")[0]["task_id"], "1")
        req = uo.call_args[0][0]
        self.assertNotIn("s3cret", req.full_url)
        self.assertEqual(json.loads(req.data)["secret"], "s3cret")
        self.assertEqual(json.loads(req.data)["worker"], "A")

    def test_secret_not_in_repr_or_errors(self):
        c = gl_sheets.SheetsClient(self.URL, "s3cret")
        self.assertNotIn("s3cret", repr(c))
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            res = c.call("ping")
        self.assertNotIn("s3cret", json.dumps(res))

    def test_retries_then_gives_up_without_raising(self):
        c = gl_sheets.SheetsClient(self.URL, "s", retries=2)
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")) as uo:
            res = c.call("ping")
        self.assertFalse(res["ok"])
        self.assertEqual(uo.call_count, 3)

    def test_non_retryable_http_error_stops_immediately(self):
        c = gl_sheets.SheetsClient(self.URL, "s", retries=3)
        err = urllib.error.HTTPError("u", 403, "Forbidden", {}, io.BytesIO(b""))
        self.addCleanup(err.close)
        with patch("urllib.request.urlopen", side_effect=err) as uo:
            self.assertFalse(c.call("ping")["ok"])
        self.assertEqual(uo.call_count, 1)

    def test_html_reply_is_retried_for_reads_but_not_writes(self):
        c = gl_sheets.SheetsClient(self.URL, "s", retries=2)
        with patch("time.sleep"):
            with patch("urllib.request.urlopen", side_effect=[_Resp("<html>busy</html>"), _Resp('{"ok": true}')]) as uo:
                self.assertTrue(c.call("settings")["ok"])
            self.assertEqual(uo.call_count, 2)
            with patch("urllib.request.urlopen", return_value=_Resp("<html>busy</html>")) as uo:
                self.assertEqual(c.call("report", row={})["error"], "non_json_response")
            self.assertEqual(uo.call_count, 1)                  # a write is never repeated blindly
            with patch("urllib.request.urlopen", return_value=_Resp("<html>busy</html>")) as uo:
                self.assertEqual(c.call("devices")["error"], "non_json_response")
            self.assertEqual(uo.call_count, 3)                  # a read gives up after its retries

    def test_transient_401_is_retried(self):
        c = gl_sheets.SheetsClient(self.URL, "s", retries=2)
        err = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b""))
        self.addCleanup(err.close)
        with patch("urllib.request.urlopen", side_effect=[err, _Resp('{"ok": true}')]) as uo:
            self.assertTrue(c.call("ping")["ok"])
        self.assertEqual(uo.call_count, 2)

    def test_non_json_and_error_responses(self):
        c = gl_sheets.SheetsClient(self.URL, "s", retries=0)
        with patch("urllib.request.urlopen", return_value=_Resp("<html>login</html>")):
            self.assertEqual(c.call("ping")["error"], "non_json_response")
        with patch("urllib.request.urlopen", return_value=_Resp('{"ok": false, "error": "unauthorized"}')):
            with self.assertRaises(gl_sheets.SheetsError):
                c.claim("A")


class TestCliAndBackend(unittest.TestCase):
    def test_cli_exit_codes_and_dry_run(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            tf = os.path.join(d, "t.json")
            json.dump([{"action": "key", "params": {"name": "home"}}, {"action": "nope"}], open(tf, "w"))
            env = {k: v for k, v in os.environ.items() if not k.startswith("GEELARK_SHEETS")}
            env["GEELARK_LOCK_PATH"] = os.path.join(d, "device.lock")      # never the machine-wide lock a real run may hold
            out = subprocess.run([sys.executable, os.path.join(SCRIPT_DIR, "geelark.py"), "bulk-run", "--tasks", tf, "--dry-run", "--log-dir", d],
                                 capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            data = json.loads(out.stdout)
            self.assertEqual((len(data["valid"]), len(data["invalid"])), (1, 1))
            out = subprocess.run([sys.executable, os.path.join(SCRIPT_DIR, "geelark.py"), "bulk-run"],
                                 capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(out.returncode, 1)

    def test_bulk_commands_are_lock_free_and_not_on_bridge(self):
        import geelark
        import webhook_bridge
        for c in ("bulk-run", "bulk-check", "bulk-flush"):
            self.assertIn(c, geelark.LOCK_FREE_COMMANDS)
            self.assertNotIn(c, webhook_bridge.ALLOWED_COMMANDS)  # long-running + mutating: CLI only

    def test_apps_script_present_and_defines_protocol(self):
        src = open(os.path.join(ROOT, "sheets", "apps_script.gs"), encoding="utf-8").read()
        for token in ("function doPost", "LockService", "case 'claim'", "case 'report'", "case 'log'", "case 'summary'", "SECRET", "STALE_MINUTES"):
            self.assertIn(token, src)
        self.assertNotRegex(src, r"SECRET\s*=\s*['\"][^'\"]+['\"]")  # no hardcoded secret

    def test_apps_script_headers_match_python_payloads(self):
        src = open(os.path.join(ROOT, "sheets", "apps_script.gs"), encoding="utf-8").read()
        self.assertIn("body.task_action", src)
        for col in ("task_id", "device", "action", "params", "status", "attempts", "worker", "claimed_at", "finished_at", "result",
                    "run_id", "duration_s", "message", "output"):
            self.assertIn(f"'{col}'", src)


class TestAccountAutoSelection(unittest.TestCase):
    def _you_xml(self, ch_name, handle):
        return (
            '<?xml version="1.0" encoding="UTF-8"?><hierarchy>'
            '<node text="Accounts" content-desc="Accounts" clickable="true" bounds="[40,80][280,180]" />'
            f'<node text="{ch_name}" content-desc="" clickable="false" bounds="[180,320][560,400]" />'
            f'<node text="{handle}" content-desc="" clickable="false" bounds="[180,410][560,470]" />'
            '<node text="You" content-desc="You" clickable="true" bounds="[800,1750][980,1950]" />'
            '</hierarchy>'
        )

    def _drawer_xml(self):
        return (
            '<?xml version="1.0" encoding="UTF-8"?><hierarchy>'
            '<node text="Accounts" content-desc="" clickable="false" bounds="[60,250][300,320]" />'
            '<node text="" content-desc="Alex River&#10;alex.main@example.test" clickable="true" bounds="[40,340][920,460]" />'
            '<node text="" content-desc="Jamie Brook&#10;@jamiebrook_biz&#10;No subscribers" clickable="true" bounds="[80,500][920,680]" />'
            '<node text="Edit channel" content-desc="" clickable="true" bounds="[200,690][450,750]" />'
            '<node text="" content-desc="Alex River&#10;@AlexRiver-main&#10;No subscribers" clickable="true" bounds="[80,900][920,1080]" />'
            '</hierarchy>'
        )

    def test_already_selected_account_runs_without_switching(self):
        fake = FakeAdb(devices=("A",))
        fake.ui_xml = self._you_xml("Jamie Brook", "@jamiebrook_biz")
        sheet = FakeSheet()
        tasks = [{"task_id": "t1", "device": "A", "action": "key", "params": {"name": "home", "account": "Jamie Brook|@jamiebrook_biz"}}]
        with tempfile.TemporaryDirectory() as d:
            ps = adb_patches(fake)
            for p in ps:
                p.start()
            try:
                gl_bulk.run_bulk(tasks=tasks, client=sheet, log_dir=d)
            finally:
                for p in ps:
                    p.stop()
        self.assertEqual(len(sheet.reports), 1)
        rep = sheet.reports[0]
        self.assertEqual(rep["status"], "success")
        out = json.loads(rep["output"])
        self.assertEqual(out["active_account"], "Jamie Brook (@jamiebrook_biz)")
        self.assertFalse(out["account_switched"])
        taps = fake.calls_for("A", "shell", "input", "tap")
        # Tapped You tab (890, 1850), never tapped Accounts (160, 130)
        self.assertTrue(all(int(c[4]) > 1500 for c in taps), taps)

    def test_other_account_selected_auto_switches_verifies_and_caches_for_next_task(self):
        fake = FakeAdb(devices=("A",))
        active = {"who": "clara"}

        orig_run = fake.run_adb

        def dynamic_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            if a[:3] == ["shell", "input", "tap"]:
                x, y = int(a[3]), int(a[4])
                if y < 250:
                    active["state"] = "drawer"
                elif active.get("state") == "drawer" and 850 <= y <= 1100:
                    active["who"] = "olivia"
                    active["state"] = "home"
                elif y > 1600:
                    active["state"] = "you"
            if a[:2] == ["exec-out", "uiautomator"]:
                if active.get("state") == "drawer":
                    xml = self._drawer_xml()
                elif active["who"] == "olivia":
                    xml = self._you_xml("Alex River", "@AlexRiver-main")
                else:
                    xml = self._you_xml("Jamie Brook", "@jamiebrook_biz")
                with fake.lock:
                    fake.calls.append((device, a))
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        tasks = [
            {"task_id": "t1", "device": "A", "action": "deep-link",
             "params": {"url": "https://www.youtube.com/watch?v=Bm84BAtOfQw", "account": "Alex River|@AlexRiver-main"}},
            {"task_id": "t2", "device": "A", "action": "key",
             "params": {"name": "home", "account": "Alex River|@AlexRiver-main"}},
        ]
        sheet = FakeSheet()
        with tempfile.TemporaryDirectory() as d:
            ps = [
                patch.object(gl_adb, "run_adb", side_effect=dynamic_adb),
                patch.object(gl_adb, "get_state", side_effect=fake.get_state),
                patch.object(gl_adb, "list_devices", side_effect=fake.list_devices),
                patch("time.sleep"),
            ]
            for p in ps:
                p.start()
            try:
                gl_bulk.run_bulk(tasks=tasks, client=sheet, log_dir=d)
            finally:
                for p in ps:
                    p.stop()
        self.assertEqual([r["status"] for r in sheet.reports], ["success", "success"])
        out1 = json.loads(sheet.reports[0]["output"])
        out2 = json.loads(sheet.reports[1]["output"])
        self.assertTrue(out1["account_switched"])
        self.assertIn("switched -> Alex River", sheet.reports[0]["message"])
        self.assertFalse(out2["account_switched"])
        # Second task used the worker's verified cache: only t1 dumped uiautomator XML
        ui_dumps = [c for d_id, c in fake.calls if d_id == "A" and c[:2] == ["exec-out", "uiautomator"]]
        self.assertLessEqual(len(ui_dumps), 6)

    def test_missing_account_fails_safely_before_running_task(self):
        fake = FakeAdb(devices=("A",))
        state = {"view": "you"}
        orig_run = fake.run_adb

        def dynamic_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            if a[:3] == ["shell", "input", "tap"] and int(a[4]) < 250:
                state["view"] = "drawer"
            elif a[:3] == ["shell", "input", "keyevent"] and a[3] == "4":
                state["view"] = "you"
            if a[:2] == ["exec-out", "uiautomator"]:
                with fake.lock:
                    fake.calls.append((device, a))
                xml = self._drawer_xml() if state["view"] == "drawer" else self._you_xml("Jamie Brook", "@jamiebrook_biz")
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        tasks = [{"task_id": "t1", "device": "A", "action": "deep-link",
                  "params": {"url": "https://www.youtube.com/watch?v=Bm84BAtOfQw", "account": "Ghost Persona|@ghost_999"}}]
        sheet = FakeSheet()
        with tempfile.TemporaryDirectory() as d:
            ps = [
                patch.object(gl_adb, "run_adb", side_effect=dynamic_adb),
                patch.object(gl_adb, "get_state", side_effect=fake.get_state),
                patch.object(gl_adb, "list_devices", side_effect=fake.list_devices),
                patch("time.sleep"),
            ]
            for p in ps:
                p.start()
            try:
                gl_bulk.run_bulk(tasks=tasks, client=sheet, log_dir=d, retries=1)
            finally:
                for p in ps:
                    p.stop()
        self.assertEqual(sheet.reports[0]["status"], "failed")
        self.assertIn("was not found in the phone's Accounts list", sheet.reports[0]["message"])
        # Crucially, deep-link (am start -a android.intent.action.VIEW) NEVER executed on the wrong account!
        view_calls = [c for d_id, c in fake.calls if "android.intent.action.VIEW" in c]
        self.assertEqual(view_calls, [])


class TestBaseDeepLinkQuoting(unittest.TestCase):
    def test_existing_deep_link_quotes_url(self):
        import geelark
        with patch.object(gl_adb, "run_adb", return_value={"returncode": 0, "stdout": "", "stderr": ""}) as r:
            geelark.deep_link("https://y.com/w?v=1&t=3")
        self.assertEqual(r.call_args[0][0][-1], "'https://y.com/w?v=1&t=3'")


class TestTrialSignupAction(PatchedCase):
    """End-to-end tests for trial-signup: form fill, mail.tm OTP / magic-link verification, and strict stop on human gates."""

    @staticmethod
    def _signup_xml():
        return (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="" content-desc="Work Email" class="android.widget.EditText" clickable="true" bounds="[100,300][900,380]"/>'
            '<node text="" content-desc="Full Name" class="android.widget.EditText" clickable="true" bounds="[100,420][900,500]"/>'
            '<node text="" content-desc="Company Name" class="android.widget.EditText" clickable="true" bounds="[100,540][900,620]"/>'
            '<node text="" content-desc="Create Password" class="android.widget.EditText" clickable="true" bounds="[100,660][900,740]"/>'
            '<node text="Start Free Trial" content-desc="" class="android.widget.Button" clickable="true" bounds="[200,820][800,920]"/>'
            '</hierarchy>'
        )

    @staticmethod
    def _otp_xml():
        return (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Check your email and enter the verification code" content-desc="" class="android.widget.TextView" bounds="[80,200][920,280]"/>'
            '<node text="" content-desc="Verification code" class="android.widget.EditText" clickable="true" bounds="[150,350][850,430]"/>'
            '<node text="Verify" content-desc="" class="android.widget.Button" clickable="true" bounds="[250,500][750,580]"/>'
            '</hierarchy>'
        )

    @staticmethod
    def _welcome_xml():
        return (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Welcome to Zoho CRM" content-desc="" class="android.widget.TextView" bounds="[100,200][900,300]"/>'
            '</hierarchy>'
        )

    @staticmethod
    def _captcha_xml():
        return (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Verify you are human" content-desc="cf-turnstile" class="android.view.View" clickable="true" bounds="[150,400][850,520]"/>'
            '</hierarchy>'
        )

    def test_trial_signup_validation(self):
        gl_bulk.normalize_task({"action": "trial-signup", "params": {"offer_url": "https://example.com/signup"}})
        gl_bulk.normalize_task({"action": "trial-signup", "params": {"offer_url": "https://www.youtube.com/watch?v=zu_rBFlMTeY | #1"}})
        with self.assertRaises(gl_bulk.TaskError):
            gl_bulk.normalize_task({"action": "trial-signup", "params": {"offer_url": "ftp://bad.example"}})

    def test_trial_signup_fills_form_verifies_mailtm_otp_and_closes_chrome(self):
        import gl_trial
        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        state = {"screen": "signup"}
        orig_run = fake.run_adb

        def dynamic_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            if a[:3] == ["shell", "input", "tap"]:
                y = int(a[4])
                if state["screen"] == "signup" and y >= 820:
                    state["screen"] = "otp"
                elif state["screen"] == "otp" and y >= 500:
                    state["screen"] = "welcome"
            if a[:2] == ["exec-out", "uiautomator"]:
                with fake.lock:
                    fake.calls.append((device, a))
                xml = {"signup": self._signup_xml(), "otp": self._otp_xml(), "welcome": self._welcome_xml()}[state["screen"]]
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        def fake_mailtm(method, url, headers=None, body=None, timeout=20):
            if url.endswith("/token"):
                return 200, json.dumps({"token": "jwt-123"})
            if url.endswith("/messages"):
                return 200, json.dumps([{"id": "m1", "subject": "Your Zoho verification code"}])
            if url.endswith("/messages/m1"):
                return 200, json.dumps({"text": "Use verification code 618492 to activate your trial."})
            return 200, "{}"

        self.use_fake(fake)
        with patch.object(gl_adb, "run_adb", side_effect=dynamic_adb), patch.object(gl_trial, "_default_http", side_effect=fake_mailtm):
            sheet = FakeSheet()
            res = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts1", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://example.com/signup",
                    "email": "qa1@mail.example",
                    "mail_password": "MailPw!123",
                    "full_name": "Jamie Brook",
                    "company": "Zoho CRM QA",
                    "success_text": "Welcome",
                }}],
                client=sheet,
                log_dir=self.tmp.name,
                retries=0,
            )
        self.assertEqual((res["total"], res["success"]), (1, 1))
        rep = sheet.reports[0]
        self.assertEqual(rep["status"], "success")
        out = json.loads(rep["output"])
        self.assertEqual(out["filled"], ["email", "name", "company", "password"])
        self.assertTrue(out["otp_used"])
        self.assertTrue(os.path.exists(out["screenshot"]))
        # Verify OTP code 618492 was typed and Chrome was force-stopped (never pm clear)
        typed_texts = [c[-1] for _, c in fake.calls if c[:3] == ["shell", "input", "text"]]
        self.assertTrue(any("618492" in t for t in typed_texts))
        stop_calls = [c for _, c in fake.calls if c[:3] == ["shell", "am", "force-stop"]]
        self.assertTrue(any("com.android.chrome" in c for c in stop_calls))
        pm_clear_calls = [c for _, c in fake.calls if "clear" in c and "pm" in c]
        self.assertEqual(pm_clear_calls, [])

    def test_trial_signup_magic_link_verification(self):
        import gl_trial
        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        state = {"screen": "signup"}
        orig_run = fake.run_adb

        def dynamic_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            if a[:3] == ["shell", "input", "tap"] and int(a[4]) >= 820:
                state["screen"] = "check_mail"
            if a[:2] == ["shell", "am"] and any("verify?token=magic99" in x for x in a):
                state["screen"] = "welcome"
            if a[:2] == ["exec-out", "uiautomator"]:
                xml = (
                    '<?xml version="1.0"?><hierarchy><node text="Check your email to confirm your account" content-desc="" bounds="[50,200][950,300]"/></hierarchy>'
                    if state["screen"] == "check_mail"
                    else (self._welcome_xml() if state["screen"] == "welcome" else self._signup_xml())
                )
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        def fake_mailtm(method, url, headers=None, body=None, timeout=20):
            if url.endswith("/token"):
                return 200, json.dumps({"token": "jwt-123"})
            if url.endswith("/messages"):
                return 200, json.dumps([{"id": "m2", "subject": "Confirm your account"}])
            if url.endswith("/messages/m2"):
                return 200, json.dumps({"text": "Click to activate: https://example.com/verify?token=magic99"})
            return 200, "{}"

        self.use_fake(fake)
        with patch.object(gl_adb, "run_adb", side_effect=dynamic_adb), patch.object(gl_trial, "_default_http", side_effect=fake_mailtm):
            sheet = FakeSheet()
            res = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts2", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://example.com/signup",
                    "email": "qa2@mail.example",
                    "mail_password": "MailPw!123",
                    "success_text": "Welcome",
                }}],
                client=sheet,
                log_dir=self.tmp.name,
                retries=0,
            )
        self.assertEqual(res["success"], 1)
        out = json.loads(sheet.reports[0]["output"])
        self.assertTrue(out["link_used"])

    def test_trial_signup_stops_immediately_on_human_gate_with_zero_taps_and_no_retries(self):
        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        fake.ui_xml = self._captcha_xml()
        self.use_fake(fake)
        sheet = FakeSheet()
        res = gl_bulk.run_bulk(
            tasks=[{"task_id": "ts_gate", "device": "A", "action": "trial-signup", "params": {
                "offer_url": "https://example.com/protected-trial",
                "email": "qa3@mail.example",
                "mail_password": "MailPw!123",
            }}],
            client=sheet,
            log_dir=self.tmp.name,
            retries=2,
        )
        self.assertEqual((res["total"], res["failed"]), (1, 1))
        rep = sheet.reports[0]
        self.assertEqual(rep["status"], "failed")
        self.assertEqual(rep["attempts"], 1)   # human gate must NEVER be retried
        self.assertIn("human_verification_gate", rep["message"])
        out = json.loads(rep["output"])
        self.assertEqual(out["blocker"], "human_verification_gate")
        # Zero taps or text inputs were ever sent to the CAPTCHA / Turnstile screen
        taps = [c for _, c in fake.calls if c[:3] == ["shell", "input", "tap"]]
        types = [c for _, c in fake.calls if c[:3] == ["shell", "input", "text"]]
        self.assertEqual(taps, [])
        self.assertEqual(types, [])

    def test_trial_signup_outlook_imap_alias_otp_human_typing_and_auto_phone(self):
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        import gl_trial

        msg = MIMEMultipart("alternative")
        msg["Subject"] = "Zoho Desk verification code"
        msg["From"] = "noreply@zohocorp.com"
        msg["To"] = "desk_alias_01@outlook.com"
        msg.attach(MIMEText("<p>Your Zoho security code is <b>742915</b>.</p>", "html", "utf-8"))
        raw_rfc822 = msg.as_bytes()

        imap_logins = []

        class FakeImapConn:
            def __init__(self, host, port):
                self.host = host
                self.port = port

            def login(self, user, pw):
                imap_logins.append((self.host, self.port, user, pw))
                return "OK", [b"Logged in"]

            def select(self, box, readonly=True):
                return "OK", [b"1"]

            def search(self, charset, criteria):
                return "OK", [b"1"]

            def fetch(self, mid, parts):
                return "OK", [(b"1 (RFC822 {120})", raw_rfc822), b")"]

            def logout(self):
                return "BYE", [b"Logging out"]

        # Direct unit check of poll_imap_verification
        direct = gl_trial.poll_imap_verification(
            "desk_alias_01@outlook.com",
            "OutlookAppPw!9",
            imap_user="master_inbox@outlook.com",
            timeout_s=5,
            imap_factory=FakeImapConn,
        )
        self.assertEqual((direct["ok"], direct["found"], direct["code"]), (True, True, "742915"))
        self.assertEqual(imap_logins[0], ("outlook.office365.com", 993, "master_inbox@outlook.com", "OutlookAppPw!9"))

        signup_with_phone_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="" content-desc="Full Name" class="android.widget.EditText" clickable="true" bounds="[100,260][900,340]"/>'
            '<node text="" content-desc="Work Email" class="android.widget.EditText" clickable="true" bounds="[100,380][900,460]"/>'
            '<node text="" content-desc="" password="true" class="android.widget.EditText" clickable="true" bounds="[100,500][900,580]"/>'
            '<node text="" content-desc="" resource-id="rmobile" class="android.widget.EditText" clickable="true" bounds="[100,620][900,700]"/>'
            '<node text="Get Started" content-desc="" class="android.widget.Button" clickable="true" bounds="[200,820][800,920]"/>'
            '</hierarchy>'
        )

        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        state = {"screen": "signup"}
        orig_run = fake.run_adb

        def dynamic_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            if a[:3] == ["shell", "input", "tap"]:
                y = int(a[4])
                if state["screen"] == "signup" and y >= 820:
                    state["screen"] = "otp"
                elif state["screen"] == "otp" and y >= 500:
                    state["screen"] = "welcome"
            if a[:2] == ["exec-out", "uiautomator"]:
                xml = {"signup": signup_with_phone_xml, "otp": self._otp_xml(), "welcome": self._welcome_xml()}[state["screen"]]
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        orig_poll = gl_trial.poll_imap_verification

        def patched_poll(*p_args, **p_kw):
            p_kw["imap_factory"] = FakeImapConn
            return orig_poll(*p_args, **p_kw)

        self.use_fake(fake)
        with patch.object(gl_adb, "run_adb", side_effect=dynamic_adb), patch.object(gl_trial, "poll_imap_verification", side_effect=patched_poll):
            sheet = FakeSheet()
            res = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts_imap", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://example.com/signup",
                    "otp_inbox": "outlook",
                    "email": "desk_alias_01@outlook.com",
                    "imap_user": "master_inbox@outlook.com",
                    "mail_password": "OutlookAppPw!9",
                    "full_name": "Nolan Mercer",
                    "success_text": "Welcome",
                }}],
                client=sheet,
                log_dir=self.tmp.name,
                retries=0,
            )
        self.assertEqual((res["total"], res["success"]), (1, 1))
        out = json.loads(sheet.reports[0]["output"])
        self.assertEqual(out["auth_mode"], "outlook")
        self.assertEqual(out["filled"], ["name", "email", "password", "phone"])
        self.assertTrue(out["auto_phone_used"])
        self.assertTrue(out["otp_used"])
        typed_texts = [c[-1] for _, c in fake.calls if c[:3] == ["shell", "input", "text"]]
        # Human typing split long strings (>6 chars) into multiple bursts while keeping 6-digit OTP intact
        self.assertGreater(len(typed_texts), 8)
        self.assertTrue(any("742915" in t for t in typed_texts))

    def test_trial_signup_google_sso_picks_account_and_confirms_welcome(self):
        sso_landing_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Sign up for your 15-day trial" content-desc="" class="android.widget.TextView" bounds="[80,180][920,260]"/>'
            '<node text="Continue with Google" content-desc="" class="android.widget.Button" clickable="true" bounds="[160,520][880,620]"/>'
            '</hierarchy>'
        )
        sso_picker_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Choose an account" content-desc="" class="android.widget.TextView" bounds="[100,200][900,280]"/>'
            '<node text="persona.slot@example.org" content-desc="" class="android.view.View" clickable="true" bounds="[120,380][900,480]"/>'
            '</hierarchy>'
        )
        sso_consent_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Sign in to Zoho Desk" content-desc="" class="android.widget.TextView" bounds="[100,200][900,280]"/>'
            '<node text="Continue" content-desc="" class="android.widget.Button" clickable="true" bounds="[520,760][880,850]"/>'
            '</hierarchy>'
        )

        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        state = {"screen": "landing"}
        orig_run = fake.run_adb

        def dynamic_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            if a[:3] == ["shell", "input", "tap"]:
                y = int(a[4])
                if state["screen"] == "landing" and 520 <= y <= 620:
                    state["screen"] = "picker"
                elif state["screen"] == "picker" and 380 <= y <= 480:
                    state["screen"] = "consent"
                elif state["screen"] == "consent" and 760 <= y <= 850:
                    state["screen"] = "welcome"
            if a[:2] == ["exec-out", "uiautomator"]:
                xml = {
                    "landing": sso_landing_xml,
                    "picker": sso_picker_xml,
                    "consent": sso_consent_xml,
                    "welcome": self._welcome_xml(),
                }[state["screen"]]
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        self.use_fake(fake)
        with patch.object(gl_adb, "run_adb", side_effect=dynamic_adb):
            sheet = FakeSheet()
            res = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts_sso", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://example.com/signup",
                    "otp_inbox": "google_sso",
                    "success_text": "Welcome",
                }}],
                client=sheet,
                log_dir=self.tmp.name,
                retries=0,
            )
        self.assertEqual((res["total"], res["success"]), (1, 1))
        rep = sheet.reports[0]
        out = json.loads(rep["output"])
        self.assertEqual(out["auth_mode"], "google_sso")
        self.assertTrue(out["google_sso"])
        self.assertEqual(out["filled"], ["google_sso"])
        # Fleet PII protection: phone's Google account address was never scraped or logged into output
        self.assertEqual(out["email"], "")
        self.assertNotIn("persona.slot@example.org", rep["message"])
        self.assertNotIn("persona.slot@example.org", rep["output"])

    def test_google_sso_icon_button_one_tap_and_resume_session_after_captcha_handoff(self):
        import gl_trial

        # 1. Social icon button 'Google' is matched while 'Google Play' is ignored
        icon_nodes = gl_bulk.parse_ui_nodes(
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Download on Google Play" content-desc="" class="android.widget.Button" clickable="true" bounds="[40,120][440,200]"/>'
            '<node text="" content-desc="Google" resource-id="zoho-google" class="android.widget.ImageView" clickable="true" bounds="[200,520][320,620]"/>'
            '</hierarchy>'
        )
        hit = gl_trial.find_google_sso_button(icon_nodes)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["bounds"], (200, 520, 320, 620))

        # 2. Chrome One-Tap 'Continue as ...' button is matched when no @ address row is shown
        onetap_nodes = gl_bulk.parse_ui_nodes(
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Continue as Alex" content-desc="" class="android.widget.Button" clickable="true" bounds="[120,760][920,860]"/>'
            '</hierarchy>'
        )
        ot_hit = gl_trial.find_google_account_node(onetap_nodes)
        self.assertIsNotNone(ot_hit)

        # 3. resume_session=True: if CAPTCHA is STILL on screen, immediately re-triggers human_verification_gate without navigating away
        still_captcha_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Enter the characters seen in the image" content-desc="" resource-id="zohocaptcha" class="android.widget.TextView" bounds="[80,320][920,400]"/>'
            '</hierarchy>'
        )
        post_sso_form_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Company Name" content-desc="" class="android.widget.TextView" bounds="[80,220][500,270]"/>'
            '<node text="" content-desc="" class="android.widget.EditText" bounds="[80,280][920,360]"/>'
            '<node text="I agree to the Terms of Service" content-desc="" resource-id="tos" class="android.widget.CheckBox" checked="false" clickable="true" bounds="[80,460][920,530]"/>'
            '<node text="Create Account" content-desc="" class="android.widget.Button" clickable="true" bounds="[120,620][920,710]"/>'
            '</hierarchy>'
        )
        crm_home_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Get Started with Zoho CRM" content-desc="" class="android.widget.TextView" bounds="[80,180][920,280]"/>'
            '</hierarchy>'
        )

        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        state = {"screen": "still_captcha", "deep_links": 0}
        orig_run = fake.run_adb

        def dynamic_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            if "android.intent.action.VIEW" in a:
                state["deep_links"] += 1
            if a[:3] == ["shell", "input", "tap"]:
                y = int(a[4])
                if state["screen"] == "post_sso" and 620 <= y <= 710:
                    state["screen"] = "crm_home"
            if a[:2] == ["exec-out", "uiautomator"]:
                xml = {
                    "still_captcha": still_captcha_xml,
                    "post_sso": post_sso_form_xml,
                    "crm_home": crm_home_xml,
                }[state["screen"]]
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        self.use_fake(fake)
        with patch.object(gl_adb, "run_adb", side_effect=dynamic_adb):
            # 3a. CAPTCHA still present on resume -> clean human_verification_gate
            sheet1 = FakeSheet()
            res1 = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts_res_1", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://example.com/crm",
                    "otp_inbox": "google_sso",
                    "google_sso": True,
                    "resume_session": True,
                    "company": "River QA",
                    "success_text": "Welcome | Get Started",
                }}],
                client=sheet1, log_dir=self.tmp.name, retries=0,
            )
            self.assertEqual(res1["failed"], 1)
            self.assertEqual(state["deep_links"], 0)
            self.assertIn("human_verification_gate", sheet1.reports[0]["message"])

            # 3b. Human solved CAPTCHA -> resume fills post-SSO Company, ticks ToS, taps Create Account, and verifies 'Get Started'
            state["screen"] = "post_sso"
            sheet2 = FakeSheet()
            res2 = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts_res_2", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://example.com/crm",
                    "otp_inbox": "google_sso",
                    "google_sso": True,
                    "resume_session": True,
                    "company": "River QA",
                    "success_text": "Welcome | Get Started",
                }}],
                client=sheet2, log_dir=self.tmp.name, retries=0,
            )
            self.assertEqual((res2["total"], res2["success"]), (1, 1))
            self.assertEqual(state["deep_links"], 0)  # never re-navigated away from open tab!
            out2 = json.loads(sheet2.reports[0]["output"])
            self.assertTrue(out2["resumed"])
            self.assertIn("company", out2["filled"])

    def test_zoho_landing_page_with_get_started_copy_does_not_false_positive_and_taps_signup_then_google_sprite(self):
        # Regression test: Zoho Desk marketing landing page contains 'Get Started' / 'Home' in copy AND a sticky 'SIGN UP'
        # button at the bottom. A fresh run must NOT declare 'trial session verified' on the landing page; it must tap
        # 'SIGN UP', then locate the Google icon next to 'Or sign in using', pick the Google account, and reach workspace.
        landing_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Home" content-desc="" class="android.widget.TextView" bounds="[40,180][160,230]"/>'
            '<node text="AI help desk software made human-simple. Get Started today with unified dashboard." '
            'content-desc="" class="android.widget.TextView" bounds="[40,360][680,540]"/>'
            '<node text="SIGN UP" content-desc="" class="android.widget.Button" clickable="true" bounds="[100,1250][700,1335]"/>'
            '</hierarchy>'
        )
        signup_sprite_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Get Started with Zoho Desk" content-desc="" class="android.widget.TextView" bounds="[60,180][660,250]"/>'
            '<node text="Email" content-desc="" class="android.widget.EditText" bounds="[60,320][660,400]"/>'
            '<node text="Password" content-desc="" password="true" class="android.widget.EditText" bounds="[60,430][660,510]"/>'
            '<node text="Or sign in using" content-desc="" class="android.widget.TextView" bounds="[60,720][300,770]"/>'
            '<node text="" content-desc="" class="android.view.View" clickable="true" bounds="[320,715][390,775]"/>'
            '<node text="" content-desc="LinkedIn" class="android.view.View" clickable="true" bounds="[410,715][480,775]"/>'
            '</hierarchy>'
        )
        picker_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Choose an account" content-desc="" class="android.widget.TextView" bounds="[80,220][640,290]"/>'
            '<node text="reyktech@example.com" content-desc="" class="android.widget.Button" clickable="true" bounds="[80,420][640,520]"/>'
            '</hierarchy>'
        )
        workspace_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Welcome to Zoho Desk" content-desc="" class="android.widget.TextView" bounds="[60,200][660,280]"/>'
            '</hierarchy>'
        )

        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        st = {"page": "landing", "taps": []}
        orig_run = fake.run_adb

        def dyn_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            if a[:3] == ["shell", "input", "tap"]:
                x, y = int(a[3]), int(a[4])
                st["taps"].append((st["page"], x, y))
                if st["page"] == "landing" and 1240 <= y <= 1340:
                    st["page"] = "signup"
                elif st["page"] == "signup" and 315 <= x <= 395 and 710 <= y <= 780:
                    st["page"] = "picker"
                elif st["page"] == "picker" and 415 <= y <= 525:
                    st["page"] = "workspace"
            if a[:2] == ["exec-out", "uiautomator"]:
                xml = {
                    "landing": landing_xml,
                    "signup": signup_sprite_xml,
                    "picker": picker_xml,
                    "workspace": workspace_xml,
                }[st["page"]]
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        self.use_fake(fake)
        with patch.object(gl_adb, "run_adb", side_effect=dyn_adb):
            sheet = FakeSheet()
            res = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts_zoho_desk", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://www.zoho.com/desk/",
                    "otp_inbox": "google_sso",
                    "google_sso": True,
                    "success_text": "Welcome | Get Started | Dashboard | Home",
                }}],
                client=sheet, log_dir=self.tmp.name, retries=0,
            )
            self.assertEqual((res["total"], res["success"]), (1, 1), sheet.reports)
            self.assertEqual([p for p, _, _ in st["taps"]], ["landing", "signup", "picker"])
            out = json.loads(sheet.reports[0]["output"])
            self.assertNotIn("already_authenticated", out["filled"])

    def test_zoho_7_digit_otp_extraction_copyright_immunity_and_floating_label_input(self):
        import gl_trial

        zoho_otp_nodes = [
            {"text": "accounts.zoho.com/signin/otp", "desc": "", "resource_id": "com.android.chrome:id/url_bar",
             "class": "android.widget.EditText", "bounds": [130, 95, 560, 205]},
            {"text": "Verify your email address", "desc": "", "class": "android.widget.TextView", "bounds": [80, 350, 920, 430]},
            {"text": "A 7-digit verification code has been sent to your email address. demo.operator@example.com",
             "desc": "", "class": "android.widget.TextView", "bounds": [80, 450, 950, 560]},
            {"text": "Enter OTP", "desc": "", "class": "android.view.View", "bounds": [110, 680, 310, 725]},
            {"text": "• • • • • • •", "desc": "", "class": "android.widget.EditText", "clickable": True, "bounds": [85, 650, 995, 830]},
            {"text": "Resend OTP", "desc": "", "class": "android.view.View", "clickable": True, "bounds": [85, 855, 290, 905]},
            {"text": "Verify", "desc": "", "class": "android.widget.Button", "clickable": True, "bounds": [85, 960, 995, 1085]},
            {"text": "© 2026, Zoho Corporation Pvt. Ltd. All Rights Reserved.", "desc": "",
             "class": "android.widget.TextView", "bounds": [80, 1790, 980, 1850]},
        ]
        self.assertTrue(gl_trial.is_otp_screen(zoho_otp_nodes))
        self.assertEqual(gl_trial.detect_expected_otp_digits(zoho_otp_nodes), 7)

        # Must target the webpage OTP EditText (bounds y1=650), never Chrome's url_bar and never 'Resend OTP'
        hit_field = gl_trial.find_input_field(
            zoho_otp_nodes, gl_trial.OTP_INPUT_HINTS, exclude_hints=("email", "password", "phone", "resend", "cancel")
        )
        self.assertIsNotNone(hit_field)
        self.assertEqual(hit_field["bounds"], [85, 650, 995, 830])

        # Copyright year '© 2026' must never be extracted as an OTP code; 7-digit code is prioritized
        no_code_yet = gl_trial.extract_otp_and_link("", "© 2026, Zoho Corporation Pvt. Ltd. All Rights Reserved.", expected_digits=7)
        self.assertEqual(no_code_yet["code"], "")
        parsed_7 = gl_trial.extract_otp_and_link(
            "Zoho Verification",
            "Hello,\nA 7-digit verification code has been generated for your account: 4829105.\n© 2026, Zoho Corporation.",
            expected_digits=7,
        )
        self.assertEqual(parsed_7["code"], "4829105")

        notif_dump = (
            "NotificationRecord(0x12345: pkg=com.google.android.gm user=UserHandle{0})\n"
            "  extras={\n"
            "    android.title=String (Zoho Team)\n"
            "    android.bigText=String (Your 7-digit verification code is 7391048. © 2026, Zoho Corporation)\n"
            "  }\n"
        )
        self.assertEqual(gl_trial.extract_otp_from_notification_dump(notif_dump, expected_digits=7, service_hint="Zoho"), "7391048")

    def test_google_sso_resume_on_zoho_otp_screen_reads_gmail_app_and_escalates_handoff_when_missing(self):
        zoho_otp_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="accounts.zoho.com" resource-id="com.android.chrome:id/url_bar" class="android.widget.EditText" bounds="[130,95][560,205]"/>'
            '<node text="Verify your email address" class="android.widget.TextView" bounds="[80,350][920,430]"/>'
            '<node text="A 7-digit verification code has been sent to your email address. demo.operator@example.com" class="android.widget.TextView" bounds="[80,450][950,560]"/>'
            '<node text="Enter OTP" class="android.view.View" bounds="[110,680][310,725]"/>'
            '<node text="" class="android.widget.EditText" clickable="true" bounds="[85,650][995,830]"/>'
            '<node text="Resend OTP" class="android.view.View" clickable="true" bounds="[85,855][290,905]"/>'
            '<node text="Verify" class="android.widget.Button" clickable="true" bounds="[85,960][995,1085]"/>'
            '<node text="© 2026, Zoho Corporation Pvt. Ltd. All Rights Reserved." class="android.widget.TextView" bounds="[80,1790][980,1850]"/>'
            '</hierarchy>'
        )
        gmail_inbox_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Search in mail" class="android.widget.EditText" bounds="[60,90][940,180]"/>'
            '<node text="Unread Zoho Team, Verify your email address, Your verification code is inside" '
            'class="android.view.ViewGroup" clickable="true" bounds="[40,260][1000,410]"/>'
            '</hierarchy>'
        )
        gmail_empty_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Search in mail" class="android.widget.EditText" bounds="[60,90][940,180]"/>'
            '<node text="Google Community Team, Welcome to your new Google Account" '
            'class="android.view.ViewGroup" clickable="true" bounds="[40,260][1000,410]"/>'
            '</hierarchy>'
        )
        gmail_body_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Verify your email address" class="android.widget.TextView" bounds="[60,220][940,300]"/>'
            '<node text="Use this 7-digit verification code to confirm your Zoho account: 7391048" '
            'class="android.widget.TextView" bounds="[60,360][940,520]"/>'
            '<node text="© 2026, Zoho Corporation Pvt. Ltd." class="android.widget.TextView" bounds="[60,720][940,790]"/>'
            '</hierarchy>'
        )
        zoho_welcome_xml = (
            '<?xml version="1.0"?><hierarchy>'
            '<node text="Welcome to Zoho HelpDesk" class="android.widget.TextView" bounds="[60,220][900,320]"/>'
            '<node text="Tickets" class="android.widget.TextView" bounds="[60,380][320,440]"/>'
            '</hierarchy>'
        )

        fake = FakeAdb(devices=("A",), focus="com.android.chrome")
        st = {"app": "chrome", "chrome_page": "otp", "gmail_page": "inbox", "has_mail": True, "typed": [], "chrome_swipes": 0}
        orig_run = fake.run_adb

        def dyn_adb(args, device=None, timeout=None):
            a = [str(x) for x in args]
            joined = " ".join(a)
            if "dumpsys notification" in joined:
                return {"returncode": 0, "stdout": "", "stderr": ""}
            if "monkey" in a and "com.google.android.gm" in a:
                st["app"] = "gmail"
                st["gmail_page"] = "inbox"
                fake.focus = "com.google.android.gm"
                return {"returncode": 0, "stdout": "Events injected: 1\n", "stderr": ""}
            if "monkey" in a and "com.android.chrome" in a:
                st["app"] = "chrome"
                fake.focus = "com.android.chrome"
                return {"returncode": 0, "stdout": "Events injected: 1\n", "stderr": ""}
            if a[:3] == ["shell", "input", "swipe"] or (len(a) >= 2 and a[0] == "shell" and a[1].startswith("input swipe ")):
                if st["app"] == "chrome":
                    st["chrome_swipes"] += 1
                return {"returncode": 0, "stdout": "", "stderr": ""}
            if a[:3] == ["shell", "input", "text"]:
                st["typed"].append(a[3])
                return {"returncode": 0, "stdout": "", "stderr": ""}
            if a[:3] == ["shell", "input", "tap"]:
                y = int(a[4])
                if st["app"] == "gmail" and st["gmail_page"] == "inbox" and st["has_mail"] and 250 <= y <= 420:
                    st["gmail_page"] = "body"
                elif st["app"] == "chrome" and st["chrome_page"] == "otp" and 950 <= y <= 1095 and "".join(st["typed"]) == "7391048":
                    st["chrome_page"] = "welcome"
                return {"returncode": 0, "stdout": "", "stderr": ""}
            if a[:2] == ["exec-out", "uiautomator"]:
                if st["app"] == "gmail":
                    xml = gmail_body_xml if st["gmail_page"] == "body" else (gmail_inbox_xml if st["has_mail"] else gmail_empty_xml)
                else:
                    xml = zoho_welcome_xml if st["chrome_page"] == "welcome" else zoho_otp_xml
                return {"returncode": 0, "stdout": xml, "stderr": ""}
            return orig_run(args, device=device, timeout=timeout)

        self.use_fake(fake)
        with patch.object(gl_adb, "run_adb", side_effect=dyn_adb):
            # Case A: Automatic Gmail app 7-digit OTP retrieval -> enters 7391048, taps Verify, completes!
            sheet_ok = FakeSheet()
            res_ok = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts_zoho_otp_ok", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://www.zoho.com/desk/",
                    "otp_inbox": "google_sso",
                    "google_sso": True,
                    "resume_session": True,
                    "company": "Zoho HelpDesk",
                    "success_text": "Welcome | Access Zoho | Tickets | Departments | My Area | Onboarding",
                }}],
                client=sheet_ok, log_dir=self.tmp.name, retries=0,
            )
            self.assertEqual((res_ok["total"], res_ok["success"]), (1, 1), sheet_ok.reports)
            self.assertEqual(st["chrome_swipes"], 0)  # zero wasted scrolls looking for 'Sign in with Google'
            self.assertEqual("".join(st["typed"]), "7391048")
            out_ok = json.loads(sheet_ok.reports[0]["output"])
            self.assertTrue(out_ok["otp_used"])
            self.assertIn("otp:gmail_app", out_ok["filled"])

            # Case B: Gmail has not received the OTP yet -> fast human_verification_gate escalation (never shuts phone off abruptly)
            st.update({"app": "chrome", "chrome_page": "otp", "gmail_page": "inbox", "has_mail": False, "typed": [], "chrome_swipes": 0})
            fake.focus = "com.android.chrome"
            sheet_gate = FakeSheet()
            res_gate = gl_bulk.run_bulk(
                tasks=[{"task_id": "ts_zoho_otp_gate", "device": "A", "action": "trial-signup", "params": {
                    "offer_url": "https://www.zoho.com/desk/",
                    "otp_inbox": "google_sso",
                    "google_sso": True,
                    "resume_session": True,
                    "company": "Zoho HelpDesk",
                    "success_text": "Welcome | Access Zoho | Tickets | Departments | My Area | Onboarding",
                }}],
                client=sheet_gate, log_dir=self.tmp.name, retries=0,
            )
            self.assertEqual(res_gate["failed"], 1)
            self.assertEqual(fake.focus, "com.android.chrome")  # restored browser foreground before escalating
            out_gate = json.loads(sheet_gate.reports[0]["output"])
            self.assertEqual(out_gate["blocker"], "human_verification_gate")
            self.assertEqual(out_gate["stage"], "email_otp")
            self.assertIn("email_otp_required", out_gate["human_gate"])
            self.assertIn("7-digit", out_gate["human_gate"])


if __name__ == "__main__":
    unittest.main()
