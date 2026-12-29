"""Тексты песен из Яндекс Музыки (неофициальный API, тот же music token, что и для колонки).

Порядок: id трека берётся из состояния колонки и проверяется по названию и длительности; если id
нет или он не подошёл, трек ищется по исполнителю и названию. Любая ошибка здесь не фатальна:
вызывающий код (Hub) откатывается на LRCLIB.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time

from aiohttp import ClientSession, ClientTimeout

from .lyrics import LRC_TS, clean_title, has_lyrics_text, parse_lrc, sanitize_synced

API = "https://api.music.yandex.net"
SIGN_KEY = "p93jhgh689SBReK6ghtw62"          # ключ подписи запросов текстов в клиентах Яндекс Музыки
SIGN_SALT = "XGRlBW9FXlekgbPrRHuSiA"         # соль подписи прямой ссылки на аудиофайл
CLIENT = "YandexMusicAndroid/24023231"
TIMEOUT = ClientTimeout(total=10)
TRACK_ID = re.compile(r"^\d+(?::\d+)?$")      # «12345» или «12345:678» (трек:альбом)
ARTIST_SPLIT = re.compile(r"\s*(?:,|&|;|\bfeat\.?|\bft\.?)\s*", re.I)


def sign(track_id: str, ts: int) -> str:
    digest = hmac.new(SIGN_KEY.encode(), f"{track_id}{ts}".encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def headers(token: str) -> dict:
    return {"Authorization": f"OAuth {token}", "X-Yandex-Music-Client": CLIENT}


def norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", clean_title(text or "").lower())


def matches(track: dict, artist: str, title: str, duration: float) -> bool:
    """Тот ли это трек: название совпадает (или вложено), длительность в пределах 6 секунд, артист знаком."""
    want, got = norm(title), norm(track.get("title") or "")
    if not want or not got or (want != got and want not in got and got not in want):
        return False
    ms = track.get("durationMs") or 0
    if duration and ms and abs(ms / 1000 - duration) > 6:
        return False
    names = [norm(a.get("name") or "") for a in track.get("artists") or []]
    wanted_artist = norm(artist)
    if wanted_artist and any(names) and not any(n and n in wanted_artist for n in names):
        return False
    return True


async def api_get(session: ClientSession, token: str, path: str, **params):
    async with session.get(f"{API}{path}", params=params, headers=headers(token), timeout=TIMEOUT) as r:
        if r.status in (400, 404):      # у трека нет такого текста
            return None
        r.raise_for_status()            # 401/403: токен или подпись, об этом стоит узнать из лога
        return await r.json(content_type=None)


async def get_track(session: ClientSession, token: str, track_id: str):
    async with session.post(f"{API}/tracks", data={"track-ids": track_id}, headers=headers(token),
                            timeout=TIMEOUT) as r:
        r.raise_for_status()
        data = await r.json(content_type=None)
    result = (data or {}).get("result") or []
    return result[0] if result else None


async def search_track(session: ClientSession, token: str, artist: str, title: str, duration: float):
    first = ARTIST_SPLIT.split(artist or "")[0].strip()
    data = await api_get(session, token, "/search", text=f"{first} {clean_title(title)}".strip(),
                         type="track", page=0)
    tracks = ((((data or {}).get("result") or {}).get("tracks")) or {}).get("results") or []
    hit = next((t for t in tracks if matches(t, artist, title, duration)), None)
    return str(hit["id"]) if hit else None


async def download_lyrics(session: ClientSession, token: str, track_id: str, fmt: str):
    ts = int(time.time())
    info = await api_get(session, token, f"/tracks/{track_id}/lyrics",
                         format=fmt, timeStamp=ts, sign=sign(track_id, ts))
    url = (((info or {}).get("result")) or {}).get("downloadUrl")
    if not url:
        return None
    async with session.get(url, timeout=TIMEOUT) as r:
        if r.status != 200:
            return None
        return await r.text()


async def fetch_yandex_lyrics(session: ClientSession, token: str, artist: str, title: str,
                              duration: float, track_id: str = ""):
    """Возвращает словарь как fetch_lyrics (synced, plain, instrumental, source) или None."""
    tid = None
    if TRACK_ID.match(track_id or ""):
        candidate = track_id.split(":")[0]
        track = await get_track(session, token, candidate)
        if track and matches(track, artist, title, duration):
            tid = candidate
    if not tid:
        tid = await search_track(session, token, artist, title, duration)
    if not tid:
        return None

    synced = plain = None
    text = await download_lyrics(session, token, tid, "LRC")
    if text:
        parsed = parse_lrc(text)
        # У части треков (обычно с нецензурной лексикой) Яндекс отдаёт вместо текста
        # заглушку «...». Считаем её отсутствием текста, чтобы сработал запасной LRCLIB.
        if any(has_lyrics_text(line) for _, line in parsed):
            synced = sanitize_synced(parsed)
        elif not LRC_TS.search(text) and has_lyrics_text(text):
            plain = text.strip()
    if not (synced or plain):
        text = await download_lyrics(session, token, tid, "TEXT")
        candidate = (text or "").strip()
        plain = candidate if has_lyrics_text(candidate) else None
    if not (synced or plain):
        return None
    if synced and not plain:
        plain = "\n".join(line for _, line in synced if line)
    return {"synced": synced, "plain": plain, "instrumental": False, "source": "Яндекс Музыка"}


async def get_audio_url(session: ClientSession, token: str, artist: str, title: str,
                        duration: float, track_id: str = "") -> str | None:
    """Прямая ссылка на mp3 того же трека (для спектрограммы по реальному звуку).

    Ссылка живёт около минуты, поэтому прокси сервера запрашивает её заново по мере надобности.
    Возвращает None, если трек не найден, токен не подходит или Яндекс не отдал файл.
    """
    tid = None
    if TRACK_ID.match(track_id or ""):
        tid = track_id.split(":")[0]
    else:
        tid = await search_track(session, token, artist, title, duration)
    if not tid:
        return None

    async with session.get(f"{API}/tracks/{tid}/download-info", headers=headers(token), timeout=TIMEOUT) as r:
        if r.status != 200:
            return None
        data = await r.json(content_type=None)
    infos = (data or {}).get("result") or []
    # нужен полный трек в mp3; 192 кбит/с достаточно для спектра и экономит трафик
    mp3 = [i for i in infos if i.get("codec") == "mp3" and not i.get("preview")]
    if not mp3:
        return None
    info = next((i for i in mp3 if i.get("bitrateInKbps") == 192), mp3[0])
    info_url = info.get("downloadInfoUrl")
    if not info_url:
        return None

    async with session.get(info_url, headers=headers(token), timeout=TIMEOUT) as r:
        if r.status != 200:
            return None
        xml = await r.text()
    host = re.search(r"<host>(.*?)</host>", xml)
    path = re.search(r"<path>(.*?)</path>", xml)
    ts = re.search(r"<ts>(.*?)</ts>", xml)
    salt = re.search(r"<s>(.*?)</s>", xml)
    if not (host and path and ts and salt):
        return None
    p = path.group(1)
    sign = hashlib.md5((SIGN_SALT + p[1:] + salt.group(1)).encode("UTF-8"), usedforsecurity=False).hexdigest()
    return f"https://{host.group(1)}/get-mp3/{sign}/{ts.group(1)}{p}"
