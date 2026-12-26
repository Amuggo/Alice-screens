"""Центральное состояние: что играет сейчас, тексты песен, рассылка событий подписчикам."""
from __future__ import annotations

import asyncio
import logging

from .demo import demo_lyrics
from .lyrics import fetch_lyrics
from .state import empty_state
from .ymusic import fetch_yandex_lyrics

log = logging.getLogger("alice-screens.hub")


class Hub:
    def __init__(self, lyrics_enabled: bool = True, demo: bool = False,
                 ymusic_token: str = "", lyrics_source: str = "auto"):
        self.state = empty_state()
        self.station = None
        self.session = None
        self.demo = demo
        self.lyrics_enabled = lyrics_enabled
        self.ymusic_token = ymusic_token      # music token: им же ходим за текстами в Яндекс Музыку
        self.lyrics_source = lyrics_source    # auto | yandex | lrclib
        self.lyrics_cache: dict = {}
        self.lyrics_msg: dict = {"type": "lyrics", "key": "", "status": "none"}
        self.listeners: list = []  # async-функции, принимающие сообщение-словарь
        self._lyrics_task = None

    async def emit(self, msg: dict) -> None:
        for cb in list(self.listeners):
            try:
                await cb(msg)
            except Exception:
                log.exception("Ошибка подписчика")

    async def update(self, **patch) -> None:
        new = {**self.state, **patch}
        if new == self.state:
            return
        self.state = new
        await self.emit({"type": "state", "state": new})
        if new.get("key", "") != self.lyrics_msg["key"]:
            await self._on_track_change(new)

    async def command(self, cmd: dict) -> bool:
        """False, если колонки нет или она не подключена (команда не ушла)."""
        if not self.station:
            return False
        return await self.station.command(cmd) is not False

    # ---- тексты песен ----
    async def _set_lyrics(self, data: dict) -> None:
        self.lyrics_msg = {"type": "lyrics", **data}
        await self.emit(self.lyrics_msg)

    async def _on_track_change(self, st: dict) -> None:
        if self._lyrics_task:
            self._lyrics_task.cancel()
            self._lyrics_task = None
        key = st["key"]
        if not key or not self.lyrics_enabled:
            return await self._set_lyrics({"key": key, "status": "none"})
        if key in self.lyrics_cache:
            cached = self.lyrics_cache[key]
            return await self._set_lyrics({"key": key, "status": "ok" if cached else "none", **cached})
        await self._set_lyrics({"key": key, "status": "loading"})
        self._lyrics_task = asyncio.create_task(self._load_lyrics(st))

    async def _find_lyrics(self, st: dict):
        """Яндекс Музыка, затем LRCLIB. Если у Яндекса только обычный текст, ищем синхронизированный в LRCLIB."""
        if self.demo:
            return demo_lyrics(st["title"], st["duration"])
        data = None
        if self.ymusic_token and self.lyrics_source in ("auto", "yandex"):
            try:
                data = await fetch_yandex_lyrics(self.session, self.ymusic_token, st["artist"], st["title"],
                                                 st["duration"], st.get("track_id", ""))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("Яндекс Музыка: текст не получен (%s)", e)
                if self.lyrics_source == "yandex":
                    raise
        if self.lyrics_source == "yandex" or (data and (data.get("synced") or data.get("instrumental"))):
            return data
        try:
            alt = await fetch_lyrics(self.session, st["artist"], st["title"], st["duration"])
        except asyncio.CancelledError:
            raise
        except Exception:
            if data:
                return data
            raise
        return alt if alt and (alt.get("synced") or not data) else data

    async def _load_lyrics(self, st: dict) -> None:
        key = st["key"]
        try:
            data = await self._find_lyrics(st)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("Не удалось получить текст: %s", e)
            return await self._set_lyrics({"key": key, "status": "error"})
        self.lyrics_cache[key] = data or {}
        if len(self.lyrics_cache) > 200:
            self.lyrics_cache.pop(next(iter(self.lyrics_cache)))
        await self._set_lyrics({"key": key, "status": "ok" if data else "none", **(data or {})})

    async def close(self) -> None:
        if self._lyrics_task:
            self._lyrics_task.cancel()
