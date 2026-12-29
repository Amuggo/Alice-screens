"""Тексты песен: поиск в LRCLIB и разбор формата LRC."""
import re

from aiohttp import ClientSession, ClientTimeout

LRCLIB = "https://lrclib.net/api"
UA = "alice-screens/1.0 (local viewer for Yandex Station)"
LRC_TS = re.compile(r"\[(\d{1,3}):(\d{2}(?:[.:]\d{1,3})?)\]")


def has_lyrics_text(text: str) -> bool:
    """Есть ли в строке реальный текст, а не заглушка вроде «...» или пустые отметки."""
    body = LRC_TS.sub("", text or "")
    return any(ch.isalnum() for ch in body)


def sanitize_synced(lines: list) -> list:
    """Заменяет строки-заглушки («...», «♪») на пустые, сохраняя их таймкоды как паузы."""
    return [[t, text if has_lyrics_text(text) else ""] for t, text in lines]


def parse_lrc(text: str) -> list:
    """'[01:23.45] строка' -> [[83.45, 'строка'], ...]"""
    out = []
    for raw in (text or "").splitlines():
        stamps = LRC_TS.findall(raw)
        if not stamps:
            continue
        line = LRC_TS.sub("", raw).strip()
        for m, sec in stamps:
            out.append([round(int(m) * 60 + float(sec.replace(":", ".")), 2), line])
    out.sort(key=lambda x: x[0])
    return out


def clean_title(title: str) -> str:
    """Убирает «(feat. …)», «[Remastered]», « - Radio Edit»."""
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", title).split(" - ")[0].strip()
    return t or title


async def lrclib_get(session: ClientSession, path: str, **params):
    async with session.get(
        f"{LRCLIB}/{path}", params=params, headers={"User-Agent": UA}, timeout=ClientTimeout(total=10)
    ) as r:
        if r.status == 404:
            return None
        r.raise_for_status()
        return await r.json(content_type=None)


def pick_best(candidates, duration: float):
    best, best_score = None, 1e9
    for c in candidates or []:
        if not (c.get("syncedLyrics") or c.get("plainLyrics") or c.get("instrumental")):
            continue
        diff = abs((c.get("duration") or 0) - duration) if duration else 0
        if duration and diff > 6:
            continue
        score = diff - (3 if c.get("syncedLyrics") else 0)
        if score < best_score:
            best, best_score = c, score
    return best


async def fetch_lyrics(session: ClientSession, artist: str, title: str, duration: float):
    first = re.split(r"\s*(?:,|&|;|\bfeat\.?|\bft\.?)\s*", artist, flags=re.I)[0].strip()
    attempts = []
    for a, t in ((artist, title), (first, title), (first, clean_title(title))):
        if (a, t) not in attempts:
            attempts.append((a, t))
    rec = None
    for a, t in attempts:
        if duration:
            rec = await lrclib_get(session, "get", artist_name=a, track_name=t, duration=int(duration))
        if not rec:
            rec = pick_best(await lrclib_get(session, "search", artist_name=a, track_name=t), duration)
        if rec:
            break
    if not rec:
        return None
    parsed = parse_lrc(rec.get("syncedLyrics") or "")
    synced = sanitize_synced(parsed) if any(has_lyrics_text(line) for _, line in parsed) else None
    plain = rec.get("plainLyrics") or None
    if plain and not has_lyrics_text(plain):
        plain = None
    if not (synced or plain or rec.get("instrumental")):
        return None
    return {"synced": synced, "plain": plain, "instrumental": bool(rec.get("instrumental")), "source": "LRCLIB"}
