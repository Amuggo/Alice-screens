"""Реестр экранов: у каждого экрана свои настройки, они переживают перезапуск сервера."""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import time
from pathlib import Path

log = logging.getLogger("alice-screens.displays")

MODES = ("auto", "player", "idle")
VIZ_POSITIONS = ("off", "both", "left", "right", "bottom", "bottom-corners", "ring", "wave", "aurora")
VIZ_ACTIVITY_MIN, VIZ_ACTIVITY_MAX = 0.4, 2.0
VIZ_WIDTH_MIN, VIZ_WIDTH_MAX = 0.5, 2.0
KIND_NAMES = {"phone": "Телефон", "tablet": "Планшет", "desktop": "ПК", "window": "Окно", "widget": "Виджет"}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")
DEFAULTS = {
    "mode": "auto",            # auto: часы, когда нет колонки или трека; player: всегда плеер; idle: всегда часы
    "lyrics": True,            # показывать текст песни, если он найден
    "idle_after_pause": 0,     # секунд паузы до часов (0 = только когда нет трека)
    "viz": "both",             # визуал: off | both | left | right | bottom | bottom-corners | ring | wave | aurora
    "viz_activity": 1.0,       # активность спектрограммы: чувствительность и амплитуда (0.4..2.0)
    "viz_width": 1.0,          # широта спектрограммы: размах визуализации (0.5..2.0)
    "hype": False,             # усиленное отображение басов на басовых треках
    "smart": False,            # умный режим: сам определяет, когда басы, когда припев, а когда нет
    "clock": {"seconds": False, "h24": True, "date": True},
}


def valid_id(value: str) -> bool:
    return bool(ID_RE.match(value or ""))


def clean_settings(patch: dict) -> dict:
    """Оставляет только разрешённые поля нужных типов (всё остальное молча отбрасывается)."""
    out: dict = {}
    if not isinstance(patch, dict):
        return out
    if patch.get("mode") in MODES:
        out["mode"] = patch["mode"]
    if isinstance(patch.get("lyrics"), bool):
        out["lyrics"] = patch["lyrics"]
    if patch.get("viz") in VIZ_POSITIONS:
        out["viz"] = patch["viz"]
    if isinstance(patch.get("hype"), bool):
        out["hype"] = patch["hype"]
    if isinstance(patch.get("smart"), bool):
        out["smart"] = patch["smart"]
    v = patch.get("viz_activity")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        out["viz_activity"] = round(max(VIZ_ACTIVITY_MIN, min(VIZ_ACTIVITY_MAX, float(v))), 2)
    v = patch.get("viz_width")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        out["viz_width"] = round(max(VIZ_WIDTH_MIN, min(VIZ_WIDTH_MAX, float(v))), 2)
    v = patch.get("idle_after_pause")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        out["idle_after_pause"] = max(0, min(3600, int(v)))
    c = patch.get("clock")
    if isinstance(c, dict):
        cc = {k: c[k] for k in ("seconds", "h24", "date") if isinstance(c.get(k), bool)}
        if cc:
            out["clock"] = cc
    return out


class DisplayRegistry:
    def __init__(self, path: Path | None = None, defaults: dict | None = None,
                 force_hype: bool = False, force_smart: bool = False):
        self.path = path
        self.items: dict[str, dict] = {}
        self.conns: dict[str, int] = {}
        self.defaults = copy.deepcopy(DEFAULTS)
        if defaults:
            clean = clean_settings(defaults)
            clock = clean.pop("clock", {})
            self.defaults.update(clean)
            self.defaults["clock"].update(clock)
        self.force_hype = force_hype
        self.force_smart = force_smart
        if force_hype:
            self.defaults["hype"] = True
        if force_smart:
            self.defaults["smart"] = True
        self._load()

    # ---- хранение ----
    def _load(self) -> None:
        if not self.path or not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for did, d in raw.items():
                if not valid_id(did) or not isinstance(d, dict):
                    continue
                settings = copy.deepcopy(self.defaults)
                saved = clean_settings(d.get("settings", {}))
                clock = saved.pop("clock", {})
                settings.update(saved)
                settings["clock"].update(clock)
                if self.force_hype:
                    settings["hype"] = True
                if self.force_smart:
                    settings["smart"] = True
                self.items[did] = {
                    "id": did,
                    "name": str(d.get("name") or did)[:40],
                    "kind": d.get("kind") if d.get("kind") in KIND_NAMES else "desktop",
                    "screen": str(d.get("screen", ""))[:20],
                    "last_seen": int(d.get("last_seen", 0)),
                    "settings": settings,
                }
        except (OSError, ValueError, AttributeError) as e:
            log.warning("Не удалось прочитать %s: %s (начинаем с чистого листа)", self.path, e)

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("Не удалось сохранить %s: %s", self.path, e)

    # ---- подключения ----
    def hello(self, did: str, kind: str = "desktop", screen: str = "") -> dict:
        kind = kind if kind in KIND_NAMES else "desktop"
        d = self.items.get(did)
        if d is None:
            n = sum(1 for x in self.items.values() if x["kind"] == kind) + 1
            d = {"id": did, "name": f"{KIND_NAMES[kind]} {n}", "kind": kind, "screen": "",
                 "last_seen": 0, "settings": copy.deepcopy(self.defaults)}
            self.items[did] = d
        d["kind"], d["screen"], d["last_seen"] = kind, screen[:20], int(time.time())
        self.conns[did] = self.conns.get(did, 0) + 1
        self._save()
        return self.view(did)

    def set_screen(self, did: str, screen: str) -> bool:
        """Обновляет размер окна (например, окно приложения развернули на весь экран)."""
        d = self.items.get(did)
        screen = (screen or "")[:20]
        if not d or d["screen"] == screen:
            return False
        d["screen"] = screen
        self._save()
        return True

    def bye(self, did: str) -> None:
        if did in self.conns:
            self.conns[did] = max(0, self.conns[did] - 1)
        if did in self.items:
            self.items[did]["last_seen"] = int(time.time())
            self._save()

    # ---- изменения ----
    def update(self, did: str, patch: dict) -> bool:
        """Применяет настройки и/или новое имя. Возвращает True, если что-то изменилось."""
        d = self.items.get(did)
        if d is None:
            return False
        changed = False
        name = patch.get("name")
        if isinstance(name, str) and name.strip() and name.strip()[:40] != d["name"]:
            d["name"], changed = name.strip()[:40], True
        clean = clean_settings(patch)
        clock = clean.pop("clock", {})
        for key, value in clean.items():
            if d["settings"].get(key) != value:
                d["settings"][key], changed = value, True
        for key, value in clock.items():
            if d["settings"]["clock"].get(key) != value:
                d["settings"]["clock"][key], changed = value, True
        if changed:
            self._save()
        return changed

    def forget(self, did: str) -> bool:
        """Удаляет запись об экране, если он сейчас не подключён."""
        if did in self.items and not self.conns.get(did):
            del self.items[did]
            self.conns.pop(did, None)
            self._save()
            return True
        return False

    # ---- чтение ----
    def settings(self, did: str) -> dict:
        return copy.deepcopy(self.items[did]["settings"])

    def view(self, did: str) -> dict:
        d = copy.deepcopy(self.items[did])
        d["online"] = self.conns.get(did, 0) > 0
        return d

    def snapshot(self) -> list[dict]:
        return sorted((self.view(i) for i in self.items), key=lambda d: (not d["online"], d["name"].lower()))
