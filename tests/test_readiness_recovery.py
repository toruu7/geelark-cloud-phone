#!/usr/bin/env python3
"""Tests for the phone readiness check, the one-restart recovery of a stuck YouTube, and the one-row-per-phone report.

Fake ADB, fake sheet and scripted screens; no phone, network or sheet is touched."""

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import gl_bulk
import gl_pixels as P
import gl_sheets
from test_bulk import PatchedCase, FakeAdb, FakeSheet

FIX = os.path.join(ROOT, "tests", "fixtures", "pixels")


def shot(name):
    with open(os.path.join(FIX, name + ".png"), "rb") as f:
        return f.read()


GBOARD = "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME"
PINYIN = "com.android.inputmethod.pinyin/.PinyinIME"


class Transport:
    def __init__(self, data):
        self.data = data

    def screenshot(self, timeout=90):
        return {"returncode": 0, "stdout": self.data, "stderr": ""}


class ReadyCtx:
    """Answers the readiness check's shell commands; `ime` changes after `ime set`."""

    def __init__(self, accounts="1", ime=GBOARD, focus="com.android.chrome/com.google.android.apps.chrome.Main", screen="watch_outline",
                 packages=("com.google.android.youtube", "com.android.chrome", "com.google.android.inputmethod.latin")):
        self.accounts, self.ime, self.focus = accounts, ime, focus
        self.packages = packages
        self.transport = Transport(shot(screen))
        self.cmds = []

    def adb(self, args, **kw):
        cmd = args[1]
        self.cmds.append(cmd)
        if "ime set" in cmd:
            self.ime = GBOARD
        out = ""
        if "pm list packages" in cmd:
            out = "\n".join("package:" + p for p in self.packages)
        elif "grep -c 'type=com.google'" in cmd:
            out = self.accounts
        elif "default_input_method" in cmd:
            out = self.ime
        elif "mCurrentFocus" in cmd:
            out = "mCurrentFocus=Window{1 u0 " + self.focus + "}"
        elif "getprop" in cmd:
            out = "V2020CA"
        return {"returncode": 0, "stdout": out, "stderr": ""}

    def wait(self, s):
        pass


class TestReadyCheck(unittest.TestCase):
    def test_everything_fine_is_ready_and_nothing_is_changed(self):
        ctx = ReadyCtx()
        res = gl_bulk._r_ready_check(ctx, {})
        self.assertEqual(res["status"], "success", res)
        self.assertEqual(res["output"]["google_accounts"], 1)
        self.assertFalse(any("ime set" in c or "ime enable" in c for c in ctx.cmds))     # read-only
        self.assertFalse(any(c.startswith("input") for c in ctx.cmds))                    # nothing tapped or typed

    def test_each_problem_is_named(self):
        cases = [
            (dict(accounts="0"), "no Google account"),
            (dict(ime=PINYIN), "keyboard is not Gboard"),
            (dict(focus="com.android.chrome/org.chromium.chrome.browser.firstrun.FirstRunActivity"), "welcome screen"),
            (dict(screen="offline"), "no internet"),
            (dict(packages=("com.android.chrome", "com.google.android.inputmethod.latin")), "YouTube is not installed"),
        ]
        for kwargs, expected in cases:
            res = gl_bulk._r_ready_check(ReadyCtx(**kwargs), {})
            self.assertEqual(res["status"], "failed", kwargs)
            self.assertIn(expected, res["message"], kwargs)

    def test_an_unreadable_answer_is_not_counted_as_a_problem(self):
        res = gl_bulk._r_ready_check(ReadyCtx(accounts="Permission denied"), {})
        self.assertEqual(res["status"], "success", res)
        self.assertIsNone(res["output"]["google_accounts"])

    def test_fix_keyboard_is_the_only_change_and_only_when_asked(self):
        ctx = ReadyCtx(ime=PINYIN)
        res = gl_bulk._r_ready_check(ctx, {"fix_keyboard": True})
        self.assertEqual(res["status"], "success", res)
        self.assertTrue(res["output"].get("keyboard_fixed"))
        self.assertTrue(any("ime set" in c for c in ctx.cmds))
        plain = ReadyCtx(ime=PINYIN)
        gl_bulk._r_ready_check(plain, {})
        self.assertFalse(any("ime set" in c for c in plain.cmds))

    def test_offline_screen_probe(self):
        self.assertTrue(P.offline_screen(P.decode_png(shot("offline"))))
        for name in ("watch_outline", "ad_panel_3", "description_open", "comments_panel", "signin_prompt"):
            self.assertFalse(P.offline_screen(P.decode_png(shot(name))), name)

    def test_registered_and_allowed_by_the_sheet_script(self):
        self.assertIn("ready-check", gl_bulk.ACTIONS)
        with open(os.path.join(ROOT, "sheets", "apps_script.gs"), encoding="utf-8") as f:
            self.assertIn("'ready-check'", f.read())


def stuck_action(fail_times, message="YouTube is not in the foreground (com.android.launcher3); nothing was tapped"):
    """A test-only action that fails `fail_times` times with a stuck-app message, then succeeds."""
    state = {"calls": 0}

    def run(ctx, p):
        state["calls"] += 1
        if state["calls"] <= fail_times:
            return gl_bulk.fail(message)
        return gl_bulk.ok("did it")
    return {"validate": lambda p: None, "run": run}, state


class TestRecovery(PatchedCase):
    def run_tasks(self, tasks, action):
        fake = FakeAdb(devices=("A",))
        self.use_fake(fake)
        sheet = FakeSheet()
        with mock.patch.dict(gl_bulk.ACTIONS, {"stuck-step": action}):
            res = gl_bulk.run_bulk(tasks=tasks, client=sheet, log_dir=self.tmp.name, retries=0)
        return res, sheet, fake

    def t(self, i, action, **params):
        return {"task_id": f"t{i}", "device": "A", "action": action, "params": params}

    def test_a_stuck_step_restarts_youtube_once_reopens_the_link_and_retries(self):
        action, state = stuck_action(1)
        tasks = [self.t(1, "deep-link", url="https://www.youtube.com/watch?v=u1Yjxw2Wg4Y", package="com.google.android.youtube"),
                 self.t(2, "stuck-step")]
        with mock.patch.object(gl_bulk.Ctx, "wait", lambda self, s: None):
            res, sheet, fake = self.run_tasks(tasks, action)
        self.assertEqual((res["success"], res["failed"]), (2, 0), res)
        self.assertEqual(state["calls"], 2)
        self.assertEqual(len(fake.calls_for("A", "shell", "am", "force-stop")), 1)            # YouTube stopped once
        self.assertEqual(len(fake.calls_for("A", "shell", "am", "start")), 2)                # and the link opened again
        self.assertEqual([r["status"] for r in sheet.reports if r["task_id"] == "t2"], ["success"])   # one result per step
        self.assertTrue(any("restarting it once" in e["message"] for e in sheet.logs))              # the stuck attempt is logged
        self.assertEqual(sheet.phone_reports[0]["recoveries"], 1)
        self.assertEqual(sheet.phone_reports[0]["failed"], 0)

    def test_only_one_restart_per_phone_per_run(self):
        action, state = stuck_action(99)
        tasks = [self.t(1, "stuck-step"), self.t(2, "stuck-step")]
        with mock.patch.object(gl_bulk.Ctx, "wait", lambda self, s: None):
            res, sheet, fake = self.run_tasks(tasks, action)
        self.assertEqual(res["failed"], 2)                    # each step reported once, not once per attempt
        self.assertEqual(len(fake.calls_for("A", "shell", "am", "force-stop")), 1)
        self.assertEqual(state["calls"], 3)                      # task 1 twice (before and after the restart), task 2 once

    def test_other_failures_are_not_restarted(self):
        action, state = stuck_action(99, message="the value is wrong")
        with mock.patch.object(gl_bulk.Ctx, "wait", lambda self, s: None):
            res, sheet, fake = self.run_tasks([self.t(1, "stuck-step")], action)
        self.assertEqual(len(fake.calls_for("A", "shell", "am", "force-stop")), 0)
        self.assertEqual(state["calls"], 1)

    def test_likes_and_comments_are_never_restarted_or_repeated(self):
        action, state = stuck_action(99)
        with mock.patch.object(gl_bulk.Ctx, "wait", lambda self, s: None):
            res, sheet, fake = self.run_tasks([self.t(1, "stuck-step", engage="like")], action)
        self.assertEqual(len(fake.calls_for("A", "shell", "am", "force-stop")), 0)
        self.assertEqual(state["calls"], 1)


class TestPhoneReport(PatchedCase):
    def test_one_row_per_phone_with_counts_ads_and_the_first_problem(self):
        action, _ = stuck_action(0)
        fake = FakeAdb(devices=("A",))
        self.use_fake(fake)
        sheet = FakeSheet()

        def ads(ctx, p):
            return gl_bulk.ok("watch page ready", {"skips": 2, "polls": 5, "waited_s": 61})

        def bad(ctx, p):
            return gl_bulk.fail("the value is wrong")
        tasks = [{"task_id": "t1", "device": "A", "action": "ads-step", "params": {}},
                 {"task_id": "t2", "device": "A", "action": "bad-step", "params": {}},
                 {"task_id": "t3", "device": "A", "action": "key", "params": {"name": "home"}}]
        with mock.patch.dict(gl_bulk.ACTIONS, {"ads-step": {"validate": lambda p: None, "run": ads},
                                               "bad-step": {"validate": lambda p: None, "run": bad}}):
            gl_bulk.run_bulk(tasks=tasks, client=sheet, log_dir=self.tmp.name, retries=0)
        self.assertEqual(len(sheet.phone_reports), 1)
        row = sheet.phone_reports[0]
        self.assertEqual((row["tasks"], row["done"], row["failed"], row["skipped"]), (3, 2, 1, 0))
        self.assertEqual((row["ads_skipped"], row["ads_wait_s"]), (2, 61))
        self.assertIn("the value is wrong", row["first_problem"])
        self.assertEqual(row["device"], "A")

    def test_tally_counts_ads_from_a_description_link_result_too(self):
        stats = gl_bulk._new_stats()
        gl_bulk._tally(stats, {"action": "description-link"}, "success", {"output": {"ads": {"skips": 1, "waited_s": 30}}})
        self.assertEqual((stats["done"], stats["ads_skipped"], stats["ads_wait_s"]), (1, 1, 30))

    def test_reporter_sends_the_phone_report_verb_and_logs_it(self):
        sheet = FakeSheet()
        rep = gl_sheets.Reporter("r1", client=sheet, log_dir=self.use_fake(FakeAdb(devices=("A",))) and self.tmp.name)
        payload = rep.phone_report("cloud:p1", {"tasks": 4, "done": 3, "failed": 1, "problems": ["Watch: boom", "Close: bang"]})
        self.assertEqual(sheet.phone_reports[0]["first_problem"], "Watch: boom")
        self.assertEqual(payload["problems"], "Watch: boom | Close: bang")


if __name__ == "__main__":
    unittest.main()
