"""Демо-режим: имитация колонки, чтобы посмотреть интерфейс без железа."""
import asyncio
import time
from urllib.parse import quote

DEMO_LYRICS = {
    "Ночной маршрут": [
        "Фонари считают шаги по мокрому асфальту",
        "Город дышит тише, чем вчера",
        "Я иду по линии, где кончается усталость",
        "И начинается дорога до утра",
        "",
        "Свет в окне — как маленькая станция",
        "Кто-то ждёт, а кто-то уезжает",
        "Пусть ночной маршрут не кончается",
        "Пока сердце помнит, куда ехать",
    ],
    "Тихий свет": [
        "Тихий свет на краю подоконника",
        "Чай остыл, но в комнате тепло",
        "Мы не говорим — и это тоже разговор",
        "Всё, что было важно, — здесь, со мной",
        "",
        "Пусть за стеной шумит чужая осень",
        "Я оставлю лампу до утра",
        "",
        "Тихий свет — и больше ничего не надо",
        "Только чтобы ты была рядом",
    ],
    "Дорога домой": [
        "За поворотом гаснут огни",
        "Я считаю километры до тебя",
        "Каждый знак говорит: ещё немного",
        "И дорога выводит к твоему окну",
        "",
        "Домой, где горит тёплый свет",
        "Где меня ждут, даже если я далеко",
        "Домой — сквозь дождь и туман",
        "Домой, где осталось моё сердце",
    ],
}


FONT = "Segoe UI, DejaVu Sans, Ubuntu, sans-serif"


def _cover_svg(body: str) -> str:
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 600">' + body + '</svg>')
    return "data:image/svg+xml;charset=utf-8," + quote(svg, safe="")


# Обложки для демо-треков: рисованные SVG-постеры, чтобы без колонки экран выглядел как с настоящими обложками
DEMO_COVERS = {
    "Ночной маршрут": _cover_svg(f'''
<defs>
  <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#100d2e"/><stop offset=".55" stop-color="#3b1d6e"/><stop offset="1" stop-color="#8f3f8c"/>
  </linearGradient>
  <radialGradient id="moon" cx=".5" cy=".5" r=".5">
    <stop offset="0" stop-color="#fff3d6" stop-opacity=".55"/><stop offset=".6" stop-color="#ffcf8a" stop-opacity=".22"/><stop offset="1" stop-color="#ffb36b" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="road" x1="0" y1="1" x2="0" y2="0">
    <stop offset="0" stop-color="#0b0a16"/><stop offset="1" stop-color="#241a3c"/>
  </linearGradient>
</defs>
<rect width="600" height="600" fill="url(#g)"/>
<circle cx="430" cy="150" r="170" fill="url(#moon)"/>
<circle cx="430" cy="150" r="70" fill="#ffe9b8"/>
<circle cx="404" cy="128" r="11" fill="#f0cc85" opacity=".55"/><circle cx="452" cy="170" r="15" fill="#f0cc85" opacity=".45"/><circle cx="446" cy="120" r="6" fill="#f0cc85" opacity=".5"/>
<g fill="#ffffff"><circle cx="70" cy="90" r="2.2" opacity=".7"/><circle cx="140" cy="150" r="1.6" opacity=".55"/><circle cx="228" cy="70" r="2" opacity=".6"/><circle cx="300" cy="130" r="1.5" opacity=".45"/><circle cx="520" cy="80" r="1.8" opacity=".6"/><circle cx="566" cy="220" r="1.5" opacity=".45"/><circle cx="96" cy="232" r="1.4" opacity=".4"/></g>
<g fill="#140f2c"><rect x="20" y="330" width="74" height="180"/><rect x="104" y="286" width="62" height="224"/><rect x="176" y="352" width="84" height="158"/><rect x="270" y="306" width="58" height="204"/><rect x="474" y="320" width="70" height="190"/><rect x="552" y="368" width="52" height="142"/></g>
<g fill="#ffd38a" opacity=".85"><rect x="40" y="356" width="10" height="12"/><rect x="62" y="356" width="10" height="12"/><rect x="40" y="386" width="10" height="12"/><rect x="122" y="312" width="10" height="12"/><rect x="142" y="312" width="10" height="12"/><rect x="122" y="344" width="10" height="12"/><rect x="200" y="378" width="10" height="12"/><rect x="226" y="378" width="10" height="12"/><rect x="288" y="336" width="10" height="12"/><rect x="308" y="336" width="10" height="12"/><rect x="494" y="348" width="10" height="12"/><rect x="516" y="348" width="10" height="12"/><rect x="494" y="380" width="10" height="12"/></g>
<path d="M250 600 C 265 520, 330 470, 300 400 L 320 400 C 348 470, 380 520, 400 600 Z" fill="url(#road)"/>
<path d="M304 600 C 310 540, 322 480, 312 420" stroke="#ffcf8a" stroke-width="5" stroke-linecap="round" stroke-dasharray="4 22" fill="none" opacity=".9"/>
<g stroke="#ffb56b" stroke-width="3" stroke-linecap="round" opacity=".8"><path d="M282 420 v-46"/><path d="M338 420 v-46" opacity=".45"/></g>
<circle cx="282" cy="372" r="7" fill="#ffd38a"/><circle cx="338" cy="372" r="5" fill="#ffd38a" opacity=".45"/>
<text x="42" y="520" font-family="{FONT}" font-size="40" font-weight="700" fill="#ffffff">Ночной маршрут</text>
<text x="44" y="556" font-family="{FONT}" font-size="22" fill="#ffffff" opacity=".72">Пример Артист</text>
'''),
    "Тихий свет": _cover_svg(f'''
<defs>
  <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#2b1826"/><stop offset=".5" stop-color="#8f4a44"/><stop offset="1" stop-color="#e9a15f"/>
  </linearGradient>
  <radialGradient id="lamp" cx=".5" cy=".5" r=".5">
    <stop offset="0" stop-color="#fff7dc"/><stop offset=".35" stop-color="#ffd98f" stop-opacity=".85"/><stop offset="1" stop-color="#ffb866" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="shade" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#ffe2a6"/><stop offset="1" stop-color="#e58f52"/>
  </linearGradient>
</defs>
<rect width="600" height="600" fill="url(#g)"/>
<rect x="380" y="70" width="160" height="190" rx="8" fill="#1a1224" opacity=".5"/>
<rect x="392" y="82" width="136" height="166" rx="4" fill="#2c3a5e"/>
<path d="M392 82 h136 v166 h-136 z" fill="#0e1322" opacity=".35"/>
<g stroke="#ffe9b8" stroke-width="3" opacity=".8"><path d="M460 82 v166 M392 165 h136"/></g>
<g fill="#ffe9b8" opacity=".8"><circle cx="422" cy="118" r="2"/><circle cx="500" cy="104" r="1.6"/><circle cx="486" cy="210" r="1.8"/><circle cx="424" cy="220" r="1.4"/></g>
<circle cx="190" cy="250" r="210" fill="url(#lamp)"/>
<path d="M150 210 L 230 210 L 262 280 L 118 280 Z" fill="url(#shade)"/>
<rect x="184" y="280" width="12" height="120" rx="4" fill="#2a1a22"/>
<ellipse cx="190" cy="404" rx="70" ry="12" fill="#1a1018" opacity=".45"/>
<rect x="100" y="398" width="180" height="10" rx="5" fill="#3a2430"/>
<path d="M120 398 h60 v-42 a30 30 0 0 1 60 0 v42 z" fill="#f4e4d0" opacity=".14"/>
<path d="M320 480 q 40 -20 80 0 t 80 0" stroke="#ffd9a8" stroke-width="4" stroke-linecap="round" fill="none" opacity=".35"/>
<text x="42" y="520" font-family="{FONT}" font-size="44" font-weight="700" fill="#fff8ee">Тихий свет</text>
<text x="44" y="556" font-family="{FONT}" font-size="22" fill="#fff8ee" opacity=".75">Группа Образец</text>
'''),
    "Дорога домой": _cover_svg(f'''
<defs>
  <linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#0b1f3a"/><stop offset=".55" stop-color="#1d5a78"/><stop offset=".8" stop-color="#e08a63"/><stop offset="1" stop-color="#f6b26b"/>
  </linearGradient>
  <radialGradient id="sun" cx=".5" cy=".5" r=".5">
    <stop offset="0" stop-color="#fff1c9"/><stop offset=".45" stop-color="#ffc37a" stop-opacity=".85"/><stop offset="1" stop-color="#ff9a6b" stop-opacity="0"/>
  </radialGradient>
</defs>
<rect width="600" height="600" fill="url(#g)"/>
<circle cx="300" cy="430" r="170" fill="url(#sun)"/>
<circle cx="300" cy="430" r="58" fill="#fff0c4"/>
<path d="M0 470 C 110 420, 190 452, 290 470 C 390 488, 480 440, 600 462 L 600 600 L 0 600 Z" fill="#12324a" opacity=".9"/>
<path d="M0 512 C 130 480, 240 530, 360 512 C 460 498, 540 520, 600 506 L 600 600 L 0 600 Z" fill="#0c2235"/>
<path d="M286 600 C 292 560, 300 520, 300 470 L 312 470 C 316 520, 336 560, 356 600 Z" fill="#1e3d52"/>
<path d="M300 600 C 302 560, 303 520, 305 476" stroke="#ffe2ad" stroke-width="5" stroke-linecap="round" stroke-dasharray="4 20" fill="none" opacity=".9"/>
<g fill="#ffffff"><circle cx="84" cy="96" r="2" opacity=".7"/><circle cx="180" cy="62" r="1.6" opacity=".55"/><circle cx="470" cy="90" r="2" opacity=".6"/><circle cx="540" cy="160" r="1.5" opacity=".45"/><circle cx="130" cy="200" r="1.4" opacity=".4"/></g>
<g fill="#0b1f33" opacity=".85"><path d="M60 470 l16 -46 l16 46 z"/><path d="M86 474 l20 -58 l20 58 z"/><path d="M480 468 l18 -50 l18 50 z"/><path d="M512 472 l14 -40 l14 40 z"/></g>
<text x="42" y="520" font-family="{FONT}" font-size="40" font-weight="700" fill="#ffffff">Дорога домой</text>
<text x="44" y="556" font-family="{FONT}" font-size="22" fill="#ffffff" opacity=".75">Демо Квартет</text>
'''),
}


def demo_lyrics(title: str, duration: float):
    lines = DEMO_LYRICS.get(title)
    if not lines:
        return None
    start, step = 12.0, max(3.0, (duration - 30) / len(lines))
    return {
        "synced": [[round(start + i * step, 2), t] for i, t in enumerate(lines)],
        "plain": "\n".join(lines), "instrumental": False, "source": "демо",
    }


class DemoStation:
    TRACKS = [
        ("Ночной маршрут", "Пример Артист", 212),
        ("Тихий свет", "Группа Образец", 187),
        ("Дорога домой", "Демо Квартет", 245),
    ]

    def __init__(self, hub):
        self.hub = hub
        self.i = 0
        self.progress = 0.0
        self.playing = True
        self.volume = 0.5
        self.script, self.script_t0 = (), 0.0  # имитация Алисы: что она «делает» и с какого момента

    SCRIPTS = {
        "text": (("LISTENING", 1.2), ("BUSY", 1.6), ("SPEAKING", 3.0)),
        "say": (("SPEAKING", 3.5),),
    }

    def _alice(self):
        t = time.monotonic() - self.script_t0
        for state, length in self.script:
            if t < length:
                return state
            t -= length
        return "IDLE"

    def _state(self):
        title, artist, dur = self.TRACKS[self.i]
        return dict(
            online=True, name="Демо-колонка", playing=self.playing, has_track=True,
            title=title, artist=artist, duration=float(dur),
            progress=round(self.progress, 1), volume=self.volume, cover=DEMO_COVERS.get(title, ""), alice=self._alice(),
            key=f"{artist}|{title}|{dur}",
        )

    async def run(self):
        while True:
            if self.playing:
                self.progress += 1
                if self.progress >= self.TRACKS[self.i][2]:
                    self.i = (self.i + 1) % len(self.TRACKS)
                    self.progress = 0
            await self.hub.update(**self._state())
            await asyncio.sleep(1)

    async def command(self, cmd: dict) -> bool:
        name = cmd.get("cmd")
        if name in self.SCRIPTS:
            self.script, self.script_t0 = self.SCRIPTS[name], time.monotonic()
        elif name == "play":
            self.playing = True
        elif name == "pause":
            self.playing = False
        elif name == "next":
            self.i, self.progress = (self.i + 1) % len(self.TRACKS), 0
        elif name == "prev":
            self.i, self.progress = (self.i - 1) % len(self.TRACKS), 0
        elif name == "seek":
            self.progress = float(cmd.get("position", 0))
        elif name == "volume":
            self.volume = max(0.0, min(1.0, float(cmd.get("value", 0))))
        await self.hub.update(**self._state())
        return True
