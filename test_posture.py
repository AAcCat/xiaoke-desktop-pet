"""Deterministic checks for reading actions and seated listening / thinking."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from posture import PostureCycle, ReadingAction, ReadingPlayer, StartupPlayer, reading_actions, reading_loop_frames
from sprite_assets import (ReadingReturn, ThinkingEntrance, WEBP, load_motion_frames,
                           load_reading_returns, load_seated_expressions, open_sprite)

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "behaviors.json").read_bytes())


class SeatedOnlyTest(unittest.TestCase):
    def test_legacy_auto_switch_and_reconfigure_stay_seated(self):
        cycle = PostureCycle(0, 6, auto_switch=True)
        self.assertFalse(cycle.auto_switch)
        self.assertEqual(cycle.update(3600, idle=True), "seated")
        cycle.pose = "standing"
        cycle.configure(3600, 6, auto_switch=True)
        self.assertEqual(cycle.pose, "seated")
        self.assertEqual(cycle.update(7200, idle=True), "seated")


class StartupPlayerTest(unittest.TestCase):
    def test_single_play_and_reading_resume(self):
        player = StartupPlayer(ROOT, CONFIG["startup_enter"])
        self.assertEqual((len(player.frames), player.fps, player.duration), (89, 20, 4.45))
        for i in range(89):
            self.assertEqual(player.frame(10 + i / 20), f"art/startup_enter/startup_{i:04}.webp")
        self.assertIsNone(player.frame(14.45))
        self.assertIsNone(player.frame(30))
        loop = CONFIG["reading_loop"]
        reading = ReadingPlayer({}, loop_frames=reading_loop_frames(ROOT, loop), loop_fps=loop["fps"])
        reading.start_loop(14.45, player.resume)
        self.assertEqual(reading.frame(14.45, reading=True), (False, reading.loop_frames[1]))
        self.assertEqual(reading.frame(14.50, reading=True), (False, reading.loop_frames[2]))

    @unittest.skipUnless(WEBP, "needs WebP sequences")
    def test_transparent_start_and_exact_seam(self):
        player = StartupPlayer(ROOT, CONFIG["startup_enter"])
        idle = reading_loop_frames(ROOT, CONFIG["reading_loop"])
        with open_sprite(ROOT / player.frames[0]) as first:
            self.assertIsNone(first.convert("RGBA").getchannel("A").getbbox())
        with open_sprite(ROOT / player.frames[-1]) as last, open_sprite(ROOT / idle[0]) as target:
            self.assertEqual(last.convert("RGBA").tobytes(), target.convert("RGBA").tobytes())

    @unittest.skipUnless(WEBP, "needs WebP sequences")
    def test_startup_glow_fades_radially(self):
        player = StartupPlayer(ROOT, CONFIG["startup_enter"])
        with open_sprite(ROOT / player.frames[30]) as burst:
            alpha = burst.convert("RGBA").getchannel("A")
        # Axis and 3:4 diagonal samples at the same distance from (246, 246).
        for radius in (100, 200, 240):
            axis = alpha.getpixel((246 - radius, 246))
            diagonal = alpha.getpixel((246 - radius * 4 // 5, 246 - radius * 3 // 5))
            self.assertEqual(axis, diagonal)
        self.assertGreater(alpha.getpixel((46, 246)), 0)
        self.assertEqual(alpha.getpixel((6, 246)), 0)

    def test_missing_or_incomplete_startup(self):
        for settings in ({}, dict(CONFIG["startup_enter"], frame_count=90)):
            player = StartupPlayer(ROOT, settings)
            self.assertEqual(player.duration, 0)
            self.assertIsNone(player.frame(0))
        self.assertFalse(StartupPlayer(ROOT, CONFIG["startup_enter"], webp=False).frames)


@unittest.skipUnless(WEBP, "needs WebP sequences")
class ExpressionReturnTest(unittest.TestCase):
    def setUp(self):
        self.idle = reading_loop_frames(ROOT, CONFIG["reading_loop"])
        speech = CONFIG["motions"]["seated_speaking_closed"]["sequence"]
        self.closed = load_motion_frames(ROOT, speech), speech["fps"]
        self.clips = load_seated_expressions(ROOT, CONFIG)

    def test_fade_tail_is_exactly_the_reading_loop(self):
        self.assertEqual(len(self.clips), 8)
        for mood, clips in self.clips.items():
            frames, _ = clips["reading_fade"]
            for i in range(95, 100):
                with open_sprite(ROOT / frames[i]) as fade, open_sprite(ROOT / self.idle[i]) as idle:
                    self.assertEqual(fade.convert("RGBA").tobytes(), idle.convert("RGBA").tobytes(),
                                     (mood, i))

    def test_incomplete_fade_excludes_only_that_return_and_falls_back(self):
        del self.clips["confused"]["reading_fade"]
        sequences = load_reading_returns(ROOT, CONFIG, self.idle, self.closed, self.clips)
        self.assertEqual(set(sequences), set(CONFIG["expressions"]) - {"confused"})
        player = ReadingReturn(ROOT, sequences)
        self.assertEqual(player.start(0, "confused", None), self.closed[0][0])
        self.assertEqual(player.expression, "neutral")
        self.assertEqual(player.frame(.65, seated=True), self.idle[0])


class ReadingPlayerTest(unittest.TestCase):
    def player(self, delay=12):
        loop, turn = CONFIG["reading_loop"], CONFIG["seated_page_turn"]
        return ReadingPlayer(
            {}, delay=lambda *_: delay,
            loop_frames=range(loop["frame_count"]), loop_fps=loop["fps"],
            actions={"turn": ReadingAction(tuple(range(turn["frame_count"])), turn["fps"],
                                           turn["start_frame"], turn["resume_frame"], turn["weight"])},
        )

    def test_full_turn_and_next_trigger(self):
        for delay, start, interval in [(12, 19.5, 20), (22, 29.5, 30)]:
            with self.subTest(delay=delay):
                player = self.player(delay)
                self.assertEqual(player.frame(0, reading=True), (False, 0))
                self.assertEqual(player.frame(9.5, reading=True), (False, 190))
                self.assertEqual(player.frame(start - .05, reading=True), (False, 189))
                for i in range(32):
                    self.assertEqual(player.frame(start + i / 20, reading=True), (True, i))
                self.assertEqual(player.frame(start + 1.6, reading=True), (False, 22))
                self.assertEqual(player.frame(start + 10, reading=True), (False, 190))
                self.assertEqual(player.frame(start + interval, reading=True), (True, 0))

    def test_skipped_trigger_still_plays_from_zero(self):
        player = self.player()
        player.frame(100, reading=True)
        self.assertEqual(player.frame(119.41, reading=True), (False, 188))
        self.assertEqual(player.frame(119.63, reading=True), (True, 0))
        self.assertEqual(player.frame(121.19, reading=True), (True, 31))
        self.assertEqual(player.frame(121.24, reading=True), (False, 22))

    def test_leave_reading_after_turn(self):
        player = self.player()
        player.frame(0, reading=True)
        player.frame(19.5, reading=True)
        self.assertTrue(player.page_turn_active(21.09))
        self.assertFalse(player.page_turn_active(21.1))
        self.assertEqual(player.frame(21.1, reading=False), (False, None))
        self.assertIsNone(player.action_due)
        self.assertEqual(player.frame(25, reading=True), (False, 0))

    def test_legacy_turn_without_phase_settings(self):
        config = {"reading_loop": CONFIG["reading_loop"],
                  "seated_page_turn": {"directory": "art", "frame_count": 28, "fps": 20}}
        with patch("posture.numbered_frames", return_value=tuple(range(28))):
            actions = reading_actions(ROOT, config)
        player = ReadingPlayer({}, delay=lambda *_: 12, loop_frames=range(200), loop_fps=20, actions=actions)
        player.frame(0, reading=True)
        self.assertEqual(player.frame(20, reading=True), (True, 0))
        self.assertEqual(player.frame(21.4, reading=True), (False, 0))

    def test_action_pool_and_resumption(self):
        actions = reading_actions(ROOT, CONFIG)
        self.assertEqual({k: v.weight for k, v in actions.items()},
                         {"turn": 45, "toe_tap": 18, "drowsy": 18, "daydream": 18})
        for name in ("toe_tap", "drowsy", "daydream"):
            with self.subTest(name=name), patch("posture.choices", side_effect=[[name], ["turn"], [name]]) as pick:
                player = ReadingPlayer({}, delay=lambda *_: 12, loop_frames=range(200), loop_fps=20,
                                       actions=actions)
                player.frame(0, reading=True)
                self.assertEqual(player.frame(19.95, reading=True), (False, 199))
                for i in range(100):
                    self.assertEqual(player.frame(20 + i / 20, reading=True), (True, actions[name].frames[i]))
                self.assertFalse(player.page_turn_active(24))
                self.assertEqual(player.frame(25, reading=True), (False, 100))
                self.assertNotIn(name, pick.call_args.args[0])
                self.assertEqual(player.frame(39.5, reading=True), (True, actions["turn"].frames[0]))
                self.assertEqual(player.frame(41.1, reading=True), (False, 22))
                self.assertNotIn("turn", pick.call_args.args[0])

    def test_interrupt_and_missing_clip(self):
        actions = reading_actions(ROOT, CONFIG)
        player = ReadingPlayer({}, delay=lambda *_: 12, loop_frames=range(200), loop_fps=20,
                               actions={"drowsy": actions["drowsy"]})
        player.frame(0, reading=True)
        player.frame(20.2, reading=True)
        self.assertEqual(player.frame(21, reading=False), (False, None))
        self.assertEqual(player.frame(22, reading=True), (False, 0))
        self.assertEqual(player.action_due, 42)
        with patch("posture.numbered_frames", return_value=()):
            self.assertEqual(reading_actions(ROOT, CONFIG), {})

    def test_one_shot_fade_preserves_idle_schedule_and_can_be_interrupted(self):
        player = self.player()
        fade = ReadingAction(tuple(f"fade-{i}" for i in range(100)), 20, 0, 100, 0)
        player.start_action(11, "reading_fade", fade)
        for i in range(100):
            self.assertEqual(player.frame(11 + i/20, reading=True), (True, fade.frames[i]))
        self.assertEqual(player.frame(16, reading=True), (False, 100))
        self.assertEqual(player.frame(30.5, reading=True), (True, 0))
        player.start_action(34, "reading_fade", fade)
        self.assertEqual(player.frame(34.5, reading=False), (False, None))
        self.assertIsNone(player.active_action)
        self.assertEqual(player.frame(35, reading=True), (False, 0))


@unittest.skipUnless(WEBP, "needs WebP sequences")
class ThinkingEntranceTest(unittest.TestCase):
    def setUp(self):
        self.player = ThinkingEntrance(ROOT, CONFIG["seated_thinking_enter"], (("a", "b"), 20))

    def frame(self, now, motion="thinking", visible=True):
        return self.player.frame(now, motion=motion, user_visible=visible, previous=None)

    def test_fast_reply_skips_fade(self):
        self.assertEqual(self.frame(0), ("listening", "a"))
        self.assertEqual(self.frame(.05), ("listening", "b"))
        self.assertEqual(self.frame(.3, "speaking"), (None, None))
        self.assertEqual(self.frame(5, visible=False)[0], "thinking_enter")

    def test_persistent_input_and_reply_during_fade(self):
        self.frame(0)
        self.assertEqual(self.frame(2.99)[0], "listening")
        self.assertEqual(len(self.player.frames), 8)
        for i, frame in enumerate(self.player.frames):
            self.assertEqual(self.frame(3 + i / 20, "speaking" if i else "thinking"), ("thinking_enter", frame))
        self.assertEqual(self.frame(3.4, "speaking"), ("thinking", None))
        self.assertEqual(self.frame(4.39, "speaking"), ("thinking", None))
        self.assertEqual(self.frame(4.4, "speaking"), (None, None))

    def test_dismissal_timeout_and_standing_reset(self):
        self.frame(0)
        self.assertEqual(self.frame(.8, visible=False)[0], "thinking_enter")
        self.assertEqual(self.frame(.9, "idle"), (None, None))
        self.assertEqual(self.frame(1)[0], "listening")
        self.assertEqual(self.frame(2, None), (None, None))
        self.assertEqual(self.frame(8)[0], "listening")
