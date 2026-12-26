"""Клиент локального протокола Glagol Яндекс Станции (WebSocket, порт 1961)."""
import asyncio
import json
import logging
import time
import uuid

from aiohttp import ClientSession, WSMsgType

from .state import parse_state

log = logging.getLogger("alice-screens.glagol")

QUASAR = "https://quasar.yandex.net"
GLAGOL_PORT = 1961
MDNS_TYPE = "_yandexio._tcp.local."
TOKEN_TTL = 20 * 60  # токен колонки живёт недолго, обновляем заранее
RETRY_MIN, RETRY_MAX = 0.5, 15.0  # пауза между попытками подключения растёт от первого значения до второго
OFFLINE_GRACE = 10.0     # столько секунд без связи терпим, прежде чем показать «нет связи»
SILENCE = 45.0           # колонка не присылает ничего дольше этого: соединение считаем мёртвым
PING_EVERY = 10.0
CONNECT_TIMEOUT = 10.0
REDISCOVER_AFTER = 3     # после стольких неудач подряд ищем колонку по mDNS заново


# --------------------------------------------------------------------------
# Обнаружение колонки по mDNS и получение токенов
# --------------------------------------------------------------------------
async def discover(device_id: str | None, timeout: float = 6.0) -> dict:
    """Возвращает {deviceId: ip} для колонок, найденных в локальной сети."""
    try:
        from zeroconf import IPVersion, ServiceStateChange
        from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
    except ImportError:
        log.warning("Пакет zeroconf не установлен: автопоиск колонки недоступен, используйте --ip")
        return {}

    found: dict = {}
    azc = AsyncZeroconf()

    async def resolve(name: str):
        info = AsyncServiceInfo(MDNS_TYPE, name)
        if await info.async_request(azc.zeroconf, 3000):
            props = {
                (k.decode() if isinstance(k, bytes) else k): (v or b"").decode()
                for k, v in info.properties.items()
            }
            addrs = info.parsed_addresses(IPVersion.V4Only)
            if addrs and props.get("deviceId"):
                found[props["deviceId"]] = addrs[0]

    def handler(zeroconf, service_type, name, state_change):
        if state_change in (ServiceStateChange.Added, ServiceStateChange.Updated):
            asyncio.ensure_future(resolve(name))

    browser = AsyncServiceBrowser(azc.zeroconf, MDNS_TYPE, handlers=[handler])
    try:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if device_id and device_id in found:
                break
            await asyncio.sleep(0.25)
    finally:
        await browser.async_cancel()
        await azc.async_close()
    return found


async def fetch_devices(session: ClientSession, token: str) -> list:
    headers = {"Authorization": f"OAuth {token}"}
    async with session.get(f"{QUASAR}/glagol/device_list", headers=headers) as r:
        data = await r.json(content_type=None)
    if r.status != 200 or data.get("status") != "ok":
        raise RuntimeError(f"device_list: HTTP {r.status}, {data}")
    return data.get("devices", [])


async def fetch_device_token(session: ClientSession, token: str, device_id: str, platform: str) -> str:
    headers = {"Authorization": f"OAuth {token}"}
    params = {"device_id": device_id, "platform": platform}
    async with session.get(f"{QUASAR}/glagol/token", headers=headers, params=params) as r:
        data = await r.json(content_type=None)
    if r.status != 200 or not data.get("token"):
        raise RuntimeError(f"glagol/token: HTTP {r.status}, {data}")
    return data["token"]


# --------------------------------------------------------------------------
# Команды колонке
# --------------------------------------------------------------------------
def command_payload(cmd: dict) -> dict | None:
    """Команда панели или REST ({"cmd": ...}) -> сообщение протокола Glagol; None, если команда неизвестна.

    text: фраза уходит так, будто вы сказали её Алисе голосом («включи джаз», «поставь таймер»).
    say: Алиса произносит текст вслух (сценарий «повтори за мной»). Оба варианта выходят за рамки
    плеера и в прошивках могут вести себя по-разному.
    """
    name = cmd.get("cmd")
    if name == "play":
        return {"command": "play"}
    if name == "pause":
        return {"command": "stop"}  # на колонке stop == пауза
    if name == "next":
        return {"command": "next"}
    if name == "prev":
        return {"command": "prev"}
    if name == "seek":
        return {"command": "rewind", "position": float(cmd.get("position", 0))}
    if name == "volume":
        return {"command": "setVolume", "volume": max(0.0, min(1.0, float(cmd.get("value", 0))))}
    text = str(cmd.get("text") or "").strip()
    if name == "text" and text:
        return {"command": "sendText", "text": text}
    if name == "say" and text:
        return {
            "command": "serverAction",
            "serverActionEventPayload": {
                "type": "server_action",
                "name": "update_form",
                "payload": {
                    "form_update": {
                        "name": "personal_assistant.scenarios.repeat_after_me",
                        "slots": [{"type": "string", "name": "request", "value": text}],
                    },
                    "resubmit": True,
                },
            },
        }
    return None


# --------------------------------------------------------------------------
# Клиент колонки (Glagol)
# --------------------------------------------------------------------------
class Station:
    def __init__(self, hub, session, token, device_id, platform, name, ip=None):
        self.hub = hub
        self.session = session
        self.token = token
        self.device_id = device_id
        self.platform = platform
        self.name = name
        self.fixed_ip = ip
        self.ip = ip
        self.ws = None
        self.conv_token = ""
        self.token_at = 0.0         # когда получен токен колонки (monotonic)
        self.fails = 0              # подряд неудачных подключений: после нескольких ищем колонку заново
        self.lost_at = None         # когда пропала связь: «нет связи» показываем не сразу, а после паузы
        self.established = False    # был ли в этой попытке рабочий WebSocket

    async def run(self):
        delay = RETRY_MIN
        while True:
            self.established = False
            rotate = False
            try:
                rotate = (await self._connect_once()) == "rotate"
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("Нет связи с колонкой: %s", str(e) or type(e).__name__)
            if rotate:          # плановая смена токена: переподключаемся сразу и без «нет связи»
                delay = RETRY_MIN
                continue
            if self.established:
                delay = RETRY_MIN
            else:
                self.fails += 1
                delay = min(max(delay * 2, RETRY_MIN * 2), RETRY_MAX)
            if self.lost_at is None:
                self.lost_at = time.monotonic()
            if time.monotonic() - self.lost_at >= OFFLINE_GRACE:
                await self.hub.update(online=False, playing=False)
            await asyncio.sleep(delay)

    async def _resolve_ip(self):
        """Адрес колонки. Прежний адрес держим, пока он работает: mDNS нужен только для первого поиска
        и после нескольких подряд неудач, иначе любой сбой сети превращался в «колонка не найдена»."""
        if self.fixed_ip:
            self.ip = self.fixed_ip
            return
        if self.ip and self.fails < REDISCOVER_AFTER:
            return
        log.info("Ищу колонку в сети…")
        found = await discover(self.device_id)
        ip = found.get(self.device_id)
        if ip:
            if ip != self.ip:
                log.info("Колонка найдена: %s", ip)
            self.ip = ip
        elif not self.ip:
            raise RuntimeError("колонка не найдена по mDNS (укажите --ip)")
        self.fails = 0

    async def _ensure_token(self):
        if self.conv_token and time.monotonic() - self.token_at < TOKEN_TTL:
            return
        try:
            self.conv_token = await asyncio.wait_for(
                fetch_device_token(self.session, self.token, self.device_id, self.platform), CONNECT_TIMEOUT)
            self.token_at = time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if not self.conv_token:
                raise
            log.warning("Не удалось обновить токен колонки (%s), пробую прежний", str(e) or type(e).__name__)

    async def _connect_once(self):
        """Одно соединение от подключения до обрыва. Возвращает "rotate", если закрыли его для смены токена."""
        await self._resolve_ip()
        await self._ensure_token()
        url = f"wss://{self.ip}:{GLAGOL_PORT}"
        ws = await asyncio.wait_for(
            self.session.ws_connect(url, ssl=False, origin="http://yandex.ru/"), CONNECT_TIMEOUT)
        self.ws = ws
        self.established, self.lost_at, self.fails = True, None, 0
        log.info("Подключено к %s (%s)", self.name or self.device_id, self.ip)
        deadline = self.token_at + TOKEN_TTL
        pinger = asyncio.create_task(self._pinger(ws, deadline))
        try:
            await self.send({"command": "ping"})
            while True:
                try:
                    msg = await ws.receive(timeout=SILENCE)
                except asyncio.TimeoutError:  # соединение «зависло»: колонка молчит, хотя пинги уходят
                    log.info("Колонка молчит %d с, переподключаюсь", SILENCE)
                    break
                if msg.type == WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    log.debug("Glagol: %s", msg.data[:600])
                    st = data.get("state")
                    if st is not None:
                        await self.hub.update(**parse_state(st), name=self.name)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED, WSMsgType.ERROR):
                    break
        finally:
            pinger.cancel()
            self.ws = None
            try:
                await asyncio.wait_for(ws.close(), 3)
            except Exception:
                pass
        return "rotate" if time.monotonic() >= deadline else None

    async def _pinger(self, ws, deadline):
        while not ws.closed:
            await asyncio.sleep(PING_EVERY)
            if time.monotonic() >= deadline:
                await ws.close()  # переподключимся с новым токеном
                return
            try:
                await self.send({"command": "ping"})
            except Exception:
                await ws.close()  # сокет умер: пусть основной цикл увидит закрытие и переподключится
                return

    async def send(self, payload: dict) -> bool:
        ws = self.ws
        if not ws or ws.closed:
            return False
        await ws.send_json({
            "conversationToken": self.conv_token,
            "id": str(uuid.uuid4()),
            "payload": payload,
            "sentTime": int(time.time() * 1000),
        })
        return True

    async def command(self, cmd: dict) -> bool:
        """Отправляет команду колонке. False: команда неизвестна или колонка не подключена."""
        payload = command_payload(cmd)
        return await self.send(payload) if payload else False


def print_devices(devices) -> None:
    print("Колонки аккаунта:")
    for d in devices:
        print(f"  {d.get('name', '?'):24} device_id={d['id']}  platform={d['platform']}")
