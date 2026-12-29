"""Веб-сервер: страница экрана, панель управления, WebSocket и небольшой REST API."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import socket
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web

from . import __version__
from .adb import Phones
from .beatmap import BeatMapCache, analyze_file
from .config import Config
from .demo import DemoStation
from . import desktop
from .displays import DisplayRegistry, valid_id
from .glagol import Station, fetch_devices, print_devices
from .hub import Hub
from .pcwatch import available as pc_available, watch_layout
from .ymusic import get_audio_url

log = logging.getLogger("alice-screens.server")
WEB = Path(__file__).parent / "web"
PLAYBACK = {"play", "pause", "next", "prev", "seek", "volume"}
VOICE_MAX = 500  # длиннее фразу колонке не отправляем
SCREEN_RE = re.compile(r"^\d{2,5}x\d{2,5}$")  # «1280x634» от окна/браузера


# ---------------------------------------------------------------- вспомогательное
def lan_urls(port: int) -> list[str]:
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # пакеты не отправляются: так узнаём адрес основного интерфейса
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return [f"http://{ip}:{port}/" for ip in sorted(ips) if not ip.startswith("127.")]


def same_origin(request) -> bool:
    origin = request.headers.get("Origin")
    return not origin or urlparse(origin).netloc == request.host


def authorized(request) -> bool:
    key = request.app["cfg"].control_key
    if not key:
        return True
    given = request.query.get("key") or request.headers.get("X-Key", "")
    return hmac.compare_digest(given.encode(), key.encode())


async def safe_send(ws, msg: dict) -> None:
    try:
        await ws.send_json(msg)
    except Exception:
        pass


async def notify_all(app, payload: dict) -> None:
    """Событие для «динамического острова» (раскладка, громкость, что угодно)."""
    msg = {"type": "notice", **payload}
    for ws in list(app["notices"]):
        await safe_send(ws, msg)


# ---------------------------------------------------------------- рассылка
async def fanout(app, msg: dict) -> None:
    """Событие плеера (состояние, текст песни) уходит всем экранам и панелям управления."""
    for socks in list(app["sockets"].values()):
        for ws in list(socks):
            await safe_send(ws, msg)
    for ws in list(app["controllers"]):
        await safe_send(ws, msg)


async def broadcast_displays(app) -> None:
    msg = {"type": "displays", "displays": app["registry"].snapshot()}
    for ws in list(app["controllers"]):
        await safe_send(ws, msg)


async def push_settings(app, did: str) -> None:
    reg = app["registry"]
    if did not in reg.items:
        return
    msg = {"type": "settings", "settings": reg.settings(did), "name": reg.items[did]["name"]}
    for ws in list(app["sockets"].get(did, ())):
        await safe_send(ws, msg)


async def apply_display_patch(app, target: str, patch: dict) -> list[str]:
    reg = app["registry"]
    if not isinstance(patch, dict):
        return []
    if target == "all":
        patch = {k: v for k, v in patch.items() if k != "name"}  # имена у экранов свои
        ids = list(reg.items)
    elif valid_id(target):
        ids = [target]
    else:
        return []
    changed = [did for did in ids if reg.update(did, patch)]
    for did in changed:
        await push_settings(app, did)
    if changed:
        await broadcast_displays(app)
    return changed


# ---------------------------------------------------------------- страницы
def page(name: str):
    async def handler(request):
        return web.Response(text=(WEB / name).read_text(encoding="utf-8"),
                            content_type="text/html", charset="utf-8")
    return handler


@web.middleware
async def headers_mw(request, handler):
    resp = await handler(request)
    if not isinstance(resp, web.WebSocketResponse):
        resp.headers.setdefault("Cache-Control", "no-cache")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    return resp


# ---------------------------------------------------------------- WebSocket: экран
async def ws_display(request):
    app, hub, reg, cfg = request.app, request.app["hub"], request.app["registry"], request.app["cfg"]
    did = request.query.get("id", "")
    if not same_origin(request):
        return web.Response(status=403, text="forbidden origin")
    if not valid_id(did):
        return web.Response(status=400, text="bad display id")
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    reg.hello(did, request.query.get("kind", "desktop"), request.query.get("screen", ""))
    app["sockets"].setdefault(did, set()).add(ws)
    await push_settings(app, did)
    await ws.send_json({"type": "state", "state": hub.state})
    await ws.send_json(hub.lyrics_msg)
    await broadcast_displays(app)
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                cmd = json.loads(msg.data)
            except ValueError:
                continue
            if not isinstance(cmd, dict):
                continue
            if cmd.get("cmd") == "size":
                scr = cmd.get("screen")
                if isinstance(scr, str) and SCREEN_RE.match(scr) and reg.set_screen(did, scr):
                    await broadcast_displays(app)
            elif cfg.display_controls and cmd.get("cmd") in PLAYBACK:
                await hub.command(cmd)
    finally:
        app["sockets"].get(did, set()).discard(ws)
        reg.bye(did)
        await broadcast_displays(app)
    return ws


# ---------------------------------------------------------------- WebSocket: панель управления
async def snapshot(app) -> dict:
    phones = app["phones"]
    return {
        "type": "snapshot", "version": __version__, "demo": app["cfg"].demo,
        "displays": app["registry"].snapshot(), "state": app["hub"].state,
        "urls": lan_urls(app["cfg"].port),
        "phones": await phones.list(),  # None, если adb не установлен
    }


async def handle_control(app, ws, cmd: dict) -> None:
    name = cmd.get("cmd")
    reg, hub, phones = app["registry"], app["hub"], app["phones"]
    toast = lambda text: safe_send(ws, {"type": "toast", "text": text})
    if name in PLAYBACK:
        await hub.command(cmd)
    elif name in ("say", "text", "notice"):  # то же, что /api/say, /api/command и /api/notice
        text = clean_voice_text(cmd.get("text"))
        if text is None:
            await toast(f"Нужен текст длиной от 1 до {VOICE_MAX} символов")
        elif name == "notice":
            shown = len(app["notices"])
            await notify_all(app, {"kind": "notice", "text": text})
            await toast(f"Уведомление отправлено на острова: {shown}" if shown else
                        "Нет подключённых островов: запустите оболочку для рабочего стола")
        elif await hub.command({"cmd": name, "text": text}):
            await toast("Алиса произнесёт фразу" if name == "say" else "Команда отправлена Алисе")
        else:
            await toast("Станция не подключена")
    elif name == "display_set":
        patch = cmd.get("patch")
        await apply_display_patch(app, str(cmd.get("id", "")), patch if isinstance(patch, dict) else {})
    elif name == "display_reload":
        for s in list(app["sockets"].get(str(cmd.get("id", "")), ())):
            await safe_send(s, {"type": "reload"})
    elif name == "display_forget":
        if reg.forget(str(cmd.get("id", ""))):
            await broadcast_displays(app)
        else:
            await toast("Экран подключён: забыть можно только отключённый")
    elif name == "phone":
        ok, text = await phones.action(str(cmd.get("serial", "")), str(cmd.get("action", "")))
        await toast(text if ok else "Ошибка: " + text)
        await safe_send(ws, {"type": "phones", "phones": await phones.list()})
    elif name == "phones_refresh":
        await safe_send(ws, {"type": "phones", "phones": await phones.list()})


async def ws_control(request):
    app = request.app
    if not same_origin(request) or not authorized(request):
        return web.Response(status=403, text="forbidden")
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    app["controllers"].add(ws)
    await ws.send_json(await snapshot(app))
    await ws.send_json(app["hub"].lyrics_msg)
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                cmd = json.loads(msg.data)
            except ValueError:
                continue
            if isinstance(cmd, dict):
                await handle_control(app, ws, cmd)
    finally:
        app["controllers"].discard(ws)
    return ws


# ---------------------------------------------------------------- WebSocket: остров
async def ws_notices(request):
    """Остров на рабочем столе: только события (раскладка и прочее), без состояния плеера."""
    if not same_origin(request):
        return web.Response(status=403, text="forbidden origin")
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    request.app["notices"].add(ws)
    try:
        async for _ in ws:
            pass
    finally:
        request.app["notices"].discard(ws)
    return ws


# ---------------------------------------------------------------- REST API
async def api_status(request):
    if not authorized(request):
        return web.json_response({"error": "forbidden"}, status=403)
    app = request.app
    return web.json_response({"version": __version__, "state": app["hub"].state,
                              "displays": app["registry"].snapshot()})


async def api_notice(request):
    """POST /api/notice {"kind": "layout", "text": "РУС"}: ручной вызов события для острова."""
    if not authorized(request):
        return web.json_response({"error": "forbidden"}, status=403)
    try:
        payload = await request.json()
    except ValueError:
        return web.json_response({"error": "bad json"}, status=400)
    if not isinstance(payload, dict) or not payload:
        return web.json_response({"error": "bad notice"}, status=400)
    await notify_all(request.app, payload)
    return web.json_response({"sent": len(request.app["notices"])})


def clean_voice_text(value) -> str | None:
    """Фраза для колонки: без управляющих символов и лишних пробелов, 1..VOICE_MAX символов."""
    if not isinstance(value, str):
        return None
    text = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    return text if 0 < len(text) <= VOICE_MAX else None


def voice_handler(cmd_name: str):
    async def handler(request):
        if not authorized(request):
            return web.json_response({"error": "forbidden"}, status=403)
        try:
            payload = await request.json()
        except ValueError:
            return web.json_response({"error": "bad json"}, status=400)
        text = clean_voice_text(payload.get("text") if isinstance(payload, dict) else None)
        if text is None:
            return web.json_response({"error": f'нужен {{"text": "..."}} длиной от 1 до {VOICE_MAX} символов'}, status=400)
        if not await request.app["hub"].command({"cmd": cmd_name, "text": text}):
            return web.json_response({"error": "станция не подключена"}, status=503)
        return web.json_response({"sent": True})
    return handler


api_say = voice_handler("say")         # POST /api/say {"text": "..."}: Алиса произносит текст
api_command = voice_handler("text")    # POST /api/command {"text": "..."}: как если бы вы сказали это Алисе


AUDIO_TTL = 45  # прямая ссылка Яндекса живёт около минуты; обновляем заранее


async def resolve_audio_url(app, st: dict) -> tuple[str | None, str]:
    """Прямая ссылка на mp3 текущего трека с небольшим кэшем (одинаковая для всех экранов)."""
    cache = app.setdefault("audio_cache", {})
    key = "|".join((str(st.get("track_id") or ""), str(st.get("artist") or ""),
                    str(st.get("title") or ""), str(int(float(st.get("duration") or 0)))))
    now = time.monotonic()
    hit = cache.get(key)
    if hit and now - hit[0] < AUDIO_TTL:
        return hit[1], key
    url = await get_audio_url(app["session"], app["cfg"].token, st.get("artist") or "",
                              st.get("title") or "", float(st.get("duration") or 0),
                              st.get("track_id") or "")
    if url:
        cache[key] = (now, url)
        for k in [k for k, (t, _) in cache.items() if now - t > AUDIO_TTL * 4]:
            cache.pop(k, None)
    return url, key


# ---------------------------------------------------------------- карта трека (офлайн-анализ)
def schedule_beatmap(app, st: dict) -> None:
    """Запускает фоновый анализ mp3 для текущего трека (один раз на ключ, параллельно не дублирует)."""
    key = str(st.get("key") or "")
    cfg = app["cfg"]
    if not key or not st.get("has_track") or cfg.demo or not cfg.token:
        return
    if app["beatmaps"].get(key) is not None:
        return
    tasks = app["beatmap_tasks"]
    if key in tasks:
        return
    prev = app.get("beatmap_key")
    if prev and prev != key:
        for k, t in list(tasks.items()):
            if k != key and not t.done():
                t.cancel()
    app["beatmap_key"] = key

    async def run():
        try:
            data = await build_beatmap(app, st)
            if data:
                app["beatmaps"].put(key, data)
                await fanout(app, {"type": "beatmap_ready", "key": key})
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.info("Карта трека: анализ не удался (%s)", e)
        finally:
            if tasks.get(key) is asyncio.current_task():
                tasks.pop(key, None)

    tasks[key] = asyncio.create_task(run())


async def build_beatmap(app, st: dict) -> dict | None:
    key = str(st.get("key") or "")
    if not key:
        return None
    tmp_dir = app["cfg"].state_dir / "beatmaps" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="track-", suffix=".mp3", dir=tmp_dir)
    os.close(fd)
    tmp_path = Path(name)
    try:
        downloaded = False
        for attempt in range(2):
            try:
                url, cache_key = await resolve_audio_url(app, st)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("Карта трека: ссылка на аудио не получена (%s)", e)
                url, cache_key = None, ""
            if not url:
                return None
            try:
                async with app["session"].get(
                        url, timeout=ClientTimeout(total=None, sock_connect=15, sock_read=60)) as up:
                    if up.status in (403, 404, 410) and attempt == 0:
                        app.get("audio_cache", {}).pop(cache_key, None)
                        continue
                    if up.status != 200:
                        log.info("Карта трека: аудио вернуло статус %s", up.status)
                        return None
                    with open(tmp_path, "wb") as f:
                        async for chunk in up.content.iter_chunked(64 * 1024):
                            f.write(chunk)
                downloaded = tmp_path.stat().st_size > 2048
                if downloaded:
                    break
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("Карта трека: ошибка загрузки mp3 (%s)", e)
                if attempt == 0:
                    app.get("audio_cache", {}).pop(cache_key, None)
                    continue
                return None
        if not downloaded:
            return None
        data = await asyncio.to_thread(analyze_file, tmp_path)
        return data
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


async def api_beatmap(request):
    """GET /api/beatmap?v=<key трека>: готовая карта (200), ещё считается (202) или недоступна (404)."""
    app = request.app
    key = (request.query.get("v") or app["hub"].state.get("key") or "").strip()
    if not key:
        return web.json_response({"status": "no_track"}, status=404)
    data = app["beatmaps"].get(key)
    if data is not None:
        return web.json_response(data)
    st = app["hub"].state
    if st.get("key") == key and st.get("has_track") and not app["cfg"].demo and app["cfg"].token:
        schedule_beatmap(app, st)
        return web.json_response({"status": "pending"}, status=202)
    return web.json_response({"status": "none"}, status=404)


async def api_audio(request):
    """Прокси аудио текущего трека: браузер берёт из него данные для спектрограммы (без звука)."""
    app, hub, cfg = request.app, request.app["hub"], request.app["cfg"]
    st = hub.state
    if not cfg.token or not st.get("has_track"):
        return web.Response(status=404, text="no track")
    try:
        url, key = await resolve_audio_url(app, st)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.info("Аудио для спектра: ссылка не получена (%s)", e)
        url, key = None, ""
    if not url:
        return web.Response(status=404, text="no audio")

    rng = request.headers.get("Range")
    up_headers = {"Range": rng} if rng else {}
    for attempt in range(3):
        resp = None
        try:
            async with app["session"].get(url, headers=up_headers,
                                           timeout=ClientTimeout(total=None, sock_connect=15, sock_read=30)) as up:
                if up.status in (403, 404, 410) and attempt < 2:
                    # ссылка могла устареть — берём свежую и повторяем
                    app.get("audio_cache", {}).pop(key, None)
                    url, key = await resolve_audio_url(app, st)
                    if not url:
                        return web.Response(status=404, text="no audio")
                    continue
                if up.status not in (200, 206):
                    return web.Response(status=up.status, text="audio upstream error")
                resp = web.StreamResponse(status=up.status)
                for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    if up.headers.get(h):
                        resp.headers[h] = up.headers[h]
                resp.headers["Cache-Control"] = "no-store"
                await resp.prepare(request)
                async for chunk in up.content.iter_chunked(64 * 1024):
                    await resp.write(chunk)
                await resp.write_eof()
                return resp
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if resp is not None and resp.prepared:
                return resp  # ответ уже пошёл в браузер: просто обрываем поток, он перезапросит Range
            log.info("Аудио для спектра: ошибка (%s)", e)
            if attempt < 2:
                app.get("audio_cache", {}).pop(key, None)
                try:
                    url, key = await resolve_audio_url(app, st)
                except Exception:
                    url = None
                if url:
                    continue
            break
    return web.Response(status=502, text="audio unavailable")


async def api_display(request):
    """POST /api/displays/{id|all}  {"mode": "idle"}: удобно для автоматизаций."""
    if not authorized(request):
        return web.json_response({"error": "forbidden"}, status=403)
    try:
        patch = await request.json()
    except ValueError:
        return web.json_response({"error": "bad json"}, status=400)
    if not isinstance(patch, dict):
        return web.json_response({"error": "bad patch"}, status=400)
    changed = await apply_display_patch(request.app, request.match_info["id"], patch)
    return web.json_response({"changed": changed})


async def favicon(request):
    return web.Response(status=204)


# ---------------------------------------------------------------- запуск и остановка
async def on_startup(app):
    cfg, hub = app["cfg"], app["hub"]
    session = ClientSession(timeout=ClientTimeout(total=15))
    app["session"], hub.session = session, session
    if cfg.demo:
        hub.station = DemoStation(hub)
    else:
        did, platform, name = cfg.device_id, cfg.platform, ""
        if not did or not platform:
            devices = await fetch_devices(session, cfg.token)
            if not did:
                if not devices:
                    raise SystemExit("В аккаунте нет колонок с локальным управлением")
                if len(devices) > 1:
                    print_devices(devices)
                    raise SystemExit("Несколько колонок: укажите device_id и platform в настройках")
                d = devices[0]
            else:
                d = next((x for x in devices if x["id"] == did), None)
                if d is None:
                    raise SystemExit("Колонка с таким device_id не найдена в аккаунте")
            did, platform, name = d["id"], d["platform"], d.get("name", "")
        hub.station = Station(hub, session, cfg.token, did, platform, name, cfg.station_ip or None)
    app["tasks"] = [asyncio.create_task(hub.station.run())]
    if app["phones"].enabled:
        app["tasks"].append(asyncio.create_task(app["phones"].autostart()))
    if cfg.window or cfg.island or cfg.widget:
        app["tasks"].append(asyncio.create_task(desktop.run(cfg)))
    if cfg.pc_notices and pc_available():
        app["tasks"].append(asyncio.create_task(watch_layout(app, notify_all)))
    if cfg.host not in ("127.0.0.1", "localhost") and not cfg.control_key:
        log.warning("Панель управления доступна всем в сети. Задайте control_key в настройках.")


async def on_cleanup(app):
    for task in app.get("tasks", []):
        task.cancel()
    map_tasks = list(app.get("beatmap_tasks", {}).values())
    for task in map_tasks:
        task.cancel()
    if map_tasks:
        await asyncio.gather(*map_tasks, return_exceptions=True)
    await app["hub"].close()
    if app.get("session"):
        await app["session"].close()


def make_app(cfg: Config) -> web.Application:
    app = web.Application(middlewares=[headers_mw])
    app["cfg"] = cfg
    app["hub"] = Hub(lyrics_enabled=cfg.lyrics, demo=cfg.demo, ymusic_token=cfg.token,
                     lyrics_source=cfg.lyrics_source)
    app["registry"] = DisplayRegistry(
        cfg.state_dir / "displays.json",
        defaults={"viz_activity": cfg.viz_activity, "viz_width": cfg.viz_width,
                  "hype": cfg.hype, "smart": cfg.smart},
        force_hype=cfg.hype, force_smart=cfg.smart,
    )
    app["phones"] = Phones(cfg.port, cfg.adb, cfg.adb_serial, cfg.adb_stay_on)
    app["sockets"] = {}      # id экрана -> множество WebSocket
    app["controllers"] = set()
    app["notices"] = set()   # WebSocket-ы «динамического острова»
    app["beatmaps"] = BeatMapCache(cfg.state_dir / "beatmaps")
    app["beatmap_tasks"] = {}  # ключ трека -> asyncio.Task анализа
    app["hub"].listeners.append(lambda msg: fanout(app, msg))
    async def on_hub_msg(msg):
        if msg.get("type") == "state":
            schedule_beatmap(app, msg.get("state") or {})
    app["hub"].listeners.append(on_hub_msg)

    app.router.add_get("/", page("display.html"))
    app.router.add_get("/control", page("control.html"))
    app.router.add_get("/island", page("island.html"))
    app.router.add_get("/ws/display", ws_display)
    app.router.add_get("/ws/control", ws_control)
    app.router.add_get("/ws/notices", ws_notices)
    app.router.add_get("/api/status", api_status)
    app.router.add_get("/api/audio", api_audio)
    app.router.add_get("/api/beatmap", api_beatmap)
    app.router.add_post("/api/notice", api_notice)
    app.router.add_post("/api/say", api_say)
    app.router.add_post("/api/command", api_command)
    app.router.add_post("/api/displays/{id}", api_display)
    app.router.add_get("/favicon.ico", favicon)
    app.router.add_static("/static/", WEB, show_index=False)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app
