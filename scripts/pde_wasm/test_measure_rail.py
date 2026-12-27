"""Synthetic traces for the offline RAIL reader; no connection, credentials or GUI."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from measure_rail import KEYS, events, keyboard, measure, p95, phases


class Trial(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.csv = Path(tmp.name) / "case.csv"
        self.csv.write_text(
            "at_ms,changed\n0,0\n750,32\n800,31\n12750,32\n13500,0\n", encoding="utf-8"
        )
        self.info = {
            "active": True,
            "sample_rc": 0,
            "pid": 8,
            "model": "fixture",
            "window": [1920, 1080],
            "view": [1600, 850],
        }
        self.write("-info", self.info)
        self.write("", {"active": True, "model": "fixture", "elapsed_s": 14})
        self.write(
            "-swaps",
            {
                "pid": 8,
                "client": [1920, 1080],
                "size": [1600, 850],
                "swaps_ms": [999, 1000, 1025, 13000],
            },
        )
        self.write("-compose", {"pid": 8, "starts_ms": [[], [999.5], [1005], []]})

    def write(self, suffix, data):
        self.csv.with_name("case" + suffix + ".json").write_text(
            json.dumps(data), encoding="utf-8-sig"
        )

    def test_independent_half_open_windows_and_threshold(self):
        result = measure(self.csv)
        self.assertEqual(result["swaps"]["count"], 2)
        self.assertEqual(result["swaps"]["gap_p95_ms"], 25)
        self.assertEqual(result["pixel_changes"]["count"], 1)
        self.assertEqual(result["pixel_changes"]["longest_ms"], 12000)
        self.assertIsNone(result["pixel_changes"]["gap_p95_ms"])
        self.assertEqual(result["keyboard"]["status"], "not_sampled")
        self.assertNotIn("fps", result["pixel_changes"])

    def test_nearest_rank_and_silence(self):
        self.assertEqual(p95(range(1, 21)), 19)
        self.assertEqual(events([], 750)["longest_ms"], 12000)
        result = events([1250, 1350], 750)
        self.assertEqual((result["leading_ms"], result["trailing_ms"]), (500, 11400))
        self.assertEqual(result["min_per_s"], 0)
        self.assertEqual(result["gap_p95_ms"], 100)

    def test_ambiguous_composition_is_not_paired_across_swaps(self):
        result = phases(
            [900, 1000, 1100, 1200, 1300], [[], [], [1020, 1050], [1090], [1230]]
        )
        self.assertEqual((result["pairs"], result["skipped"]), (1, 3))
        self.assertEqual(result["before_compose"]["median_ms"], 30)
        self.assertEqual(result["compose_to_swap"]["p95_ms"], 70)

    def test_inconsistent_or_failed_capture(self):
        for update in (
            {"active": False},
            {"sample_rc": 9},
            {"pid": 9},
            {"window": [0, 0]},
        ):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.write("-info", self.info | update)
                measure(self.csv)

    def test_bad_clock_or_partial_csv(self):
        for data in (
            "",
            "0,0\n750,32",
            "0,0\n0,32\n13000,0",
            "0,0\nnan,32\n13000,0",
            "1000,0\n13000,0",
            "0,0\n13000,-1",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.csv.write_text("at_ms,changed\n" + data, encoding="utf-8")
                measure(self.csv)


class KeyEcho(unittest.TestCase):
    def setUp(self):
        self.rows = [{"at_ms": 1, "issued": 0, "issued_ms": 0, "marker": 12}]
        for i in range(1, KEYS + 1):
            self.rows.append(
                {
                    "at_ms": i * 100 - 1,
                    "issued": i,
                    "issued_ms": i * 100,
                    "marker": 11 + i,
                }
            )
            self.rows.append(
                {
                    "at_ms": i * 100 + 20,
                    "issued": i,
                    "issued_ms": i * 100,
                    "marker": 12 + i,
                }
            )
        self.tabs = {"received": 12 + KEYS, "timings": [[0, 5000]] * (12 + KEYS)}

    def test_cumulative_server_count_and_echo(self):
        result = keyboard(self.rows, self.tabs)
        self.assertEqual(result["count"], KEYS)
        self.assertEqual(result["echo"]["p95_ms"], 20)
        self.assertEqual(result["app_event_to_marker_paint"]["median_ms"], 5)

    def test_bad_marker_stale_count_and_incomplete_echo_do_not_report_latency(self):
        for index, value in ((0, 127), (1, 13), (2, 14), (3, 12)):
            rows = self.rows.copy()
            rows[index] = rows[index] | {"marker": value}
            self.assertNotIn("echo", keyboard(rows, self.tabs))
        self.assertNotIn("echo", keyboard(self.rows[:-1], self.tabs))
        self.assertNotIn("echo", keyboard(self.rows, None))
        self.assertNotIn("echo", keyboard(self.rows, self.tabs | {"received": KEYS}))
