"""Настройки: config.toml, переменные окружения и аргументы командной строки.

Приоритет (от высокого к низкому): аргументы CLI, переменная YANDEX_TOKEN (для токена), config.toml, значения по умолчанию.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


LYRICS_SOURCES = ("auto", "yandex", "lrclib")


def default_state_dir() -> Path:
    return Path.home() / ".alice-screens"


@dataclass
class Config:
    # сервер
    host: str = "0.0.0.0"
    port: int = 8080
    control_key: str = ""          # если задан, нужен для панели управления и REST API
    display_controls: bool = True  # можно ли управлять музыкой с самих экранов
    state_dir: Path = field(default_factory=default_state_dir)
    # колонка
    token: str = ""
    device_id: str = ""
    platform: str = ""
    station_ip: str = ""
    # тексты песен
    lyrics: bool = True
    lyrics_source: str = "auto"     # auto: Яндекс Музыка, затем LRCLIB | yandex | lrclib
    # телефоны по USB
    adb: bool = False
    adb_serial: str = ""
    adb_stay_on: bool = False
    # визуализация (значения по умолчанию для новых экранов; у каждого экрана свои настройки)
    viz_activity: float = 1.0     # активность спектрограммы: 0.4..2.0
    viz_width: float = 1.0        # широта спектрограммы: 0.5..2.0
    hype: bool = False            # усиленное отображение басов (то же, что --hype)
    smart: bool = False           # умный режим: сам определяет басы / припев / тишину (то же, что --smart)
    # уведомления на рабочем столе (динамический остров: раскладка и прочее)
    pc_notices: bool = True
    # окна на рабочем столе (Linux): экран в окне и «динамический остров»
    window: bool = False
    fullscreen: bool = False
    island: bool = False
    widget: bool = False            # экран в виде виджета: без рамки, в углу главного монитора
    widget_size: str = "480x300"
    widget_pos: str = ""            # "X,Y" на главном мониторе; пусто: правый нижний угол
    widget_on_top: bool = False     # поверх окон (иначе под ними, как виджет рабочего стола)
    # демо без колонки
    demo: bool = False


def find_config(path: str | None) -> Path | None:
    if path:
        p = Path(path).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"Файл настроек не найден: {p}")
        return p
    for cand in (Path("config.toml"), default_state_dir() / "config.toml"):
        if cand.is_file():
            return cand
    return None


def load_config(path: str | None = None, overrides: dict | None = None) -> Config:
    data: dict = {}
    p = find_config(path)
    if p:
        with p.open("rb") as f:
            data = tomllib.load(f)
    srv, st = data.get("server", {}), data.get("station", {})
    ly, ad = data.get("lyrics", {}), data.get("adb", {})
    dk = data.get("desktop", {})
    vz = data.get("viz", {})
    cfg = Config(
        host=str(srv.get("host", "0.0.0.0")),
        port=int(srv.get("port", 8080)),
        control_key=str(srv.get("control_key", "")),
        display_controls=bool(srv.get("display_controls", True)),
        state_dir=Path(srv["state_dir"]).expanduser() if srv.get("state_dir") else default_state_dir(),
        token=os.environ.get("YANDEX_TOKEN") or str(st.get("token", "")),
        device_id=str(st.get("device_id", "")),
        platform=str(st.get("platform", "")),
        station_ip=str(st.get("ip", "")),
        lyrics=bool(ly.get("enabled", True)),
        lyrics_source=str(ly.get("source", "auto")).lower(),
        adb=bool(ad.get("enabled", False)),
        adb_serial=str(ad.get("serial", "")),
        adb_stay_on=bool(ad.get("stay_on", False)),
        viz_activity=max(0.4, min(2.0, float(vz.get("activity", 1.0)))),
        viz_width=max(0.5, min(2.0, float(vz.get("width", 1.0)))),
        hype=bool(vz.get("hype", False)),
        smart=bool(vz.get("smart", False)),
        pc_notices=bool(dk.get("notices", True)),
        window=bool(dk.get("window", False)),
        fullscreen=bool(dk.get("fullscreen", False)),
        island=bool(dk.get("island", False)),
        widget=bool(dk.get("widget", False)),
        widget_size=str(dk.get("widget_size", "480x300")),
        widget_pos=str(dk.get("widget_pos", "")),
        widget_on_top=bool(dk.get("widget_on_top", False)),
    )
    for key, value in (overrides or {}).items():
        if value is not None:
            setattr(cfg, key, value)
    if cfg.lyrics_source not in LYRICS_SOURCES:
        raise ValueError(f"lyrics.source: ожидается одно из {', '.join(LYRICS_SOURCES)}, указано {cfg.lyrics_source!r}")
    return cfg
