"""Слежение за ПК для «динамического острова»: раскладка клавиатуры.

Windows: раз в 150 мс смотрит раскладку активного окна.
Linux:   GNOME (gsettings monitor), KDE Plasma (D-Bus), любой X11 (XKB через libX11).
При смене раскладки событие уходит всем подключённым островам.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import re
import shutil
import subprocess
import sys

log = logging.getLogger("alice-screens.pcwatch")

POLL_SECONDS = 0.15
RESTART_SECONDS = 3

# основной язык Windows (LANGID & 0x3FF) -> (код, подпись на пилюле)
LANG_LABELS = {
    0x01: ("ar", "ARA"),
    0x04: ("zh", "中文"),
    0x05: ("cs", "CES"),
    0x06: ("da", "DAN"),
    0x07: ("de", "DEU"),
    0x08: ("el", "ΕΛΛ"),
    0x09: ("en", "ENG"),
    0x0A: ("es", "ESP"),
    0x0B: ("fi", "FIN"),
    0x0C: ("fr", "FRA"),
    0x0D: ("he", "עבר"),
    0x0E: ("hu", "HUN"),
    0x10: ("it", "ITA"),
    0x11: ("ja", "日本語"),
    0x12: ("ko", "한국"),
    0x13: ("nl", "NLD"),
    0x14: ("no", "NOR"),
    0x15: ("pl", "POL"),
    0x18: ("ro", "RON"),
    0x19: ("ru", "РУС"),
    0x1D: ("sv", "SVE"),
    0x1F: ("tr", "TUR"),
    0x22: ("uk", "УКР"),
    0x23: ("be", "БЕЛ"),
    0x24: ("bg", "БОЛ"),
    0x3F: ("kk", "ҚАЗ"),
}

# Linux: код языка -> подпись (те же, что в Windows, плюс несколько XKB-языков)
CODE_LABELS = {code: label for code, label in LANG_LABELS.values()}
CODE_LABELS.update({"pt": "POR", "et": "EST", "sl": "SLV", "sr": "СРП", "lt": "LIT", "lv": "LAV"})

# Linux: имя раскладки XKB -> код языка, если они различаются
XKB_TO_LANG = {
    "us": "en", "gb": "en", "ua": "uk", "br": "pt", "cz": "cs", "jp": "ja", "kr": "ko", "cn": "zh",
    "dk": "da", "se": "sv", "gr": "el", "il": "he", "by": "be", "kz": "kk", "ee": "et", "si": "sl",
    "rs": "sr", "ir": "fa", "in": "hi",
}


# ---------------------------------------------------------------- общее
def layout_from_name(name: str) -> tuple[str, str]:
    """'ru', 'us+dvorak', 'ru+phonetic' -> (код, подпись)."""
    base = re.split(r"[+(]", name.strip().lower(), maxsplit=1)[0] or "??"
    code = XKB_TO_LANG.get(base, base)
    return code, CODE_LABELS.get(code, code.upper()[:4])


async def _run(*cmd: str, timeout: float = 3) -> str | None:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    return out.decode(errors="replace").strip() if proc.returncode == 0 else None


async def _stream_lines(*cmd: str):
    """Строки из долгоживущей команды; при выходе процесса генератор заканчивается."""
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            yield line.decode(errors="replace").strip()
    finally:
        if proc.returncode is None:
            proc.terminate()
        await proc.wait()


# ---------------------------------------------------------------- Windows
def _windows_layout() -> tuple[str, str, int] | None:
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    thread_id = user32.GetWindowThreadProcessId(hwnd, None)
    hkl = int(user32.GetKeyboardLayout(thread_id)) & 0xFFFFFFFF
    if not hkl:
        return None
    lang = hkl & 0xFFFF
    code, label = LANG_LABELS.get(lang & 0x3FF, ("", ""))
    if not code:  # незнакомый язык: берём код из системы, подписью будет он же
        buf = ctypes.create_unicode_buffer(16)
        user32.GetLocaleInfoW(lang, 0x59, buf, 16)  # LOCALE_SISO639LANGNAME
        code = (buf.value or "??").lower()
        label = code.upper()
    return code, label, hkl


async def _windows_states():
    while True:
        try:
            cur = _windows_layout()
        except Exception as e:  # win32 может отказать при смене активного окна
            log.debug("раскладка недоступна: %s", e)
            cur = None
        if cur is not None:
            yield cur[2], cur[0], cur[1]
        await asyncio.sleep(POLL_SECONDS)


# ---------------------------------------------------------------- GNOME
GNOME_SCHEMA = "org.gnome.desktop.input-sources"
GNOME_SOURCE_RE = re.compile(r"\('([^']*)',\s*'([^']*)'\)")


def parse_gnome_sources(text: str) -> list[tuple[str, str]]:
    """"[('xkb', 'us'), ('xkb', 'ru')]" -> [('xkb', 'us'), ('xkb', 'ru')]"""
    return GNOME_SOURCE_RE.findall(text)


def parse_gnome_current(text: str) -> int | None:
    m = re.search(r"(\d+)\s*$", text.strip())
    return int(m.group(1)) if m else None


async def _gnome_read() -> tuple[str, str, str] | None:
    sources = await _run("gsettings", "get", GNOME_SCHEMA, "sources")
    current = await _run("gsettings", "get", GNOME_SCHEMA, "current")
    if sources is None or current is None:
        return None
    items, idx = parse_gnome_sources(sources), parse_gnome_current(current)
    if idx is None or not 0 <= idx < len(items):
        return None
    kind, name = items[idx]
    if kind == "ibus":  # 'anthy', 'mozc-jp', 'libpinyin': язык стоит в начале имени
        name = name.split("-")[0]
    code, label = layout_from_name(name)
    return f"{kind}:{name}", code, label


async def _gnome_states():
    cur = await _gnome_read()
    if cur:
        yield cur
    async for line in _stream_lines("gsettings", "monitor", GNOME_SCHEMA):
        if line.startswith(("current:", "sources:", "mru-sources:")):
            cur = await _gnome_read()
            if cur:
                yield cur


def _gnome_ok() -> bool:
    if not shutil.which("gsettings"):
        return False
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    if "GNOME" not in desktop and "UNITY" not in desktop and "ZORIN" not in desktop:
        return False
    try:
        r = subprocess.run(["gsettings", "get", GNOME_SCHEMA, "sources"],
                           capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


# ---------------------------------------------------------------- KDE Plasma
KDE_ARGS = ("--session", "--dest", "org.kde.keyboard", "--object-path", "/Layouts")
KDE_ITEM_RE = re.compile(r"\('([^']*)',\s*'([^']*)',\s*'([^']*)'\)")


def parse_kde_layouts(text: str) -> list[str]:
    """Вывод getLayoutsList: [('us', '', 'English (US)'), ('ru', '', 'Russian')] -> ['us', 'ru']."""
    return [m[0] for m in KDE_ITEM_RE.findall(text)]


async def _kde_read() -> tuple[str, str, str] | None:
    cur = await _run("gdbus", "call", *KDE_ARGS, "--method", "org.kde.KeyboardLayouts.getLayout")
    lst = await _run("gdbus", "call", *KDE_ARGS, "--method", "org.kde.KeyboardLayouts.getLayoutsList")
    if cur is None or lst is None:
        return None
    layouts, idx = parse_kde_layouts(lst), parse_gnome_current(cur.strip(" ,()"))
    if idx is None or not 0 <= idx < len(layouts):
        return None
    code, label = layout_from_name(layouts[idx])
    return layouts[idx], code, label


async def _kde_states():
    cur = await _kde_read()
    if cur:
        yield cur
    async for line in _stream_lines("gdbus", "monitor", *KDE_ARGS):
        if "layoutChanged" in line or "layoutListChanged" in line:
            cur = await _kde_read()
            if cur:
                yield cur


def _kde_ok() -> bool:
    if not shutil.which("gdbus") or "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        return False
    try:
        r = subprocess.run(["gdbus", "call", *KDE_ARGS, "--method", "org.kde.KeyboardLayouts.getLayout"],
                           capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


# ---------------------------------------------------------------- X11 (XKB)
XKB_USE_CORE_KBD = 0x0100


def parse_setxkbmap(text: str) -> list[str]:
    """Вывод `setxkbmap -query`: строка 'layout:  us,ru' -> ['us', 'ru']."""
    for line in text.splitlines():
        if line.startswith("layout:"):
            return [x.strip() for x in line.split(":", 1)[1].split(",") if x.strip()]
    return []


def _x11_open():
    import ctypes.util
    path = ctypes.util.find_library("X11")
    if not path or not os.environ.get("DISPLAY"):
        return None, None
    x11 = ctypes.CDLL(path)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XkbGetState.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
    x11.XkbGetState.restype = ctypes.c_int
    dpy = x11.XOpenDisplay(None)
    return (x11, dpy) if dpy else (None, None)


def _x11_ok() -> bool:
    if not shutil.which("setxkbmap"):
        return False
    try:
        x11, _ = _x11_open()
    except OSError:
        return False
    return x11 is not None


async def _x11_states():
    x11, dpy = _x11_open()
    if not x11:
        return
    buf = ctypes.create_string_buffer(64)  # XkbStateRec: первый байт — номер группы (раскладки)
    layouts: list[str] = []
    last_group = -1
    while True:
        if x11.XkbGetState(dpy, XKB_USE_CORE_KBD, buf) == 0:
            group = buf.raw[0]
            if group != last_group or not layouts:
                last_group = group
                layouts = parse_setxkbmap(await _run("setxkbmap", "-query") or "")
            if group < len(layouts):
                code, label = layout_from_name(layouts[group])
                yield f"{group}:{layouts[group]}", code, label
        await asyncio.sleep(POLL_SECONDS)


# ---------------------------------------------------------------- выбор способа и главный цикл
def backend() -> str | None:
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        if _gnome_ok():
            return "gnome"
        if _kde_ok():
            return "kde"
        if _x11_ok():
            return "x11"
    return None


def available() -> bool:
    return backend() is not None


_STATES = {"windows": _windows_states, "gnome": _gnome_states, "kde": _kde_states, "x11": _x11_states}


async def watch_layout(app, notify) -> None:
    """Следит за переключением раскладки и шлёт notice в острова."""
    name = backend()
    if name is None:
        log.info("Слежение за раскладкой недоступно в этой системе")
        return
    log.info("Слежение за раскладкой: %s", name)
    last = None
    while True:
        try:
            async for key, code, label in _STATES[name]():
                if last is not None and key != last:
                    log.info("раскладка: %s", code)
                    await notify(app, {"kind": "layout", "code": code, "text": label})
                last = key
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.debug("раскладка недоступна: %s", e)
        await asyncio.sleep(RESTART_SECONDS)  # поток оборвался (например, перезапуск оболочки): запускаем заново
