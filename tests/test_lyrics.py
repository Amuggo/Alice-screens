"""Тесты очистки текстов песен (без сети)."""
from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from alice_screens.lyrics import (
    fetch_lyrics,
    has_lyrics_text,
    parse_lrc,
    sanitize_synced,
)
from alice_screens.ymusic import fetch_yandex_lyrics


class LyricsPureTests(unittest.TestCase):
    def test_placeholder_is_not_lyrics(self):
        for text in ("...", "…", " . . . ", "♪", "[00:00.00]", "[00:00.00] ..."):
            self.assertFalse(has_lyrics_text(text), text)
        for text in ("Привет", "Hello", "О", "[00:01.00] строка"):
            self.assertTrue(has_lyrics_text(text), text)

    def test_sanitize_keeps_timestamps_and_clears_placeholder(self):
        parsed = parse_lrc("[00:00.00] ...\n[00:05.50] Реальная строка\n")
        cleaned = sanitize_synced(parsed)
        self.assertEqual(cleaned, [[0.0, ""], [5.5, "Реальная строка"]])


class LyricsFetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_yandex_placeholder_falls_back_to_none(self):
        track = {"title": "Song", "durationMs": 240000, "artists": [{"name": "Artist"}]}

        async def fake_download(_session, _token, _tid, fmt):
            return "[00:00.00] ...\n" if fmt == "LRC" else "...\r\n"

        with patch("alice_screens.ymusic.get_track", AsyncMock(return_value=track)), \
                patch("alice_screens.ymusic.download_lyrics", side_effect=fake_download):
            data = await fetch_yandex_lyrics(object(), "token", "Artist", "Song", 240.0, "123")
        self.assertIsNone(data)

    async def test_yandex_mixed_placeholder_is_sanitized(self):
        track = {"title": "Song", "durationMs": 240000, "artists": [{"name": "Artist"}]}

        async def fake_download(_session, _token, _tid, fmt):
            return "[00:00.00] ...\n[00:05.50] Реальная строка\n"

        with patch("alice_screens.ymusic.get_track", AsyncMock(return_value=track)), \
                patch("alice_screens.ymusic.download_lyrics", side_effect=fake_download):
            data = await fetch_yandex_lyrics(object(), "token", "Artist", "Song", 240.0, "123")
        self.assertIsNotNone(data)
        self.assertEqual(data["synced"], [[0.0, ""], [5.5, "Реальная строка"]])
        self.assertEqual(data["plain"], "Реальная строка")

    async def test_lrclib_placeholder_is_rejected(self):
        rec = {
            "syncedLyrics": "[00:00.00] ...\n",
            "plainLyrics": "...",
            "instrumental": False,
            "duration": 240,
        }
        with patch("alice_screens.lyrics.lrclib_get", AsyncMock(return_value=rec)):
            data = await fetch_lyrics(object(), "Artist", "Song", 240.0)
        self.assertIsNone(data)


if __name__ == "__main__":
    unittest.main()
