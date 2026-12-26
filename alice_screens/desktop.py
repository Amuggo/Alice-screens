"""Окна на рабочем столе Linux: экран в отдельном окне и «динамический остров».

Окна запускаются как дочерние процессы (alice_screens.window). Закрыли окно с экраном — сервер завершается.
Если GTK/WebKit не установлены, страница открывается в браузере.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import sys

from .config import Config
from .window import EXIT_NO_GTK

log = logging.getLogger("alice-screens.desktop")

BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser")


async def wait_port(port: int, timeout: float = 15) -> bool:
    for _ in range(int(timeout / 0.25)):
        try:
            _, w = await asyncio.open_connection("127.0.0.1", port)
            w.close()
            return True
        except OSError:
            await asyncio.sleep(0.25)
    return False


def open_in_browser(url: str) -> None:
    """Запасной вариант: окно браузера без вкладок и адресной строки, иначе обычная вкладка."""
    for name in BROWSERS:
        if shutil.which(name):
            subprocess.Popen([name, f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
    if shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        log.warning("Не удалось открыть браузер, откройте вручную: %s", url)


async def _spawn(*args: str) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(sys.executable, "-m", "alice_screens.window", *args)


async def run(cfg: Config) -> None:
    base = f"http://127.0.0.1:{cfg.port}/"
    if not await wait_port(cfg.port):
        log.warning("Сервер не ответил, окна не открыты")
        return
    procs: list[asyncio.subprocess.Process] = []
    try:
        island = await _spawn("--island", "--url", base + "island", "--title", "Alice Island") if cfg.island else None
        if island:
            procs.append(island)
        if cfg.window or cfg.widget:
            if cfg.widget:
                extra = ["--widget", "--size", cfg.widget_size]
                if cfg.widget_pos:
                    extra += ["--pos", cfg.widget_pos]
                if cfg.widget_on_top:
                    extra.append("--on-top")
            else:
                extra = ["--fullscreen"] if cfg.fullscreen else []
            url = base + ("?widget=1&id=alice-widget" if cfg.widget else "?id=alice-window")
            main_win = await _spawn("--url", url, *extra)
            procs.append(main_win)
            code = await main_win.wait()
            if code == EXIT_NO_GTK:
                log.warning("GTK/WebKit не найдены, открываю экран в браузере")
                open_in_browser(base)
                await asyncio.Event().wait()
            log.info("Окно закрыто, останавливаю сервер")
            os.kill(os.getpid(), signal.SIGINT)
        elif island:
            if await island.wait() == EXIT_NO_GTK:
                log.warning("Для острова нужны GTK/WebKit: sudo dnf install python3-gobject gtk3 webkit2gtk4.1")
            await asyncio.Event().wait()
        else:
            await asyncio.Event().wait()
    finally:
        for p in procs:
            if p.returncode is None:
                p.terminate()
