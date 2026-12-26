"""Состояние плеера: приведение сырых данных колонки к плоскому виду."""
import re

TRACK_ID = re.compile(r"^\d+(?::\d+)?$")  # id трека Яндекс Музыки; прочие значения playerState.id не берём


def empty_state() -> dict:
    return {
        "online": False,
        "name": "",
        "playing": False,
        "has_track": False,
        "title": "",
        "artist": "",
        "duration": 0.0,
        "progress": 0.0,
        "volume": 0.0,
        "cover": "",
        "alice": "IDLE",
        "key": "",
        "track_id": "",
    }


def parse_state(st: dict) -> dict:
    """Приводит сырое состояние Glagol к плоскому виду для интерфейса."""
    ps = st.get("playerState") or {}
    extra = ps.get("extra") or {}
    cover = extra.get("coverURI") or ""
    if cover:
        cover = cover.replace("%%", "600x600")
        if not cover.startswith("http"):
            cover = "https://" + cover
    title = ps.get("title") or ""
    raw_id = str(ps.get("id") or "")
    return {
        "online": True,
        "playing": bool(st.get("playing")),
        "has_track": bool(title),
        "title": title,
        "artist": ps.get("subtitle") or "",
        "duration": float(ps.get("duration") or 0),
        "progress": float(ps.get("progress") or 0),
        "volume": float(st.get("volume") or 0),
        "cover": cover,
        "alice": st.get("aliceState") or "IDLE",
        "track_id": raw_id if title and TRACK_ID.match(raw_id) else "",
        "key": f"{ps.get('subtitle') or ''}|{title}|{int(float(ps.get('duration') or 0))}" if title else "",
    }
