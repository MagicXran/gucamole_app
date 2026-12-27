"""Timing gate tests; no browser or application is started."""
import base64
import io
import unittest
from unittest.mock import MagicMock, patch
import peer

from PIL import Image

from peer import (PLAYER_ASSETS, measure_rotation, measure_timestamps, motion_quality, recovery_stats, tab_phases,
                  tab_stats, verify_player, viewport_stats, wgc_tab_phases)


class PlayerPackage(unittest.TestCase):
    def test_programmatic_peer_requires_local_opt_in_too(self):
        from argparse import Namespace
        with self.assertRaisesRegex(ValueError, "local FreeCAD"):
            peer.test_peer(Namespace(mode="freecad"), None)
        peer.check_local_fixture(Namespace(mode="rgb"))
        peer.check_local_fixture(Namespace(mode="freecad", allow_local_freecad=True))

    def test_portal_player_does_not_authorize_local_freecad(self):
        argv = ["peer.py", "unused.exe", "--mode", "freecad", "--portal"]
        for extra in ([], ["--portal-port", "31000"]):
            with self.subTest(extra=extra), patch("sys.argv", argv + extra), \
                    patch("sys.stderr", new_callable=io.StringIO) as stderr, \
                    patch("peer.verify_player") as verify, patch("peer.ThreadingHTTPServer") as server, \
                    patch("peer.sync_playwright") as browser, patch("peer.subprocess.Popen") as launch:
                with self.assertRaises(SystemExit) as error:
                    peer.main()
                self.assertEqual(error.exception.code, 2)
                self.assertIn("local FreeCAD", stderr.getvalue())
                verify.assert_not_called()
                server.assert_not_called()
                browser.assert_not_called()
                launch.assert_not_called()

    @patch("peer.HTTPConnection")
    def test_served_assets_are_required_and_match_the_build(self, connection):
        web = MagicMock()
        web.__truediv__.return_value.read_bytes.return_value = b"tested"
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b"tested"
        response.getheader.side_effect = ["text/html; charset=utf-8", "application/javascript",
                                          "text/javascript", "text/javascript", "text/javascript",
                                          "application/wasm"]
        self.assertEqual(list(verify_player(31000, web)), list(PLAYER_ASSETS))
        self.assertEqual(connection.return_value.close.call_count, 6)
        connection.assert_called_with("127.0.0.1", 31000, timeout=5)
        response.getheader.side_effect = None
        for status, mime, body in ((404, "text/html", b"tested"), (302, "text/html", b"tested"),
                                  (200, "application/json", b"tested"), (200, "text/html", b"tested!")):
            response.status, response.getheader.return_value, response.read.return_value = status, mime, body
            with self.assertRaisesRegex(RuntimeError, "stream.html"):
                verify_player(31000, web)
        self.assertEqual(connection.return_value.close.call_count, 10)


def trace(start, seconds, fps):
    return [[1000 + start * 1000 + i * 1000 / fps, 32] for i in range(seconds * fps)]


class RotationGate(unittest.TestCase):
    def test_full_duration_excludes_warmup_and_tail(self):
        rows = [[999, 32], *trace(0, 1800, 60), [1801000, 32]]
        summary, windows = measure_rotation(rows, 1800)
        self.assertEqual(len(windows), 60)
        self.assertEqual(summary["changes"], 108000)
        self.assertTrue(summary["rotationPass"])

    def test_short_one_frame(self):
        summary, _ = measure_rotation(trace(0, 8, 60)[:-1], 8)
        self.assertFalse(summary["rotationPass"])

    def test_fast_start_cannot_mask_a_slow_window(self):
        summary, _ = measure_rotation(trace(0, 30, 75) + trace(30, 30, 55), 60)
        self.assertGreater(summary["visualFps"], 60)
        self.assertLess(summary["visualGap95"], 20)
        self.assertEqual(summary["failedWindows"], [30])
        self.assertFalse(summary["rotationPass"])

    def test_stall_and_partial_tail(self):
        summary, windows = measure_rotation(trace(0, 30, 70), 38)
        self.assertEqual(windows[-1]["seconds"], 8)
        self.assertIsNone(windows[-1]["gap95"])
        self.assertGreater(summary["trailingMs"], 8000)
        self.assertEqual(summary["longestMs"], summary["trailingMs"])
        self.assertFalse(summary["rotationPass"])

    def test_high_rate_cannot_mask_a_frozen_end_or_start(self):
        for start in (0, 1):
            summary, _ = measure_rotation(trace(start, 7, 80), 8)
            self.assertGreater(summary["visualFps"], 60)
            self.assertLess(summary["visualGap95"], 20)
            self.assertGreaterEqual(summary["longestMs"], 1000)
            self.assertFalse(summary["rotationPass"])

    def test_no_changes_is_a_full_length_freeze(self):
        summary, _ = measure_rotation([], 1800)
        self.assertEqual(summary["longestMs"], 1800000)
        self.assertFalse(summary["rotationPass"])

    def test_duplicate_timestamps(self):
        with self.assertRaises(ValueError):
            measure_rotation([[1001, 32], [1001, 32]], 8)

    def test_fast_swaps_do_not_replace_browser_changes(self):
        swaps = [t for t, _ in trace(0, 30, 70)]
        source, _ = measure_timestamps(swaps, 30)
        browser, _ = measure_rotation(trace(0, 30, 59), 30)
        self.assertTrue(source["rotationPass"])
        self.assertFalse(browser["rotationPass"])


class MotionQuality(unittest.TestCase):
    def setUp(self):
        self.directory = MagicMock()
        self.directory.__truediv__.return_value.read_bytes.return_value = bytes([3, 2, 1, 0]) * (1920 * 1080)
        self.frames = [50, 100, 150, 200]
        self.motion = [(1100 + n*1000, 40) for n in range(4)]
        self.image = Image.new("RGB", (1920, 1080), (1, 2, 3))
        self.samples = [(n, self.png()) for n in self.frames]

    def png(self):
        buf = io.BytesIO()
        self.image.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    def test_whole_frame_including_far_corner(self):
        args = self.motion, self.frames, self.samples, self.directory, 8
        self.assertTrue(motion_quality(*args)[1]["qualityPass"])
        self.image.putpixel((1919, 1079), (1, 2, 6))
        self.samples[-1] = (200, self.png())
        checks, stats = motion_quality(*args)
        self.assertFalse(stats["qualityPass"])
        self.assertEqual(stats["qualityPeak"], 3)
        self.assertEqual(checks[-1]["bbox"], (1919, 1079, 1920, 1080))

    def test_samples_have_to_match_changed_frames_inside_the_window(self):
        for samples in (self.samples[:-1], self.samples[::-1], self.samples + self.samples[-1:]):
            self.assertFalse(motion_quality(self.motion, self.frames, samples, self.directory, 8)[1]["qualityPass"])
        for row in ((1001, 0), (999, 40), (9000, 40)):
            motion = [row, *self.motion[1:]]
            self.assertFalse(motion_quality(motion, self.frames, self.samples, self.directory, 8)[1]["qualityPass"])


class KeyboardTrace(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(frame=i*2, marker=i, changed=40, toPacketMs=25, toSubmitMs=38, latencyMs=45)
                     for i in range(1, 61)]

    def test_requires_all_keys_and_ordered_pictures(self):
        self.assertTrue(tab_stats(self.rows, 60, True)["tabPass"])
        self.assertFalse(tab_stats(self.rows, 59, True)["tabPass"])
        for change in (dict(marker=2), dict(frame=4), dict(toPacketMs=-1), dict(latencyMs=37)):
            self.assertFalse(tab_stats([{**self.rows[0], **change}, *self.rows[1:]], 60, True)["tabPass"])
        self.assertFalse(tab_stats([{**r, "latencyMs": 51} for r in self.rows], 60, True)["tabPass"])

    def test_correlates_the_actual_picture_and_rejects_bad_clock_order(self):
        pictures = {2*i: (15000, 20000) for i in range(1, 61)}
        args = (self.rows, [1000]*60, [[3000, 5000]]*60, pictures)
        self.assertEqual(tab_phases(*args), [[2, 2, 10, 5]]*60)
        pictures[2] = (4000, 6000)
        self.assertEqual(tab_phases(*args), [])
        del pictures[2]
        self.assertEqual(tab_phases(*args), [])

    def test_qpc_age_follows_visible_ids_with_gaps(self):
        epoch = 1797140000000000
        rows, swaps, stats = wgc_tab_phases(
            self.rows[:2], [[epoch, epoch + 1000]] * 2,
            {2: (epoch + 10000, epoch + 11000), 4: (epoch + 15000, epoch + 16000)},
            {2: (40001, 1000), 3: (10, 200), 4: (60000, 2000)}, [epoch + 2000, epoch + 8000])
        self.assertEqual(swaps, [[2, 1, 2.9999], [4, 7, -1]])
        self.assertEqual(stats["tabSwapReversed"], [4])
        self.assertEqual(rows, [[2, 3.9999, 4.0001, 1], [4, 6, 6, 2]])
        self.assertEqual(stats["tabWgcSamples"], 2)
        self.assertEqual(stats["tabWgcReversed"], [])

    def test_missing_duplicate_and_unordered_do_not_shift_alignment(self):
        replies = self.rows[:5] + [dict(marker=6, frame=10)]
        rows, _, stats = wgc_tab_phases(replies, [[0, 0]] * 6, {i: (4000, 5000) for i in [2, 6, 8, 10]},
                                    {2: None, 4: (0, 0), 8: (10000, 200), 10: (10000, 100)})
        self.assertEqual(stats["tabWgcMissing"], [2, 4, 6, 10])
        self.assertEqual([row[0] for row in rows], [8, 10])

    def test_negative_time_is_preserved_and_reported(self):
        rows, _, stats = wgc_tab_phases(self.rows[:2], [[0, 0]] * 2, {2: (1000, 2000), 4: (2000, 3000)},
                                    {2: (12000, 300), 4: (-1000, 100)})
        self.assertEqual(rows, [[2, -0.5, 1.2, 0.3], [4, 2, -0.1, 0.1]])
        self.assertEqual(stats["tabWgcReversed"], [2, 4])


class RecoveryTrace(unittest.TestCase):
    def setUp(self):
        self.frames = list(range(100, 162))
        self.motion = [[i*16 + (300 if i >= 2 else 0), 40] for i in range(62)]
        self.events = [("interrupt", 100, 0), ("reopen", 101, 255), ("resume", 101, 290)]

    def test_uses_changed_pixels_after_the_replaced_reader_resumes(self):
        stats = recovery_stats(self.motion, self.frames, self.events)
        self.assertTrue(stats["recoveryPass"])
        self.assertEqual(stats["changesAfterRecovery"], 60)
        self.assertEqual(stats["recoveredFrame"], 102)
        self.assertEqual(stats["recoveryGapMs"], 316)

    def test_other_pauses_and_partial_recovery_are_not_evidence(self):
        for motion, ids, events in (
                (self.motion[:-1], self.frames[:-1], self.events),
                (self.motion, self.frames, self.events[:-1]),
                (self.motion, self.frames, self.events[::-1]),
                (self.motion, self.frames, self.events[:2] + [("resume", 103, 290)]),
                (self.motion, self.frames, self.events[:2] + [("resume", 101, 875)]),
                (self.motion, [100] * 62, self.events),
                ([[i*17, 40] for i in range(62)], self.frames, self.events)):
            self.assertFalse(recovery_stats(motion, ids, events)["recoveryPass"])


class ViewportTrace(unittest.TestCase):
    def setUp(self):
        self.run_data = dict(draws=6, elapsed_s=0.1, frames=10)
        self.events = dict(swaps_ms=[30, 62, 96], draw_counts=[2, 4, 6], swap_paced=True,
                           actions={"SoGetBoundingBoxAction": 3, "SoBoxSelectionRenderAction": 3},
                           swap_phases_ms=[[2, 0.1, 29.9], [3, 0.2, 30.8]], swap_timeouts=0)

    def test_swaps_are_not_commands_or_traversals(self):
        stats = viewport_stats(self.run_data, self.events, True)
        self.assertEqual(stats["SwapHz"], 30)
        self.assertEqual(stats["TraversalHz"], 60)
        self.assertEqual(stats["DrawsPerSwap"], {"2": 3})
        self.assertEqual(stats["PhaseMeanMs"], [2.5, 0.15, 30.35])
        self.assertEqual(stats["Phase95Ms"], [3, 0.2, 30.8])

    def test_incomplete_or_invalid_data_is_rejected(self):
        for change in (dict(swaps_ms=[]), dict(swaps_ms=[30, 30, 90]), dict(swaps_ms=[1, 2, 101]),
                       dict(draw_counts=[1]), dict(draw_counts=[2, 4, 3]), dict(actions={}),
                       dict(swap_paced=False), dict(swap_phases_ms=[[1, 2]]),
                       dict(swap_phases_ms=[[1, 2, float("nan")]])):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                viewport_stats(self.run_data, {**self.events, **change}, True)

    def test_pending_draw_is_not_counted_as_a_swap(self):
        self.events.update(draw_counts=[2, 4, 4], swap_phases_ms=[], swap_timeouts=1)
        stats = viewport_stats(self.run_data, self.events, True)
        self.assertEqual(stats["DrawsPerSwap"], {"0": 1, "2": 2})
        self.assertEqual(stats["SwapTimeouts"], 1)
        self.assertNotIn("PhaseMeanMs", stats)


if __name__ == "__main__":
    unittest.main()
