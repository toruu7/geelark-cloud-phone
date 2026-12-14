#!/usr/bin/env python3
"""Tests for the dashboard backend: queue building, the runner verbs (also through the REAL runner client over HTTP), comment
drafting with a fake Gemini, the daily schedule, and the login rules. Everything is local: in-memory SQLite, fake clock, fake
network. No phone, sheet or real service is touched."""

import json
import os
import sys
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for p in (ROOT, os.path.join(ROOT, "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from dashboard import drafting as D
from dashboard.engine import Engine, fill_template
from dashboard.server import App, make_server
from dashboard.store import Store

VIDEO = "https://www.youtube.com/watch?v=u1Yjxw2Wg4Y"
VIDEO2 = "https://youtu.be/hJqZAds9TfI"


_STORES = []
unittest.addModuleCleanup(lambda: [st.close() for st in _STORES])


class Clock:
    def __init__(self, when=None):
        self.when = when or datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc)    # 09:00 in Dhaka

    def __call__(self):
        return self.when

    def advance(self, **kw):
        self.when += timedelta(**kw)


def make_engine(env=None, http=None, clock=None):
    env = {"DASHBOARD_TZ": "Asia/Dhaka"} if env is None else env
    eng = Engine(Store(":memory:"), env=env, clock=clock or Clock(), http=http, sleep=lambda s: None)
    _STORES.append(eng.s)
    return eng


def add_phones(eng, n=3, group="Watch 1"):
    for i in range(1, n + 1):
        eng.s.add_row("phones", {"enabled": True, "label": f"P0{i}", "type": "cloud", "phone_id": f"6421{i}", "group": group})


class TestFillTemplate(unittest.TestCase):
    def test_value_duration_and_errors(self):
        self.assertEqual(json.loads(fill_template('{"url":"{value}"}', "https://x.com/a|b", "")), {"url": "https://x.com/a|b"})
        self.assertEqual(json.loads(fill_template('{"seconds":{duration}}', "", "30")), {"seconds": 30})
        for bad in (('{"u":"{value}"}', "", ""), ('{"seconds":{duration}}', "", ""), ('{"seconds":{duration}}', "", "abc")):
            with self.assertRaises(ValueError):
                fill_template(*bad)


class TestQueue(unittest.TestCase):
    def setUp(self):
        self.eng = make_engine()
        add_phones(self.eng, 3)
        self.eng.s.add_row("routine", {"enabled": True, "phone": "Watch 1", "task": "Check phone is online"})

    def test_a_group_row_makes_one_task_per_phone_with_ids_and_devices(self):
        res = self.eng.enqueue(batch="2026-12-14", dry_run=True)
        self.assertEqual([p["phone"] for p in res["plan"]], ["P01", "P02", "P03"])
        self.assertEqual(res["plan"][0]["device"], "cloud:64211")
        self.assertEqual(res["plan"][0]["task_id"], "2026-12-14-p01-01")
        self.assertEqual(res["problems"], [])

    def test_a_playbook_expands_into_ordered_steps_with_the_routine_value(self):
        self.eng.s.replace_rows("routine", [{"enabled": True, "phone": "P01", "task": "Watch routine", "value": VIDEO, "duration_s": "45"}])
        res = self.eng.enqueue(batch="2026-12-14", dry_run=True)
        self.assertEqual([p["task"] for p in res["plan"]], ["Open YouTube", "Watch YouTube video", "Take screenshot", "Close YouTube"])
        self.assertEqual(json.loads(res["plan"][1]["params"])["steps"][-1]["seconds"], 60)     # the playbook step has its own 60 s

    def test_problems_name_the_row_and_do_not_stop_the_good_rows(self):
        self.eng.s.add_row("routine", {"enabled": True, "phone": "Nobody", "task": "Wait", "duration_s": "5"})
        self.eng.s.add_row("routine", {"enabled": True, "phone": "P01", "task": "No such task"})
        self.eng.s.add_row("routine", {"enabled": True, "phone": "P01", "task": "Open link in YouTube"})     # needs a value
        res = self.eng.enqueue(batch="2026-12-14", dry_run=True)
        self.assertEqual(len(res["plan"]), 3)
        self.assertEqual(len(res["problems"]), 3)
        self.assertIn("Routine row 2", res["problems"][0])
        self.assertIn("needs a value", res["problems"][2])

    def test_queueing_twice_adds_nothing_and_a_new_day_expires_the_old_tasks(self):
        first = self.eng.enqueue(batch="2026-12-14", scheduled=True)
        again = self.eng.enqueue(batch="2026-12-14")
        self.assertEqual((first["enqueued"], again["enqueued"]), (3, 0))
        self.eng.enqueue(batch="2026-12-15")
        st = {r["task_id"]: r["status"] for r in self.eng.s.query("SELECT task_id, status FROM tasks")}
        self.assertEqual(st["2026-12-14-p01-01"], "expired")
        self.assertEqual(st["2026-12-15-p01-01"], "pending")

    def test_hold_others_parks_what_else_is_waiting(self):
        self.eng.enqueue(batch="2026-12-14", scheduled=True)
        self.eng.s.replace_rows("manual", [{"queue": True, "phone": "P02", "task": "Wait", "duration_s": "5"}])
        res = self.eng.queue_manual(hold_others=True)
        self.assertTrue(res["ok"], res)
        waiting = self.eng.s.query("SELECT phone FROM tasks WHERE status='pending'")
        self.assertEqual([w["phone"] for w in waiting], ["P02"])
        row = self.eng.s.rows("manual")[0]
        self.assertEqual((row["queue"], row["status"]), (False, "queued"))

    def test_manual_row_with_a_problem_stays_ticked_with_the_reason(self):
        self.eng.s.replace_rows("manual", [{"queue": True, "phone": "P01", "task": "Open link in YouTube"}])
        self.eng.queue_manual()
        row = self.eng.s.rows("manual")[0]
        self.assertTrue(row["queue"])
        self.assertIn("problem:", row["status"])

    def test_paused_queues_nothing(self):
        self.eng.s.set_setting("paused", "TRUE")
        self.assertEqual(self.eng.enqueue_now({"force": True})["error"], "paused")


class TestRunnerVerbs(unittest.TestCase):
    def setUp(self):
        self.eng = make_engine()
        add_phones(self.eng, 2)
        self.eng.s.add_row("routine", {"enabled": True, "phone": "Watch 1", "task": "Wait", "duration_s": "5"})
        self.eng.enqueue(batch="2026-12-14", scheduled=True)

    def test_claim_is_per_device_one_at_a_time_and_exact_skips_blank_device(self):
        got = self.eng.handle_runner({"action": "claim", "worker": "cloud:64211", "limit": 5, "exact": True})
        self.assertEqual([t["task_id"] for t in got["tasks"]], ["2026-12-14-p01-01"])
        self.assertEqual(self.eng.handle_runner({"action": "claim", "worker": "cloud:64211"})["tasks"], [])    # already running
        self.eng.s.run("INSERT INTO tasks(task_id,device,action,params,status,batch) VALUES('free','','sleep','{}','pending','2026-12-14')")
        self.assertEqual(self.eng.handle_runner({"action": "claim", "worker": "cloud:64212", "exact": True})["tasks"][0]["task_id"],
                         "2026-12-14-p02-01")
        self.assertEqual(self.eng.handle_runner({"action": "claim", "worker": "cloud:64299", "exact": True})["tasks"], [])
        self.assertEqual(self.eng.handle_runner({"action": "claim", "worker": "cloud:64299"})["tasks"][0]["task_id"], "free")

    def test_a_task_stuck_in_running_is_handed_out_again_after_15_minutes(self):
        clock = self.eng.clock
        self.eng.handle_runner({"action": "claim", "worker": "cloud:64211"})
        clock.advance(minutes=10)
        self.assertEqual(self.eng.handle_runner({"action": "claim", "worker": "cloud:64211"})["tasks"], [])
        clock.advance(minutes=6)
        self.assertEqual(len(self.eng.handle_runner({"action": "claim", "worker": "cloud:64211"})["tasks"]), 1)

    def test_devices_lists_waiting_work_and_blank_count(self):
        d = self.eng.handle_runner({"action": "devices"})
        self.assertEqual(sorted(d["devices"]), ["cloud:64211", "cloud:64212"])
        self.assertEqual(d["blank"], 0)

    def test_report_closes_the_task_and_keeps_a_report_row(self):
        self.eng.handle_runner({"action": "claim", "worker": "cloud:64211"})
        self.eng.handle_runner({"action": "report", "task_id": "2026-12-14-p01-01", "status": "timeout", "attempts": 2,
                                "message": "too slow", "task_action": "sleep", "run_id": "r1", "duration_s": 3.5})
        t = self.eng.s.one("SELECT * FROM tasks WHERE task_id='2026-12-14-p01-01'")
        self.assertEqual((t["status"], t["attempts"], t["result"]), ("failed", 2, "too slow"))
        rep = self.eng.s.one("SELECT * FROM reports WHERE task_id='2026-12-14-p01-01'")
        self.assertEqual((rep["status"], rep["phone"], rep["task"]), ("timeout", "P01", "Wait"))

    def test_ready_check_result_marks_the_phone(self):
        self.eng.s.run("INSERT INTO tasks(task_id,device,action,params,status,phone,task) VALUES('rc','cloud:64211','ready-check','{}','running','P01','Check phone is ready')")
        self.eng.handle_runner({"action": "report", "task_id": "rc", "status": "failed", "task_action": "ready-check", "message": "keyboard"})
        p = self.eng.s.rows("phones")[0]
        self.assertEqual((p["engage_ready"], p["engage_note"]), (False, "keyboard"))
        self.eng.handle_runner({"action": "report", "task_id": "rc", "status": "success", "task_action": "ready-check", "message": "ok"})
        self.assertEqual(self.eng.s.rows("phones")[0]["engage_ready"], True)

    def test_cost_rows_open_close_in_place_and_a_late_open_never_reopens(self):
        base = {"action": "cost", "run_id": "r", "device": "cloud:64211", "phone_id": "64211", "currency": "USD",
                "started": "2026-12-14T03:00:00Z"}
        self.eng.handle_runner(dict(base, minutes=0, status="open"))
        self.assertEqual(len(self.eng.handle_runner({"action": "costs_open"})["rows"]), 1)
        self.eng.handle_runner(dict(base, minutes=7.1, cost=0.0497, status="closed", ended="2026-12-14T03:07:00Z"))
        self.eng.handle_runner(dict(base, minutes=0, status="open"))                       # replayed late
        rows = self.eng.s.query("SELECT * FROM costs")
        self.assertEqual((len(rows), rows[0]["status"], rows[0]["minutes"], rows[0]["date"]), (1, "closed", 7.1, "2026-12-14"))
        self.assertEqual(self.eng.handle_runner({"action": "costs_open"})["rows"], [])

    def test_phone_report_is_an_upsert_labelled_from_the_phones_tab(self):
        row = {"action": "phone_report", "run_id": "r", "device": "cloud:64211", "tasks": 4, "done": 3, "failed": 1, "recoveries": 1,
               "first_problem": "x", "problems": "x"}
        self.eng.handle_runner(row)
        self.eng.handle_runner(row)
        rows = self.eng.s.query("SELECT * FROM phone_report")
        self.assertEqual((len(rows), rows[0]["phone"], rows[0]["restarts"]), (1, "P01", 1))

    def test_settings_ping_and_unknown_verbs(self):
        self.assertEqual(self.eng.handle_runner({"action": "settings"})["settings"]["paused"], "FALSE")
        self.assertTrue(self.eng.handle_runner({"action": "ping"})["ok"])
        self.assertEqual(self.eng.handle_runner({"action": "nope"})["error"], "unknown_action")


class FakeGemini:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url))
        if "googleapis.com/youtube" in url:
            return 200, json.dumps({"items": []})
        a = self.answers.pop(0)
        if isinstance(a, tuple):
            return a
        return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(a)}]}}]})


def answer(comments, conf=0.9, safe=True, evidence="02:10 - the pricing table"):
    return {"summary": "A CRM walkthrough.", "safe_to_engage": safe, "confidence": conf, "evidence": evidence,
            "candidates": [{"shape": "q", "comment": c} for c in comments]}


GOOD = ["Does the pricing table include the team plan seats?", "How did you decide which fields go on the deal card?",
        "Could you show the import step for old contacts next?"]


class TestVideos(unittest.TestCase):
    def make(self, answers, **env):
        http = FakeGemini(answers)
        eng = make_engine(env=dict({"DASHBOARD_TZ": "Asia/Dhaka", "GEMINI_API_KEY": "k"}, **env), http=http)
        add_phones(eng, 3)
        return eng, http

    def row(self, eng, **kw):
        base = {"enabled": True, "phone": "P01", "action": "comment", "video_link": VIDEO}
        base.update(kw)
        return eng.s.add_row("videos", base)

    def test_draft_then_review_then_approve_then_queue_with_proof_rules(self):
        eng, http = self.make([answer(GOOD)])
        self.row(eng)
        out = eng.draft_videos()
        self.assertEqual(out["drafted"], 1)
        r = eng.s.rows("videos")[0]
        self.assertEqual(r["status"], "review_ready")
        self.assertEqual(r["comment"], GOOD[0])
        self.assertEqual(r["alternatives"].split(" || "), GOOD[1:])
        eng.s.update_row("videos", r["id"], {"status": "approved"})
        res = eng.queue_videos()
        self.assertTrue(res["ok"], res)
        t = eng.s.one("SELECT * FROM tasks")
        self.assertEqual((t["task"], t["phone"]), ("Comment on video", "P01"))
        self.assertEqual(t["value"], VIDEO + " | " + GOOD[0])
        self.assertEqual(json.loads(t["params"])["recipe"], "comment")
        self.assertEqual(eng.s.rows("videos")[0]["status"], "queued")

    def test_the_same_phone_never_does_the_same_video_twice_and_limits_hold_rows(self):
        eng, _ = self.make([])
        eng.s.set_setting("max_comments_per_day", "1")
        a = self.row(eng, comment=GOOD[0], status="approved")
        b = self.row(eng, comment=GOOD[1], status="approved", video_link=VIDEO2)
        c = self.row(eng, comment=GOOD[2], status="approved")                       # same phone + video as the first
        eng.queue_videos()
        st = {r["id"]: (r["status"], r["note"]) for r in eng.s.rows("videos")}
        self.assertEqual(st[a][0], "queued")
        self.assertEqual(st[b][0], "held")
        self.assertIn("daily comment limit", st[b][1])
        self.assertEqual(st[c][0], "held")

    def test_a_group_may_like_but_a_comment_needs_one_phone(self):
        eng, _ = self.make([])
        like = self.row(eng, phone="Watch 1", action="like", status="approved")
        bad = self.row(eng, phone="Watch 1", action="comment", comment=GOOD[0], status="approved", video_link=VIDEO2)
        eng.queue_videos()
        st = {r["id"]: r["status"] for r in eng.s.rows("videos")}
        self.assertEqual((st[like], st[bad]), ("queued", "error"))
        self.assertEqual(eng.s.one("SELECT COUNT(*) AS n FROM tasks WHERE task='Like video'")["n"], 3)

    def test_gemini_candidates_are_checked_again(self):
        eng, _ = self.make([answer(["Great video, loved the pricing part!", "I have been using this CRM for a year now.",
                                    "Subscribe to my channel for more!"])])
        self.row(eng)
        eng.draft_videos()
        r = eng.s.rows("videos")[0]
        self.assertEqual(r["status"], "skipped")
        self.assertIn("rejected", r["note"])

    def test_low_confidence_or_unsafe_or_no_evidence_is_skipped(self):
        for kw in ({"conf": 0.2}, {"safe": False}, {"evidence": ""}):
            eng, _ = self.make([answer(GOOD, **kw)])
            self.row(eng)
            eng.draft_videos()
            self.assertEqual(eng.s.rows("videos")[0]["status"], "skipped", kw)

    def test_a_duplicate_of_an_earlier_comment_is_refused(self):
        eng, _ = self.make([answer([GOOD[0], GOOD[0].upper(), GOOD[1]])])
        self.row(eng, phone="P02", video_link=VIDEO2, comment=GOOD[0], status="queued")
        self.row(eng)
        eng.draft_videos()
        r = [x for x in eng.s.rows("videos") if x["phone"] == "P01"][0]
        self.assertEqual(r["comment"], GOOD[1])

    def test_your_own_comment_is_checked_not_replaced_and_bad_text_is_an_error(self):
        eng, http = self.make([])
        ok = self.row(eng, comment="Which export format did you use for the final render?")
        bad = self.row(eng, comment="great!!", video_link=VIDEO2)
        eng.draft_videos()
        st = {r["id"]: r["status"] for r in eng.s.rows("videos")}
        self.assertEqual((st[ok], st[bad]), ("approved", "error"))
        self.assertEqual(http.calls, [])

    def test_daily_quota_stops_drafting_with_a_clear_note(self):
        eng, http = self.make([(429, json.dumps({"error": {"message": "Quota exceeded: requests per day limit"}}))])
        self.row(eng)
        self.row(eng, video_link=VIDEO2, phone="P02")
        eng.draft_videos()
        rows = eng.s.rows("videos")
        self.assertEqual(rows[0]["status"], "error")
        self.assertIn("daily quota", rows[0]["note"])
        self.assertEqual(rows[1]["status"], "")                                   # not tried: the same wall
        self.assertEqual(len([c for c in http.calls if "generativelanguage" in c[1]]), 1)

    def test_a_busy_model_backs_off_and_retries_later(self):
        eng, http = self.make([(503, "{}")] * 4)
        self.row(eng)
        eng.draft_videos()
        r = eng.s.rows("videos")[0]
        self.assertTrue(r["note"].startswith("retry 1/8"), r["note"])
        eng.draft_videos()                                                        # too soon: waits
        self.assertEqual(len([c for c in http.calls if "generativelanguage" in c[1]]), 2)   # (the first call tried twice)
        eng.clock.advance(minutes=11)
        eng.draft_videos()
        self.assertTrue(eng.s.rows("videos")[0]["note"].startswith("retry 2/8"))

    def test_no_key_waits_without_calling_anything(self):
        eng = make_engine(env={"DASHBOARD_TZ": "Asia/Dhaka"})
        add_phones(eng, 1)
        self.row(eng)
        out = eng.draft_videos()
        self.assertEqual(out["waiting_for_key"], 1)
        self.assertIn("GEMINI_API_KEY", eng.s.rows("videos")[0]["note"])

    def test_the_key_never_reaches_an_error_text(self):
        res = D.gemini_draft(lambda *a: (_ for _ in ()).throw(RuntimeError("boom secret-key-123")), lambda s: None, VIDEO,
                             {"shapes": ["a"], "recent": [], "others": [], "real": []}, {}, "secret-key-123")
        self.assertNotIn("secret-key-123", json.dumps(res))


class TestSchedule(unittest.TestCase):
    def setUp(self):
        self.eng = make_engine()
        add_phones(self.eng, 2)
        self.eng.s.add_row("routine", {"enabled": True, "phone": "Watch 1", "task": "Wait", "duration_s": "5"})

    def test_the_routine_is_queued_once_a_day_after_run_time(self):
        clock = self.eng.clock
        clock.when = datetime(2026, 12, 14, 2, 30, tzinfo=timezone.utc)           # 08:30 Dhaka: before 09:00
        self.assertIsNone(self.eng.tick()["queued"])
        clock.advance(minutes=45)
        self.assertEqual(self.eng.tick()["queued"]["enqueued"], 2)
        self.assertIsNone(self.eng.tick()["queued"])
        self.assertEqual(self.eng.overview()["next_run"], "tomorrow at 09:00")

    def test_a_missed_day_is_skipped_not_run_at_night(self):
        self.eng.clock.when = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)   # 22:00 Dhaka, 13 h late
        self.assertIsNone(self.eng.tick()["queued"])
        self.assertEqual(self.eng.s.query("SELECT COUNT(*) AS n FROM tasks")[0]["n"], 0)
        self.assertEqual(self.eng.s.one("SELECT status FROM reports WHERE action='schedule'")["status"], "warning")

    def test_pause_and_off_queue_nothing(self):
        self.eng.clock.when = datetime(2026, 12, 14, 4, 0, tzinfo=timezone.utc)
        self.eng.s.set_setting("paused", "TRUE")
        self.assertIsNone(self.eng.tick()["queued"])
        self.assertEqual(self.eng.overview()["status"], "Paused")

    def test_overview_counts_a_batch(self):
        self.eng.clock.when = datetime(2026, 12, 14, 4, 0, tzinfo=timezone.utc)
        self.eng.tick()
        self.eng.handle_runner({"action": "claim", "worker": "cloud:64211"})
        self.eng.handle_runner({"action": "report", "task_id": "2026-12-14-p01-01", "status": "success", "message": "ok"})
        ov = self.eng.overview()
        self.assertEqual((ov["tiles"]["tasks"], ov["tiles"]["done"], ov["tiles"]["unfinished"], ov["tiles"]["phones"]), (2, 1, 1, 2))
        self.assertEqual(ov["phones"][0]["ok"], 1)


class TestFireRoutine(unittest.TestCase):
    URL = "https://api.anthropic.com/v1/claude_code/routines/trig_ABC123/fire"

    def test_not_configured_bad_url_ok_and_cooldown(self):
        eng = make_engine()
        self.assertEqual(eng.fire_routine()["error"], "not_configured")
        eng.env["RUN_URL"], eng.env["RUN_TOKEN"] = "https://evil.example/fire", "tok"
        self.assertEqual(eng.fire_routine()["error"], "bad_url")
        sent = []

        def http(method, url, headers, body, timeout):
            sent.append(headers)
            return 200, json.dumps({"claude_code_session_url": "https://claude.ai/code/session_1"})
        eng.http = http
        eng.env["RUN_URL"] = self.URL
        self.assertTrue(eng.fire_routine()["ok"])
        self.assertEqual(sent[0]["Authorization"], "Bearer tok")
        self.assertEqual(eng.fire_routine()["error"], "cooldown")
        eng.clock.advance(minutes=16)
        self.assertTrue(eng.fire_routine()["ok"])

    def test_queue_and_run_queues_nothing_when_the_trigger_is_not_ready(self):
        eng = make_engine()
        add_phones(eng, 1)
        eng.s.add_row("manual", {"queue": True, "phone": "P01", "task": "Wait", "duration_s": "5"})
        res = eng.queue_and_run("manual")
        self.assertEqual((res["stage"], res["fire"]["error"]), ("fire", "not_configured"))
        self.assertEqual(eng.s.query("SELECT COUNT(*) AS n FROM tasks")[0]["n"], 0)


class TestServerAndRealRunnerClient(unittest.TestCase):
    """The real runner client (scripts/gl_sheets.SheetsClient) talks to the real HTTP server."""

    @classmethod
    def setUpClass(cls):
        env = {"DASHBOARD_TZ": "Asia/Dhaka", "DASHBOARD_PASSWORD": "pw-test", "GEELARK_SHEETS_SECRET": "runner-secret"}
        eng = Engine(Store(":memory:"), env=env, sleep=lambda s: None)
        add_phones(eng, 2)
        eng.s.add_row("routine", {"enabled": True, "phone": "Watch 1", "task": "Wait", "duration_s": "5"})
        cls.app = App(eng, "pw-test", "runner-secret")
        cls.srv = make_server(cls.app, "127.0.0.1", 0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def url(self, path=""):
        return f"http://127.0.0.1:{self.port}{path}"

    def call(self, path, body=None, method="POST", cookie="", headers=None):
        h = {"Content-Type": "application/json"}
        if cookie:
            h["Cookie"] = cookie
        h.update(headers or {})
        req = urllib.request.Request(self.url(path), data=json.dumps(body).encode() if body is not None else None, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode()), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}"), e.headers

    def test_the_real_runner_client_works_unchanged_against_the_dashboard(self):
        import gl_sheets
        with mock.patch.dict(os.environ, {"GEELARK_ALLOW_LOCAL_BACKEND": "1"}):
            client = gl_sheets.SheetsClient(self.url("/exec"), "runner-secret")
            self.assertTrue(client.ping()["ok"])
            self.assertIn("paused", client.settings())
            res = client.call("enqueue", force=True)
            self.assertTrue(res["ok"], res)
            self.assertEqual(client.pending_summary()["devices"], ["cloud:64211", "cloud:64212"])
            tasks = client.claim("cloud:64211", exact=True)
            self.assertEqual(tasks[0]["action"], "sleep")
            self.assertTrue(client.call("report", task_id=tasks[0]["task_id"], status="success", attempts=1, message="done")["ok"])
            reporter = gl_sheets.Reporter("run-x", client=client, log_dir=os.path.join(ROOT, "logs", "_dash_test"))
            reporter.phone_report("cloud:64211", {"tasks": 2, "done": 2, "problems": []})
            reporter.cost_open("cloud:64211", "64211", "2026-12-14T03:00:00Z")
            self.assertEqual(reporter.sheet_failures, 0)

    def test_the_runner_secret_and_the_login_are_enforced(self):
        self.assertEqual(self.call("/exec", {"action": "ping", "secret": "wrong"})[1]["error"], "unauthorized")
        self.assertEqual(self.call("/api/overview", method="GET")[0], 401)
        code, _, _ = self.call("/api/login", {"password": "nope"})
        self.assertEqual(code, 401)
        code, body, headers = self.call("/api/login", {"password": "pw-test"})
        self.assertEqual(code, 200)
        cookie = headers["Set-Cookie"].split(";")[0]
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertEqual(self.call("/api/overview", method="GET", cookie=cookie)[0], 200)
        # a write without the custom header is refused (a form on another site cannot send it)
        self.assertEqual(self.call("/api/table/phones", {"label": "X"}, cookie=cookie)[0], 403)
        code, body, _ = self.call("/api/table/phones", {"label": "P09", "phone_id": "999"}, cookie=cookie, headers={"X-Requested-With": "geelark"})
        self.assertEqual(code, 200)
        _, rows, _ = self.call("/api/table/phones", method="GET", cookie=cookie)
        self.assertIn("P09", [r["label"] for r in rows["rows"]])

    def test_a_forged_session_cookie_is_refused(self):
        self.assertEqual(self.call("/api/overview", method="GET", cookie="gl_session=9999999999.deadbeef")[0], 401)

    def test_login_is_locked_after_five_wrong_tries(self):
        app = App(self.app.engine, "pw-test", "runner-secret")
        results = [app.check_password("9.9.9.9", "bad") for _ in range(6)]
        self.assertEqual(results, [False] * 5 + [None])
        self.assertIsNone(app.check_password("9.9.9.9", "pw-test"))

    def test_static_files_do_not_escape_the_folder(self):
        req = urllib.request.Request(self.url("/static/../server.py"))
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                body = r.read().decode()
        except urllib.error.HTTPError as e:
            body = e.read().decode()
        self.assertNotIn("class Handler", body)


class TestUrlValidation(unittest.TestCase):
    def test_only_known_hosts_get_the_secret(self):
        import gl_sheets
        gl_sheets.validate_url("https://script.google.com/macros/s/abc/exec")
        for bad in ("https://evil.example/exec", "http://script.google.com/x", "http://127.0.0.1:8787/exec"):
            with self.assertRaises(gl_sheets.SheetsError):
                gl_sheets.validate_url(bad)
        with mock.patch.dict(os.environ, {"GEELARK_BACKEND_HOSTS": "dash.example.com"}):
            gl_sheets.validate_url("https://dash.example.com/exec")
            with self.assertRaises(gl_sheets.SheetsError):
                gl_sheets.validate_url("http://dash.example.com/exec")


if __name__ == "__main__":
    unittest.main()


class TestImporter(unittest.TestCase):
    def test_editable_tabs_and_csv_history_import_and_are_safe_to_repeat(self):
        import csv
        import tempfile
        from dashboard import importer
        eng = make_engine()
        data = {"phones": [{"enabled": "TRUE", "label": "P01", "type": "cloud", "phone_id": "111", "group": "Watch 1", "TikTok": "Yes",
                            "engage_ready": "FALSE"}, {"enabled": "FALSE"}],
                "routine": [{"enabled": "TRUE", "phone": "Watch 1", "task": "Wait", "duration_s": "5"}],
                "settings": [{"setting": "run_time", "value": "10:30"}, {"setting": "enabled", "value": False}]}
        self.assertEqual(importer.import_editable(eng.s, data), {"phones": 1, "routine": 1, "settings": 2})
        p = eng.s.rows("phones")[0]
        self.assertEqual((p["label"], p["group"], p["tiktok"], p["engage_ready"]), ("P01", "Watch 1", "Yes", False))
        self.assertEqual(eng.settings_map()["run_time"], "10:30")
        self.assertEqual(eng.settings_map()["enabled"], "FALSE")
        self.assertEqual(len(eng.s.rows("library")), 32)                         # the starter Library is untouched
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "Tasks.csv")
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["task_id", "device", "action", "params", "status", "attempts", "worker", "claimed_at", "finished_at", "result",
                            "batch", "phone", "task", "value"])
                w.writerow(["t1", "cloud:111", "flow", "{}", "success", "1", "w", "", "2026-12-13T05:00:00Z", "ok", "2026-12-13", "P01",
                            "Comment on video", VIDEO + " | " + GOOD[0]])
            self.assertEqual(importer.import_csv(eng.s, "tasks", path), 1)
            self.assertEqual(importer.import_csv(eng.s, "tasks", path), 0)           # repeating adds nothing
        # the history keeps the per-phone rules working: that phone already did that video, and that text is used
        eng.s.add_row("videos", {"enabled": True, "phone": "P01", "action": "comment", "video_link": VIDEO, "comment": GOOD[0],
                                 "status": "approved"})
        res = eng.queue_videos()
        self.assertFalse(res["ok"])
        self.assertIn("already did this video", res["marks"][0]["note"])


class TestHardening(unittest.TestCase):
    """Problems found by the review and the hostile-request run; each one stays fixed."""

    @classmethod
    def setUpClass(cls):
        import http.client
        cls.http = http.client
        env = {"DASHBOARD_TZ": "Asia/Dhaka", "GEELARK_SHEETS_SECRET": "runner-secret"}
        eng = Engine(Store(":memory:"), env=env, sleep=lambda s: None)
        _STORES.append(eng.s)
        add_phones(eng, 2)
        eng.s.add_row("phones", {"enabled": True, "label": "PX", "type": "cloud", "phone_id": "777", "proxy": "http://user:pw@10.0.0.1:8080"})
        cls.app = App(eng, "pässwörd-ß", "runner-secret")
        cls.srv = make_server(cls.app, "127.0.0.1", 0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        c = cls.conn()
        c.request("POST", "/api/login", body=json.dumps({"password": "pässwörd-ß"}).encode("utf-8"), headers={"X-Requested-With": "geelark"})
        r = c.getresponse()
        r.read()
        cls.status = r.status
        cls.cookie = (r.getheader("Set-Cookie") or "").split(";")[0]
        cls.h = {"X-Requested-With": "geelark", "Cookie": cls.cookie, "Content-Type": "application/json"}

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    @classmethod
    def conn(cls):
        return cls.http.HTTPConnection("127.0.0.1", cls.port, timeout=10)

    def test_a_non_ascii_password_can_log_in(self):
        self.assertEqual(self.status, 200)

    def test_a_request_with_a_body_never_breaks_the_next_one_on_the_same_connection(self):
        for method, path, headers in (("DELETE", "/api/table/manual/999", self.h), ("POST", "/api/logout", {"X-Requested-With": "geelark"}),
                                      ("PUT", "/api/settings", {"X-Requested-With": "geelark"}),          # 401: refused before reading
                                      ("POST", "/api/table/phones", {"Cookie": self.cookie})):           # 403: missing header
            c = self.conn()
            c.request(method, path, body=b'{"x": 1}', headers=headers)
            r1 = c.getresponse()
            r1.read()
            c.request("GET", "/api/me")
            r2 = c.getresponse()
            r2.read()
            self.assertEqual(r2.status, 200, (method, path, r1.status))
            c.close()

    def test_an_oversized_or_negative_length_closes_the_connection_instead_of_desyncing(self):
        c = self.conn()
        try:
            c.request("POST", "/api/table/phones", body=b"x" * (3 * 1024 * 1024), headers=self.h)
            r = c.getresponse()
            r.read()
            self.assertEqual(r.status, 400)
            self.assertEqual((r.getheader("Connection") or "").lower(), "close")
        except ConnectionError:
            pass                                                  # the server hung up while the client was still sending: also fine
        finally:
            c.close()
        c = self.conn()
        c.putrequest("POST", "/exec")
        c.putheader("Content-Length", "-1")
        c.endheaders()
        r = c.getresponse()                                       # returns at once, does not wait for the peer to hang up
        r.read()
        self.assertEqual(r.status, 400)
        c.close()

    def test_the_login_lockout_counts_the_real_client_behind_a_proxy(self):
        app = App(self.app.engine, "pw", "s")
        # five wrong tries from one visitor must not lock out another one (the proxy shows both as 127.0.0.1)
        for _ in range(5):
            app.check_password("203.0.113.7", "bad")
        self.assertIsNone(app.check_password("203.0.113.7", "pw"))
        self.assertTrue(app.check_password("198.51.100.9", "pw"))

        class FakeHandler:
            client_address = ("127.0.0.1", 1234)
            headers = {"X-Forwarded-For": "6.6.6.6, 203.0.113.7"}
        from dashboard.server import Handler
        self.assertEqual(Handler._client_ip(FakeHandler), "203.0.113.7")                 # the proxy's own entry, not the forged one
        FakeHandler.client_address = ("192.0.2.5", 1)
        self.assertEqual(Handler._client_ip(FakeHandler), "192.0.2.5")                   # not a proxy: the header is ignored

    def test_wrong_password_types_never_crash(self):
        app = App(self.app.engine, "pw", "s")
        for bad in (None, 12345, ["pw"], {"a": 1}, b"pw"):
            self.assertFalse(app.check_password("1.2.3.4", bad))

    def test_the_browser_never_gets_a_proxy_login_and_the_masked_text_does_not_overwrite_it(self):
        c = self.conn()
        c.request("GET", "/api/table/phones", headers=self.h)
        rows = json.loads(c.getresponse().read())["rows"]
        px = [r for r in rows if r["label"] == "PX"][0]
        self.assertEqual(px["proxy"], "http://***@10.0.0.1:8080")
        c = self.conn()
        c.request("PUT", f"/api/table/phones/{px['id']}", body=json.dumps({"proxy": px["proxy"], "engage_note": "x"}), headers=self.h)
        c.getresponse().read()
        self.assertEqual(self.app.engine.s.one("SELECT proxy FROM phones WHERE label='PX'")["proxy"], "http://user:pw@10.0.0.1:8080")

    def test_a_negative_or_huge_limit_is_clamped(self):
        c = self.conn()
        self.app.engine.s.run("INSERT INTO reports(timestamp,message) VALUES('2026-01-01','a')")
        self.app.engine.s.run("INSERT INTO reports(timestamp,message) VALUES('2026-01-02','b')")
        c.request("GET", "/api/log/reports?limit=-1", headers=self.h)
        self.assertEqual(len(json.loads(c.getresponse().read())["rows"]), 1)

    def test_other_verbs_get_a_clean_405(self):
        for verb in ("PATCH", "OPTIONS"):
            c = self.conn()
            c.request(verb, "/api/overview", headers=self.h)
            r = c.getresponse()
            self.assertEqual((r.status, json.loads(r.read())["error"]), (405, "method_not_allowed"))

    def test_a_bad_time_zone_is_refused_when_saved(self):
        c = self.conn()
        c.request("PUT", "/api/settings", body=json.dumps({"timezone": "Mars/Olympus"}), headers=self.h)
        self.assertFalse(json.loads(c.getresponse().read())["ok"])
        c = self.conn()
        c.request("PUT", "/api/settings", body=json.dumps({"timezone": "Asia/Dhaka"}), headers=self.h)
        self.assertTrue(json.loads(c.getresponse().read())["ok"])

    def test_readiness_with_labels_that_are_not_a_list_does_not_crash(self):
        c = self.conn()
        c.request("POST", "/api/action/readiness", body=json.dumps({"labels": "P01"}), headers=self.h)
        r = c.getresponse()
        r.read()
        self.assertEqual(r.status, 200)


class TestEngineHardening(unittest.TestCase):
    def test_infinite_or_huge_numbers_become_a_row_problem_not_a_crash(self):
        for bad in ("inf", "nan", "1e999", "-1e999"):
            with self.assertRaises(ValueError):
                fill_template('{"seconds":{duration}}', "", bad)
        eng = make_engine()
        add_phones(eng, 1)
        eng.s.add_row("routine", {"enabled": True, "phone": "P01", "task": "Wait", "duration_s": "1e999"})
        eng.s.add_row("routine", {"enabled": True, "phone": "P01", "task": "Wait", "duration_s": "5"})
        res = eng.enqueue(batch="2026-12-14")
        self.assertEqual(res["enqueued"], 1)                                      # the good row still ran
        self.assertEqual(len(res["problems"]), 1)

    def test_two_queue_requests_at_once_queue_once(self):
        eng = make_engine()
        add_phones(eng, 2)
        eng.s.add_row("manual", {"queue": True, "phone": "Watch 1", "task": "Wait", "duration_s": "5"})
        results = []
        barrier = threading.Barrier(2)

        def go():
            barrier.wait()
            results.append(eng.queue_manual())
        ts = [threading.Thread(target=go) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(bool(r.get("ok")) for r in results), [False, True])        # the second finds nothing left ticked
        self.assertEqual(eng.s.query("SELECT COUNT(*) AS n FROM tasks")[0]["n"], 2)

    def test_a_draft_never_overwrites_a_row_edited_while_gemini_was_thinking(self):
        box = {}

        def http(method, url, headers, body, timeout):
            if "generativelanguage" in url:                                       # the user clears the row during the call
                box["eng"].s.update_row("videos", box["id"], {"status": "approved", "comment": "My own words about the pricing table."})
                return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(answer(GOOD))}]}}]})
            return 200, json.dumps({"items": []})
        eng = make_engine(env={"DASHBOARD_TZ": "Asia/Dhaka", "GEMINI_API_KEY": "k"}, http=http)
        add_phones(eng, 1)
        rid = eng.s.add_row("videos", {"enabled": True, "phone": "P01", "action": "comment", "video_link": VIDEO})
        box.update(eng=eng, id=rid)
        eng.draft_videos()
        row = eng.s.rows("videos")[0]
        self.assertEqual((row["status"], row["comment"]), ("approved", "My own words about the pricing table."))

    def test_a_busy_draft_run_says_so(self):
        eng = make_engine()
        eng.draft_lock.acquire()
        try:
            self.assertTrue(eng.draft_videos().get("busy"))
        finally:
            eng.draft_lock.release()

    def test_changing_the_video_of_a_drafted_row_drops_the_old_draft(self):
        eng = make_engine()
        add_phones(eng, 1)
        rid = eng.s.add_row("videos", {"enabled": True, "phone": "P01", "action": "comment", "video_link": VIDEO, "comment": GOOD[0],
                                       "status": "review_ready", "summary": "s", "evidence": "e", "note": "Check the evidence"})
        eng.update_video(rid, {"video_link": VIDEO2})
        r = eng.s.rows("videos")[0]
        self.assertEqual((r["status"], r["comment"], r["summary"], r["video_link"]), ("", "", "", VIDEO2))
        own = eng.s.add_row("videos", {"enabled": True, "phone": "P01", "action": "comment", "video_link": VIDEO, "comment": GOOD[1],
                                       "status": "approved", "note": "your own comment"})
        eng.update_video(own, {"video_link": VIDEO2})
        r = [x for x in eng.s.rows("videos") if x["id"] == own][0]
        self.assertEqual((r["status"], r["comment"]), ("", GOOD[1]))                       # your own text stays, the status resets
        same = eng.s.add_row("videos", {"enabled": True, "phone": "P01", "action": "comment", "video_link": VIDEO, "comment": GOOD[2],
                                        "status": "approved"})
        eng.update_video(same, {"note": "just a note"})
        self.assertEqual([x for x in eng.s.rows("videos") if x["id"] == same][0]["status"], "approved")

    def test_the_importer_accepts_the_phone_group_header(self):
        from dashboard import importer
        eng = make_engine()
        importer.import_editable(eng.s, {"routine": [{"enabled": "TRUE", "phone group": "Watch 1", "task": "Wait", "duration_s": "5"}]})
        self.assertEqual(eng.s.rows("routine")[0]["phone"], "Watch 1")

    def test_a_failed_import_leaves_the_old_table_untouched(self):
        eng = make_engine()
        eng.s.add_row("routine", {"enabled": True, "phone": "keep", "task": "Wait"})
        with mock.patch.object(eng.s, "add_row", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError):
                eng.s.replace_rows("routine", [{"phone": "new"}])
        self.assertEqual([r["phone"] for r in eng.s.rows("routine")], ["keep"])


class TestInsertAndSwap(unittest.TestCase):
    def test_a_row_can_be_inserted_after_another_and_two_rows_swap_in_one_step(self):
        eng = make_engine()
        s = eng.s
        s.replace_rows("playbooks", [{"playbook": "A", "task": "Open YouTube"}, {"task": "Take screenshot"}, {"task": "Close YouTube"}])
        ids = [r["id"] for r in s.rows("playbooks")]
        new = s.add_row("playbooks", {"task": "Wait", "duration_s": "5"}, after=ids[0])
        self.assertEqual([r["task"] for r in s.rows("playbooks")], ["Open YouTube", "Wait", "Take screenshot", "Close YouTube"])
        self.assertEqual([r["id"] for r in s.rows("playbooks")][1], new)
        self.assertTrue(s.swap_fields("playbooks", ids[1], ids[2], ["task", "value", "duration_s", "note"]))
        self.assertEqual([r["task"] for r in s.rows("playbooks")], ["Open YouTube", "Wait", "Close YouTube", "Take screenshot"])
        self.assertEqual(s.rows("playbooks")[0]["playbook"], "A")                                 # the playbook name stays on the head row
        self.assertFalse(s.swap_fields("playbooks", ids[0], 99999, ["task"]))

    def test_proxy_logins_are_masked_in_both_common_formats(self):
        from dashboard.server import mask_proxy
        self.assertEqual(mask_proxy("http://user:pw@1.2.3.4:80"), "http://***@1.2.3.4:80")
        self.assertEqual(mask_proxy("user:pw@1.2.3.4:80"), "***@1.2.3.4:80")
        self.assertEqual(mask_proxy("1.2.3.4:80:user:pw"), "1.2.3.4:80:***:***")
        self.assertEqual(mask_proxy("1.2.3.4:80"), "1.2.3.4:80")
        self.assertEqual(mask_proxy(""), "")


class TestAddedSheetTabs(unittest.TestCase):
    """Coverage for all 6 additional Google Sheet tabs: Personas, Feed, Trials, Warmup, Handoff, and QA targets."""

    def test_personas_slot_resolution_and_active_sync_on_report(self):
        eng = make_engine()
        add_phones(eng, 2)
        eng.s.add_row("personas", {"created": True, "active_on_phone": True, "phone": "P01", "slot": "Slot 1 - Main",
                                   "channel_name": "Alex River", "handle": "@AlexRiver-main",
                                   "warmup_keywords": "matcha, cozy vlog"})
        eng.s.add_row("personas", {"created": True, "active_on_phone": False, "phone": "P01", "slot": "Slot 2 - Business",
                                   "channel_name": "Jamie Brook", "handle": "@jamiebrook_biz",
                                   "warmup_keywords": "dtc marketing, saas"})
        eng.s.add_row("personas", {"created": False, "active_on_phone": False, "phone": "P02", "slot": "Slot 2 - Business",
                                   "channel_name": "Pending Biz", "handle": "@pending_biz"})

        eng.s.replace_rows("routine", [
            {"enabled": True, "phone": "P01", "task": "Wait", "duration_s": "5", "account": "Slot 2 - Business"},
            {"enabled": True, "phone": "P02", "task": "Wait", "duration_s": "5", "account": "Slot 2 - Business"},
        ])
        res = eng.enqueue(batch="2026-12-14")
        self.assertEqual(res["enqueued"], 1)
        self.assertEqual(len(res["problems"]), 1)
        self.assertIn("not marked created for P02", res["problems"][0])
        t = eng.s.one("SELECT * FROM tasks WHERE phone='P01'")
        self.assertEqual(t["account"], "Jamie Brook")
        self.assertEqual(json.loads(t["params"])["account"], "Jamie Brook")

        # Reporting active_account flips active_on_phone to Jamie Brook
        eng.handle_runner({"action": "report", "task_id": t["task_id"], "status": "success", "task_action": "sleep",
                           "output": {"active_account": "@jamiebrook_biz"}})
        active = {r["channel_name"]: r["active_on_phone"] for r in eng.s.rows("personas") if r["phone"] == "P01"}
        self.assertEqual(active, {"Alex River": False, "Jamie Brook": True})
        self.assertEqual(eng.overview()["phones"][0]["persona"], "Jamie Brook (@jamiebrook_biz)")
        self.assertEqual(eng.personas_summary()["created"], 2)

    def test_feed_randomised_plan_is_deterministic_and_uses_randomize_plan_setting(self):
        eng = make_engine()
        add_phones(eng, 2)
        for lab in ("P01", "P02"):
            eng.s.run("UPDATE phones SET engage_ready=1 WHERE label=?", (lab,))
        eng.s.add_row("feed", {"enabled": True, "phone": "", "video_link": VIDEO, "note": "pool 1"})
        eng.s.add_row("feed", {"enabled": True, "phone": "Watch 1", "video_link": VIDEO2, "note": "pool 2"})
        eng.s.set_setting("run_probability_pct", "100")
        eng.s.set_setting("sessions_min", "1")
        eng.s.set_setting("sessions_max", "1")
        eng.s.set_setting("videos_min", "1")
        eng.s.set_setting("videos_max", "2")
        eng.s.set_setting("search_terms", "crm walkthrough,revops")

        p1 = eng.plan_feed(batch="2026-12-14")
        p2 = eng.plan_feed(batch="2026-12-14")
        self.assertEqual(p1["rows"], p2["rows"])
        self.assertTrue(any(r["task"] == "Watch YouTube video" for r in p1["rows"]))

        eng.s.set_setting("randomize_plan", "TRUE")
        res = eng.enqueue(batch="2026-12-14")
        self.assertGreater(res["enqueued"], 2)

    def test_trials_queue_report_and_password_masking(self):
        import http.client
        eng = make_engine()
        add_phones(eng, 1)
        tid = eng.s.add_row("trials", {
            "enabled": True, "phone": "P01", "app": "Zoho CRM", "offer_url": "https://example.com/trial",
            "account_email": "qa@example.com", "password": "SuperSecretPassword!", "success_text": "Welcome",
            "expires_in_days": "14",
        })
        q = eng.queue_trials(force=True)
        self.assertTrue(q["ok"], q)
        task = eng.s.one("SELECT * FROM tasks WHERE task='Claim trial'")
        self.assertIsNotNone(task)
        steps = json.loads(task["params"])["steps"]
        self.assertTrue(any(s.get("action") == "assert-text" and s.get("text") == "Welcome" for s in steps))

        eng.handle_runner({"action": "report", "task_id": task["task_id"], "status": "success",
                           "task_action": "flow", "message": "verified", "output": "shot_1.png"})
        tr = eng.s.rows("trials")[0]
        self.assertEqual((tr["status"], tr["claimed_at"], tr["expires_at"]), ("active", "2026-12-14", "2026-12-28"))

        # Verify HTTP server masks trials.password and preserves it when *** comes back
        app = App(eng, "pw", "sec")
        srv = make_server(app, "127.0.0.1", 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("POST", "/api/login", body=json.dumps({"password": "pw"}), headers={"X-Requested-With": "geelark"})
            cookie = (c.getresponse().getheader("Set-Cookie") or "").split(";")[0]
            c.close()
            h = {"X-Requested-With": "geelark", "Cookie": cookie, "Content-Type": "application/json"}
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/api/table/trials", headers=h)
            got = json.loads(c.getresponse().read())["rows"][0]
            c.close()
            self.assertEqual(got["password"], "***")
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("PUT", f"/api/table/trials/{tid}", body=json.dumps({"password": "***", "note": "updated"}), headers=h)
            c.getresponse().read()
            c.close()
            self.assertEqual(eng.s.one("SELECT password FROM trials WHERE id=?", (tid,))["password"], "SuperSecretPassword!")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_warmup_sync_start_refresh_and_cancel(self):
        calls = []

        def fake_http(method, url, headers, body, timeout):
            calls.append((url, json.loads(body or "{}")))
            if url.endswith("/youTubeActiveAccount"):
                return 200, json.dumps({"code": 0, "data": {"taskId": "rpa-9001"}})
            if url.endswith("/task/query"):
                return 200, json.dumps({"code": 0, "data": {"items": [{"id": "rpa-9001", "status": 3, "cost": 420}]}})
            if url.endswith("/phone/status"):
                return 200, json.dumps({"code": 0, "data": {"successDetails": [{"id": "64211", "status": 2}]}})
            if url.endswith("/task/detail"):
                return 200, json.dumps({"code": 0, "data": {"resultImages": ["https://img.example/1.jpg", "https://img.example/2.jpg"]}})
            return 200, json.dumps({"code": 0, "data": {}})

        eng = make_engine(env={"DASHBOARD_TZ": "Asia/Dhaka", "GEELARK_API_TOKEN": "gl-tok"}, http=fake_http)
        add_phones(eng, 1)
        eng.s.add_row("personas", {"created": True, "active_on_phone": True, "phone": "P01", "slot": "Slot 1 - Main",
                                   "channel_name": "Alex River", "warmup_keywords": "matcha, cozy"})
        sync = eng.warmup_sync_phones()
        self.assertEqual(sync["added"], 1)
        self.assertEqual(eng.s.rows("warmup")[0]["keywords"], "matcha, cozy")

        st = eng.warmup_start({"platform": "YouTube"})
        self.assertEqual((st["ok"], st["scheduled"]), (True, 1))
        self.assertEqual(eng.s.rows("warmup")[0]["task_id"], "rpa-9001")

        ref = eng.warmup_refresh()
        self.assertEqual((ref["ok"], ref["done"]), (True, 1))
        w = eng.s.rows("warmup")[0]
        self.assertEqual((w["status"], w["phone_state"], w["youtube_shot"]), ("Completed", "Shut down", "https://img.example/2.jpg"))
        self.assertEqual(eng.s.one("SELECT status FROM tasks WHERE task_id='rpa-9001'")["status"], "success")

        # Cancel path resets active rows and stops phones
        eng.s.update_row("warmup", w["id"], {"status": "Waiting"})
        canc = eng.warmup_cancel()
        self.assertEqual((canc["ok"], canc["cancelled"]), (True, 1))
        self.assertTrue(any(u.endswith("/phone/stop") for u, _ in calls))

    def test_weekly_qa_rotation_handoff_prep_otp_and_complete(self):
        def fake_http(method, url, headers, body, timeout):
            if url.endswith("/domains"):
                return 200, json.dumps([{"domain": "mail.example", "isActive": True, "isPrivate": False}])
            if url.endswith("/accounts"):
                return 201, json.dumps({"id": "a1"})
            if url.endswith("/token"):
                return 200, json.dumps({"token": "jwt-1"})
            if url.endswith("/messages"):
                return 200, json.dumps([{"id": "m1", "subject": "Your Zoho verification code"}])
            if url.endswith("/messages/m1"):
                return 200, json.dumps({"text": "Your verification code is 482910. Confirm at https://zoho.example/verify?token=abc"})
            if url.endswith("/phone/stop"):
                return 200, json.dumps({"code": 0})
            return 200, "{}"

        eng = make_engine(env={"DASHBOARD_TZ": "Asia/Dhaka", "GEELARK_API_TOKEN": "gl-tok"}, http=fake_http)
        add_phones(eng, 2)
        for lab in ("P01", "P02"):
            eng.s.run("UPDATE phones SET engage_ready=1 WHERE label=?", (lab,))
        eng.s.add_row("personas", {"created": True, "active_on_phone": False, "phone": "P01", "slot": "Slot 2 - Business",
                                   "channel_name": "Jamie Brook", "handle": "@jamiebrook_biz"})
        # Seeded qa_targets (15 Zoho rows) should already exist
        self.assertEqual(len(eng.s.rows("qa_targets")), 15)

        rot = eng.queue_weekly_qa(count=1)
        self.assertEqual((rot["ok"], rot["queued"]), (True, 1))
        hid = rot["items"][0]["handoff_id"]
        hrow = eng.s.rows("handoff")[0]
        self.assertEqual(hrow["phone"], "P01")
        self.assertIn("Jamie Brook", hrow["channel"])

        prep = eng.handoff_prep(hid)
        self.assertTrue(prep["ok"], prep)
        self.assertTrue(prep["temp_email"].endswith("@mail.example"))
        self.assertEqual(prep["queued"], 1)

        otp = eng.handoff_otp(hid)
        self.assertTrue(otp["found"], otp)
        self.assertIn("Code: 482910", otp["otp_or_link"])
        self.assertIn("https://zoho.example/verify?token=abc", otp["otp_or_link"])

        comp = eng.handoff_complete(hid)
        self.assertEqual((comp["ok"], comp["stopped"]), (True, True))
        done_row = eng.s.rows("handoff")[0]
        self.assertTrue(done_row["done"])
        self.assertTrue(bool(done_row["done_at"]))

    def test_importer_accepts_all_new_sheet_tabs(self):
        from dashboard import importer
        eng = make_engine()
        imported = importer.import_editable(eng.s, {
            "Feed": [{"enabled": "TRUE", "phone": "Watch 1", "video_link": VIDEO, "note": "n"}],
            "Trials": [{"enabled": "TRUE", "phone": "P01", "app": "CRM", "offer_url": "https://example.com"}],
            "Warmup": [{"enabled": "TRUE", "phone": "P01", "phone_id": "64211", "videos_or_min": "5", "keywords": "ai"}],
            "Personas": [{"created": "TRUE", "active_on_phone": "TRUE", "phone": "P01", "slot": "Slot 1 - Main", "channel_name": "Olivia"}],
            "Handoff": [{"done": "FALSE", "phone": "P01", "what_to_do": "check link"}],
            "QA targets": [{"enabled": "TRUE", "service": "Zoho CRM", "video_link": VIDEO, "link_num": "#4"}],
        })
        self.assertEqual(imported, {"feed": 1, "trials": 1, "warmup": 1, "personas": 1, "handoff": 1, "qa_targets": 1})

    def test_load_dotenv_reads_dashboard_env_file_cleanly(self):
        import tempfile
        from dashboard.server import load_dotenv
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, ".env")
            with open(p, "w", encoding="utf-8") as f:
                f.write("# comment\nGEELARK_API_TOKEN=test-gl-tok\nexport GEMINI_API_KEY=\"test-gem-key\"\n")
            env = {"EXISTING": "1"}
            load_dotenv(p, env)
            self.assertEqual(env["GEELARK_API_TOKEN"], "test-gl-tok")
            self.assertEqual(env["GEMINI_API_KEY"], "test-gem-key")
            self.assertEqual(env["EXISTING"], "1")
