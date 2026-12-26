"""Телефоны на Android по USB: открыть плеер, разбудить, погасить экран (через ADB)."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil

log = logging.getLogger("alice-screens.adb")

SERIAL_RE = re.compile(r"^[A-Za-z0-9][\w.:\-]*$")
ACTIONS = ("open", "wake", "sleep", "stayon_on", "stayon_off")


def parse_devices(out: str) -> list[dict]:
    """Разбирает вывод `adb devices -l`."""
    devices = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith(("List of", "*")):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        devices.append({"serial": parts[0], "state": parts[1], "model": model.replace("_", " ")})
    return devices


class Phones:
    def __init__(self, port: int, enabled: bool = False, serial: str = "", stay_on: bool = False):
        self.port, self.enabled, self.serial, self.stay_on = port, enabled, serial, stay_on

    @property
    def available(self) -> bool:
        return shutil.which("adb") is not None

    async def _run(self, *args, serial: str | None = None, timeout: float = 10):
        cmd = ["adb"] + (["-s", serial] if serial else []) + list(args)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except (OSError, asyncio.TimeoutError) as e:
            return 1, str(e) or "таймаут adb"
        return proc.returncode, out.decode(errors="replace").strip()

    async def list(self) -> list[dict] | None:
        """Список подключённых телефонов; None, если adb не установлен."""
        if not self.available:
            return None
        _, out = await self._run("devices", "-l")
        return parse_devices(out)

    def _steps(self, act: str) -> list[tuple]:
        p = self.port
        return {
            "open": [("reverse", f"tcp:{p}", f"tcp:{p}"),
                     ("shell", "input", "keyevent", "KEYCODE_WAKEUP"),
                     ("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", f"http://localhost:{p}")],
            "wake": [("shell", "input", "keyevent", "KEYCODE_WAKEUP")],
            "sleep": [("shell", "input", "keyevent", "KEYCODE_SLEEP")],
            # настройка остаётся на телефоне, пока её не выключить
            "stayon_on": [("shell", "svc", "power", "stayon", "usb")],
            "stayon_off": [("shell", "svc", "power", "stayon", "false")],
        }[act]

    async def action(self, serial: str, act: str) -> tuple[bool, str]:
        if act not in ACTIONS:
            return False, "Неизвестное действие"
        if not SERIAL_RE.match(serial or ""):
            return False, "Некорректный серийный номер"
        if not self.available:
            return False, "adb не найден: установите Android platform-tools (Fedora: sudo dnf install android-tools)"
        for step in self._steps(act):
            rc, out = await self._run(*step, serial=serial)
            if rc != 0:
                return False, f"adb: {out[:200]}"
        return True, {"open": "Плеер открыт на телефоне", "wake": "Экран разбужен", "sleep": "Экран погашен",
                      "stayon_on": "Экран не будет гаснуть на USB", "stayon_off": "Обычное поведение экрана"}[act]

    async def autostart(self) -> None:
        """При запуске сервера открывает плеер на подключённых телефонах."""
        if not self.available:
            log.warning("adb не найден: установите Android platform-tools (Fedora: sudo dnf install android-tools) и добавьте их в PATH")
            return
        await asyncio.sleep(1.5)  # дать серверу подняться
        ready = [d["serial"] for d in (await self.list() or []) if d["state"] == "device"]
        if self.serial:
            ready = [s for s in ready if s == self.serial]
        if not ready:
            log.warning("Телефон по USB не найден: включите «Отладку по USB» и разрешите компьютер на телефоне")
            return
        for serial in ready:
            ok, msg = await self.action(serial, "open")
            if ok and self.stay_on:
                await self.action(serial, "stayon_on")
            log.info("Телефон %s: %s", serial, msg)
