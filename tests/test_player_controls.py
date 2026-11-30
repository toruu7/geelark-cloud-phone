#!/usr/bin/env python3
"""Tests for the player-control test steps (pause-video, play-video, seek-video) and the progress-line probe.

The screen is scripted: each screenshot is a real watch-page fixture with the red progress line drawn to a chosen length, so the
tests show exactly what each step saw and sent. No phone, network or sheet is touched."""

import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT_DIR = os.path.join(ROOT, "scripts")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gl_bulk
import gl_pixels as P

FIX = os.path.join(ROOT, "tests", "fixtures", "pixels")


def base(name):
    with open(os.path.join(FIX, name + ".png"), "rb") as f:
        return P.decode_png(f.read())


class Transport:
    def __init__(self, shots):
        self.shots, self.looks = list(shots), 0

    def screenshot(self, timeout=90):
        data = self.shots[min(self.looks, len(self.shots) - 1)]
        self.looks += 1
        return {"returncode": 0, "stdout": data, "stderr": ""}


class Ctx:
    def __init__(self, shots):
        self.transport = Transport(shots)
        self.cmds, self.doubles = [], []

    def adb(self, args, **kw):
        self.cmds.append([str(a) for a in args])
        return {"returncode": 0, "stdout": "", "stderr": ""}

    def double_tap_normalized(self, x, y):
        self.doubles.append((x, y))
        return {"coords": [x, y]}

    def wait(self, s):
        pass


def png_with(name, fraction):
    """The fixture as an RGB PNG with a thin red progress line under the player, `fraction` of the width long (None = no line)."""
    img = base(name)
    line = (int(img.h * 0.3125) - 1, int(img.h * 0.3125))
    rows = []
    for y in range(img.h):
        row = bytearray()
        for x in range(img.w):
            red = fraction and line[0] <= y <= line[1] and x < int(img.w * fraction)
            row += bytes((255, 0, 0)) if red else bytes(img.px(x, y))
        rows.append(bytes(row))
    return P.encode_png(img.w, img.h, rows)


WATCH = "watch_outline"


class TestProgress(unittest.TestCase):
    def test_the_red_line_length_is_read_and_missing_is_none(self):
        data = png_with(WATCH, 0.4)
        self.assertAlmostEqual(P.progress_fraction(P.decode_png(data)), 0.4, delta=0.02)
        self.assertIsNone(P.progress_fraction(base("ad_panel_3")))


class TestPause(unittest.TestCase):
    def test_pause_sends_the_media_key_and_confirms_the_line_stopped(self):
        ctx = Ctx([png_with(WATCH, None), png_with(WATCH, 0.30), png_with(WATCH, 0.30)])
        res = gl_bulk._r_pause_video(ctx, {})
        self.assertEqual(res["status"], "success", res)
        self.assertEqual(ctx.cmds, [["shell", "input", "keyevent", "127"]])
        self.assertIn("stopped", res["message"])

    def test_pause_fails_when_the_line_keeps_moving(self):
        ctx = Ctx([png_with(WATCH, None), png_with(WATCH, 0.30), png_with(WATCH, 0.36)])
        res = gl_bulk._r_pause_video(ctx, {})
        self.assertEqual(res["status"], "failed")
        self.assertIn("still playing", res["message"])

    def test_pause_sends_nothing_when_an_ad_or_another_screen_is_on_top(self):
        for name in ("ad_panel_3", "offline", "comments_panel"):
            ctx = Ctx([png_with(name, None)])
            res = gl_bulk._r_pause_video(ctx, {})
            self.assertEqual(res["status"], "failed", name)
            self.assertEqual(ctx.cmds, [], name)

    def test_unreadable_screen_sends_nothing(self):
        ctx = Ctx([b"junk"])
        self.assertEqual(gl_bulk._r_pause_video(ctx, {})["status"], "failed")
        self.assertEqual(ctx.cmds, [])


class TestPlay(unittest.TestCase):
    def test_play_confirms_the_line_moves(self):
        ctx = Ctx([png_with(WATCH, None), png_with(WATCH, 0.30), png_with(WATCH, 0.34)])
        res = gl_bulk._r_play_video(ctx, {})
        self.assertEqual(res["status"], "success", res)
        self.assertEqual(ctx.cmds, [["shell", "input", "keyevent", "126"]])

    def test_play_fails_when_the_line_does_not_move(self):
        ctx = Ctx([png_with(WATCH, None), png_with(WATCH, 0.30), png_with(WATCH, 0.30)])
        res = gl_bulk._r_play_video(ctx, {})
        self.assertEqual(res["status"], "failed")


    def test_play_works_on_a_paused_player_with_its_own_sponsored_panel_but_not_on_an_ad(self):
        ctx = Ctx([png_with("ad_panel_3", 0.20), png_with("ad_panel_3", 0.20), png_with("ad_panel_3", 0.24)])
        self.assertEqual(gl_bulk._r_play_video(ctx, {})["status"], "success")      # red progress line = the video's own player
        ctx = Ctx([png_with("ad_panel_3", None)])
        res = gl_bulk._r_play_video(ctx, {})
        self.assertEqual(res["status"], "failed")                                   # no red line: a pre-roll ad, nothing is sent
        self.assertEqual(ctx.cmds, [])


class TestSeek(unittest.TestCase):
    def test_seek_double_taps_once_per_ten_seconds_on_the_right_and_confirms_the_jump(self):
        ctx = Ctx([png_with(WATCH, None), png_with(WATCH, 0.20), png_with(WATCH, 0.35)])
        res = gl_bulk._r_seek_video(ctx, {"seconds": 30})
        self.assertEqual(res["status"], "success", res)
        self.assertEqual(len(ctx.doubles), 3)
        self.assertTrue(all(x > 0.6 for x, _ in ctx.doubles))          # the right side of the player: forward
        self.assertEqual(res["output"]["double_taps"], 3)

    def test_seek_fails_when_the_line_did_not_move(self):
        ctx = Ctx([png_with(WATCH, None), png_with(WATCH, 0.20), png_with(WATCH, 0.20)])
        self.assertEqual(gl_bulk._r_seek_video(ctx, {"seconds": 10})["status"], "failed")

    def test_seek_taps_nothing_when_the_watch_page_is_not_showing(self):
        ctx = Ctx([png_with("ad_panel_3", None)])
        self.assertEqual(gl_bulk._r_seek_video(ctx, {})["status"], "failed")
        self.assertEqual(ctx.doubles, [])

    def test_seconds_are_validated(self):
        gl_bulk._v_seek_video({"seconds": 30})
        for bad in (0, 4, 121, "x"):
            with self.assertRaises(gl_bulk.TaskError):
                gl_bulk._v_seek_video({"seconds": bad})


class TestRegistered(unittest.TestCase):
    def test_actions_exist_and_are_allowed_by_the_sheet_script(self):
        with open(os.path.join(ROOT, "sheets", "apps_script.gs"), encoding="utf-8") as f:
            script = f.read()
        for action in ("pause-video", "play-video", "seek-video"):
            self.assertIn(action, gl_bulk.ACTIONS)
            self.assertIn("'" + action + "'", script)


if __name__ == "__main__":
    unittest.main()
