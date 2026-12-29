"""Быстрые тесты чистых функций офлайн-карты трека (без ffmpeg и аудио)."""
from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from alice_screens.beatmap import (
    BeatMapCache,
    VERSION,
    _beat_alignment,
    _beat_grid,
    _build_beat,
    _classify_states,
    _ensure_section_accents,
    _entry_start,
    _moving_mean,
    _normalize_curve,
    _pct,
    describe_beatmap,
)


def _energetic_fixture(n: int = 750):
    low = [-32.0 + 4.0 * math.sin(i / 7.0) for i in range(n)]
    mid = [-30.0 + 3.0 * math.cos(i / 5.0) for i in range(n)]
    high = [-36.0 + 3.0 * math.sin(i / 4.0) for i in range(n)]
    onset = [0.0] * n
    for i in range(220, 380):
        low[i] += 10.0
        mid[i] += 10.0
        high[i] += 10.0
    for i in range(10, n, 10):
        onset[i] = 8.0 if 220 <= i < 380 else 3.0
    full = [
        10.0 * math.log10(10.0 ** (low[i] / 10.0) + 10.0 ** (mid[i] / 10.0) + 10.0 ** (high[i] / 10.0))
        for i in range(n)
    ]
    return low, mid, high, full, onset


class BeatmapPureTests(unittest.TestCase):
    def test_percentile_and_moving_mean(self):
        self.assertEqual(_pct([], 0.5), 0.0)
        self.assertEqual(_pct([5.0], 0.9), 5.0)
        self.assertEqual(_pct([1.0, 2.0, 3.0, 4.0], 0.5), 3.0)
        self.assertEqual(_moving_mean([1.0, 2.0, 3.0], 1), [1.0, 2.0, 3.0])
        centered = _moving_mean([0.0, 3.0, 0.0], 3)
        self.assertAlmostEqual(centered[1], 1.0)

    def test_normalize_curve_bounds(self):
        out = _normalize_curve([0.0, 10.0, 20.0, 30.0, 40.0], power=1.0, lo_q=0.0, hi_q=1.0)
        self.assertEqual(out[0], 0.0)
        self.assertEqual(out[-1], 1.0)
        self.assertTrue(all(0.0 <= v <= 1.0 for v in out))
        flat = _normalize_curve([5.0] * 10, lo_q=0.2, hi_q=0.95)
        self.assertTrue(all(v == 0.0 for v in flat))

    def test_calm_track_has_only_zero_states(self):
        low, mid, high, full, onset = _energetic_fixture()
        st = _classify_states(low, mid, high, full, onset, {"calm": True})
        self.assertEqual(st, "0" * len(full))

    def test_energetic_track_marks_chorus_and_caps_coverage(self):
        low, mid, high, full, onset = _energetic_fixture()
        st = _classify_states(low, mid, high, full, onset, {"calm": False})
        self.assertEqual(set(st), {"0", "2"})
        active = st.count("2") / len(st)
        self.assertGreater(active, 0.10)
        self.assertLessEqual(active, 0.50)
        # середина трека (самый громкий участок) должна попасть в припев
        self.assertEqual(st[300], "2")

    def test_beat_grid_finds_pulse_phase(self):
        env = [0.0] * 100
        for i in range(3, 100, 10):
            env[i] = 5.0
        grid = _beat_grid(env, 10, 0.5)
        self.assertEqual(grid, (3, 10))
        self.assertEqual(_beat_alignment(3, grid), 1.0)
        self.assertEqual(_beat_alignment(8, grid), 0.3)
        self.assertEqual(_beat_alignment(5, None), 0.5)

    def test_accents_are_sparse_decaying_impulses(self):
        n = 750
        env = [0.0] * n
        for i in range(3, n, 10):
            env[i] = 6.0
        beat = _build_beat(env, n, 10, 0.5)
        self.assertEqual(len(beat), n)
        self.assertLessEqual(max(beat), 1.0)
        self.assertGreaterEqual(min(beat), 0.0)
        peaks = [
            i for i in range(1, n - 1)
            if beat[i] >= 0.15 and beat[i] >= beat[i - 1] and beat[i] > beat[i + 1]
        ]
        self.assertGreater(len(peaks), 0)
        self.assertLessEqual(len(peaks), int(n * 0.04 / 0.95) + 1)
        # соседние акценты не стоят вплотную (не постоянное дрожание)
        gaps = [b - a for a, b in zip(peaks, peaks[1:])]
        self.assertGreaterEqual(min(gaps), 6)

    def test_single_accent_impulse_decays_to_zero(self):
        env = [0.0] * 200
        env[100] = 10.0
        beat = _build_beat(env, 200, 0, 0.0)
        self.assertAlmostEqual(beat[100], 1.0, places=2)
        self.assertEqual(beat[140], 0.0)
        self.assertLess(sum(1 for x in beat if x > 0), 40)

    def test_entry_start_pulls_back_to_real_energy_jump(self):
        n = 400
        full = [-30.0] * 180 + [-6.0] * (n - 180)
        short_full = _moving_mean(full, 7)
        onset = [0.0] * n
        onset[180] = 8.0
        start = _entry_start(short_full, full, onset, a=225, b=350, prev_end=0)
        self.assertLessEqual(start, 182)
        self.assertGreaterEqual(start, 176)
        self.assertEqual(onset[start], 8.0)

    def test_entry_start_prefers_first_sustained_jump(self):
        n = 500
        full = [-30.0] * 170 + [-8.5] * 50 + [-4.0] * (n - 220)
        short_full = _moving_mean(full, 7)
        onset = [0.0] * n
        onset[170] = 6.0
        onset[220] = 8.0
        start = _entry_start(short_full, full, onset, a=230, b=450, prev_end=0)
        self.assertLessEqual(start, 174)
        self.assertGreaterEqual(start, 166)

    def test_section_accent_starts_on_first_strong_onset(self):
        n = 200
        state = "0" * 100 + "2" * 60 + "0" * 40
        onset = [0.0] * n
        onset[100] = 0.0
        onset[104] = 2.0
        onset[112] = 9.0
        beat = _ensure_section_accents([0.0] * n, onset, state)
        self.assertGreaterEqual(beat[104], 0.85)
        self.assertEqual(beat[99], 0.0)
        # второй (более сильный) удар внутри секции не отменяет первый акцент
        self.assertGreaterEqual(beat[104], 0.85)

    def test_describe_beatmap(self):
        low, mid, high, full, onset = _energetic_fixture()
        st = _classify_states(low, mid, high, full, onset, {"calm": False})
        data = {
            "step": 0.04,
            "duration": len(full) * 0.04,
            "state": st,
            "beat": [0.0] * len(full),
            "active": round(st.count("2") / len(st), 3),
            "mood": {"label": "energetic", "energy": 0.83, "intensity": 0.9, "tempo": 120.0},
        }
        text = describe_beatmap(data, Path("song.mp3"))
        self.assertIn("энергичный", text)
        self.assertIn("Активные секции", text)
        self.assertIn("Акцентов", text)

    def test_cache_rejects_old_versions(self):
        with tempfile.TemporaryDirectory() as td:
            cache = BeatMapCache(Path(td))
            cache.put("k", {"version": VERSION, "bass": [0.1, 0.2]})
            self.assertIsNotNone(cache.get("k"))
            cache.put("old", {"version": VERSION - 1, "bass": [0.1, 0.2]})
            self.assertIsNone(cache.get("old"))


if __name__ == "__main__":
    unittest.main()
