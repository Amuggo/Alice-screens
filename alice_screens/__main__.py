"""Точка входа: python -m alice_screens"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web

from . import __version__
from .beatmap import analyze_file, describe_beatmap
from .config import load_config
from .glagol import fetch_devices, print_devices
from .server import lan_urls, make_app


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="alice-screens", description="Экраны для Яндекс Станции в локальной сети")
    p.add_argument("--config", help="путь к config.toml (по умолчанию ./config.toml или ~/.alice-screens/config.toml)")
    p.add_argument("--token", help="OAuth-токен Яндекс Музыки (или переменная YANDEX_TOKEN)")
    p.add_argument("--device-id", help="ID колонки (см. --list)")
    p.add_argument("--platform", help="платформа колонки, например yandexmini_2")
    p.add_argument("--ip", help="IP колонки; если не указан, ищется по mDNS")
    p.add_argument("--host", help="адрес сервера (127.0.0.1: только этот компьютер)")
    p.add_argument("--port", type=int)
    p.add_argument("--control-key", help="ключ доступа к панели управления и REST API")
    p.add_argument("--state-dir", help="папка для сохранённых настроек экранов")
    p.add_argument("--demo", action="store_const", const=True, help="демо без колонки")
    p.add_argument("--no-lyrics", action="store_const", const=True, help="не загружать тексты песен")
    p.add_argument("--lyrics-source", choices=("auto", "yandex", "lrclib"),
                   help="откуда брать тексты: auto (Яндекс Музыка, затем LRCLIB), yandex или lrclib")
    p.add_argument("--adb", action="store_const", const=True, help="открыть плеер на телефонах по USB (ADB)")
    p.add_argument("--adb-serial", help="серийный номер телефона")
    p.add_argument("--adb-stayon", action="store_const", const=True, help="не гасить экран телефона на USB")
    p.add_argument("--window", action="store_const", const=True, help="открыть экран в окне на рабочем столе (Linux)")
    p.add_argument("--fullscreen", action="store_const", const=True, help="окно сразу на весь экран (с --window)")
    p.add_argument("--widget", action="store_const", const=True, help="экран виджетом на рабочем столе: без рамки, в углу главного монитора (Linux)")
    p.add_argument("--widget-size", help="размер виджета, например 520x320 (по умолчанию 480x300)")
    p.add_argument("--widget-pos", help="положение виджета X,Y на главном мониторе (по умолчанию правый нижний угол)")
    p.add_argument("--island", action="store_const", const=True, help="показывать «динамический остров» поверх рабочего стола (Linux)")
    p.add_argument("--hype", action="store_const", const=True, help="усиленное отображение басов (hype) на всех экранах")
    p.add_argument("--smart", action="store_const", const=True, help="умный режим: сам определять басы, припев и паузы на всех экранах")
    p.add_argument("--analyze-track", metavar="FILE", help="проанализировать mp3 и показать настроение, припев и акценты")
    p.add_argument("--list", action="store_true", help="показать колонки аккаунта и выйти")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--version", action="version", version=f"alice-screens {__version__}")
    return p.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.analyze_track:
        path = Path(args.analyze_track).expanduser()
        if not path.is_file():
            sys.exit(f"Файл не найден: {path}")
        data = analyze_file(path)
        if data is None:
            sys.exit("Не удалось проанализировать файл (нужен ffmpeg и аудиодорожка)")
        print(describe_beatmap(data, path))
        return
    overrides = {
        "token": args.token, "device_id": args.device_id, "platform": args.platform, "station_ip": args.ip,
        "host": args.host, "port": args.port, "control_key": args.control_key,
        "state_dir": Path(args.state_dir).expanduser() if args.state_dir else None,
        "demo": args.demo, "lyrics": False if args.no_lyrics else None, "lyrics_source": args.lyrics_source,
        "adb": args.adb, "adb_serial": args.adb_serial, "adb_stay_on": args.adb_stayon,
        "window": args.window, "fullscreen": args.fullscreen, "island": args.island, "widget": args.widget, "widget_size": args.widget_size, "widget_pos": args.widget_pos,
        "hype": args.hype, "smart": args.smart,
    }
    try:
        cfg = load_config(args.config, overrides)
    except (OSError, ValueError) as e:
        sys.exit(f"Ошибка настроек: {e}")

    if args.list:
        if not cfg.token:
            sys.exit("Нужен токен: --token или YANDEX_TOKEN")

        async def _list():
            async with ClientSession(timeout=ClientTimeout(total=15)) as s:
                print_devices(await fetch_devices(s, cfg.token))

        asyncio.run(_list())
        return
    if not cfg.demo and not cfg.token:
        sys.exit("Нужен токен (--token, YANDEX_TOKEN или config.toml). Посмотреть интерфейс без колонки: --demo")

    print(f"Экран:      http://localhost:{cfg.port}/")
    print(f"Управление: http://localhost:{cfg.port}/control" + (f"?key={cfg.control_key}" if cfg.control_key else ""))
    for url in lan_urls(cfg.port):
        print(f"  из сети:  {url}")
    web.run_app(make_app(cfg), host=cfg.host, port=cfg.port, print=None)


if __name__ == "__main__":
    main()
