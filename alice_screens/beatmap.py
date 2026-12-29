"""Офлайн-карта трека: настроение, энергия баса, сильные акценты и припев.

Сервер один раз скачивает mp3 и прогоняет его через ffmpeg: три полосы (низ/середина/верх)
в mono PCM, затем считает энергию по кадрам 40 мс. По ним оцениваются:
  * настроение трека (спокойный / энергичный) — лёгкая линейная модель, обученная на
    размеченной коллекции современных треков (громкость, яркость, плотность переходных
    ударов, динамический контраст и пульс);
  * секции: 0 — без эффектов, 2 — припев/пик (басы, свечение и тряска только здесь);
  * редкие сильные акценты (не каждый удар), чтобы тряска не шла непрерывно.
Готовая карта кэшируется на диске по ключу трека и отдаётся браузеру. Если ffmpeg
недоступен, анализ тихо пропускается — экран вернётся к анализу в реальном времени.
"""
from __future__ import annotations

import array
import hashlib
import json
import logging
import math
import shutil
import subprocess
import sys
import tempfile
from collections import OrderedDict
from pathlib import Path

log = logging.getLogger("alice-screens.beatmap")

VERSION = 6                # версия формата карты (старые кэши игнорируются)
SR = 16000                 # хватает для полос до 8 кГц и лёгкого анализа
STEP = 0.04                # 25 кадров/с: точность 40 мс, клиент интерполирует между кадрами
FRAME = round(SR * STEP)   # 640 сэмплов на кадр
DB_FLOOR = -60.0

# Настроение трека: признаки (в том же порядке, что при обучении) -> вероятность
# «энергичный». Модель обучена на 36 размеченных треках (спокойные баллады/инструментал
# против энергичной поп/рок/рэп/электроники), проверка leave-one-out дала 34/36.
MOOD_KEYS = (
    "full_top75", "hi_mid_top85", "onset_frac4_top85", "contrast_full",
    "r_hi90_top75", "onset_top75", "ac_env", "hi_mid", "full_p50", "onset_frac4",
)
MOOD_MU = (-7.746, -9.7932, 0.1495, 3.0803, 3.7758, 2.0164, 0.41, -11.1338, -10.6771, 0.1652)
MOOD_SD = (2.0526, 3.8184, 0.0593, 2.4859, 2.307, 0.5563, 0.1607, 4.864, 3.7035, 0.0491)
MOOD_W = (0.1006, 0.2187, 0.1329, -0.17562, 0.09326, 0.13258, 0.02809, 0.26938, 0.16424, 0.17524)
MOOD_B = 1.07062
MOOD_THRESHOLD = 0.68     # выше — трек энергичный; спокойные треки не получают эффектов вовсе


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if v < lo else hi if v > hi else v


def _pct(values: list[float], q: float) -> float:
    """Перцентиль (q от 0 до 1) без внешних зависимостей."""
    if not values:
        return 0.0
    xs = sorted(values)
    i = max(0, min(len(xs) - 1, int(round((len(xs) - 1) * q))))
    return xs[i]


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _moving_mean(values: list[float], width: int) -> list[float]:
    """Центрированное скользящее среднее за width кадров (O(n))."""
    n = len(values)
    if n == 0:
        return []
    if width <= 1:
        return list(values)
    pre = [0.0] * (n + 1)
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        pre[i + 1] = acc
    half = width // 2
    out = [0.0] * n
    for i in range(n):
        a = i - half
        b = i + half + 1
        if a < 0:
            a = 0
        if b > n:
            b = n
        out[i] = (pre[b] - pre[a]) / (b - a)
    return out


def _read_pcm(path: Path) -> array.array:
    data = array.array("h")
    with open(path, "rb") as f:
        data.frombytes(f.read())
    if sys.byteorder != "little":
        data.byteswap()
    return data


def _band_db(samples: array.array) -> list[float]:
    n = len(samples) // FRAME
    out = [0.0] * n
    if not n:
        return out
    mv = memoryview(samples)
    scale = 1.0 / (FRAME * 32768.0 * 32768.0)
    for i in range(n):
        base = i * FRAME
        acc = 0
        for v in mv[base:base + FRAME]:
            acc += v * v
        rms = math.sqrt(acc * scale)
        out[i] = 20.0 * math.log10(rms + 1e-9)
    return out


def _rises(levels: list[float], cap: float = 12.0) -> list[float]:
    """Положительные приросты уровня (дБ/кадр), обрезанные сверху от щелчков/тишины."""
    n = len(levels)
    out = [0.0] * n
    prev = levels[0] if n else 0.0
    for i in range(1, n):
        cur = levels[i]
        d = cur - prev
        prev = cur
        if d > 0.0:
            out[i] = cap if d > cap else d
    return out


def _peaks(values: list[float], threshold: float, min_dist: int) -> list[tuple[int, float]]:
    res: list[tuple[int, float]] = []
    n = len(values)
    last = -min_dist
    for i in range(1, n - 1):
        v = values[i]
        if v >= threshold and v >= values[i - 1] and v > values[i + 1] and i - last >= min_dist:
            res.append((i, v))
            last = i
    return res


def _autocorr_best(values: list[float], lmin: int, lmax: int) -> tuple[float, int]:
    n = len(values)
    if n <= lmax + 4:
        return 0.0, 0
    m = _mean(values)
    y = [v - m for v in values]
    var = sum(v * v for v in y) / n
    if var <= 1e-12:
        return 0.0, 0
    best_ac, best_lag = 0.0, 0
    for lag in range(lmin, min(lmax, n - 4) + 1):
        c = 0.0
        for i in range(lag, n):
            c += y[i] * y[i - lag]
        ac = c / ((n - lag) * var)
        if ac > best_ac:
            best_ac, best_lag = ac, lag
    return best_ac, best_lag


def _classify_mood(mid: list[float], high: list[float], full: list[float],
                   onset: list[float], rises_high: list[float],
                   onset_ac: float, onset_lag: int) -> dict:
    n = len(full)
    med = _moving_mean(full, 25)
    q75 = _pct(med, 0.75)
    q85 = _pct(med, 0.85)
    top25 = [i for i in range(n) if med[i] >= q75] or list(range(n))
    top15 = [i for i in range(n) if med[i] >= q85] or top25

    def avg(xs: list[float], idx: list[int]) -> float:
        return sum(xs[i] for i in idx) / len(idx)

    feats = {
        "full_top75": avg(full, top25),
        "hi_mid_top85": avg(high, top15) - avg(mid, top15),
        "onset_frac4_top85": sum(1 for i in top15 if onset[i] >= 4.0) / len(top15),
        "contrast_full": _pct(med, 0.90) - _pct(med, 0.50),
        "r_hi90_top75": _pct([rises_high[i] for i in top25], 0.90),
        "onset_top75": avg(onset, top25),
        "ac_env": onset_ac,
        "hi_mid": _pct(high, 0.50) - _pct(mid, 0.50),
        "full_p50": _pct(full, 0.50),
        "onset_frac4": sum(1 for v in onset if v >= 4.0) / n,
    }
    z = MOOD_B
    for key, mu, sd, w in zip(MOOD_KEYS, MOOD_MU, MOOD_SD, MOOD_W):
        z += w * (feats[key] - mu) / sd
    prob = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))
    tempo = round(60.0 / (onset_lag * STEP), 1) if onset_lag else 0.0
    calm = prob < MOOD_THRESHOLD
    # Уверенность модели управляет силой эффектов: пограничные энергичные треки
    # получают чуть более мягкую тряску/свечение, явно энергичные — полную силу.
    intensity = 0.0 if calm else 0.80 + 0.20 * _clamp((prob - MOOD_THRESHOLD) / (0.92 - MOOD_THRESHOLD))
    return {
        "label": "calm" if calm else "energetic",
        "energy": round(prob, 3),
        "intensity": round(intensity, 3),
        "tempo": tempo,
        "beat": round(onset_ac, 2),
        "calm": calm,
    }


def _beat_grid(env: list[float], lag: int, ac: float) -> tuple[int, int] | None:
    """Фаза пульса: ищем долю периода, на которую приходится максимум онсетов."""
    if lag <= 0 or ac < 0.12 or len(env) < lag * 2:
        return None
    sums = [0.0] * lag
    counts = [0] * lag
    for i, v in enumerate(env):
        k = i % lag
        sums[k] += v
        counts[k] += 1
    means = [sums[k] / counts[k] if counts[k] else 0.0 for k in range(lag)]
    best = max(range(lag), key=lambda k: means[k])
    avg = _mean(means)
    if avg <= 1e-9 or means[best] / avg < 1.12:
        return None
    return best, lag


def _beat_alignment(i: int, grid: tuple[int, int] | None) -> float:
    if not grid:
        return 0.5
    off, lag = grid
    d = abs((i - off) % lag)
    d = min(d, lag - d)
    if d <= 1:
        return 1.0
    if d <= 2:
        return 0.7
    return 0.3


def _build_beat(env: list[float], n: int, lag: int, ac: float) -> list[float]:
    """Редкие сильные акценты: затухающие импульсы на самые заметные удары.

    Пики ранжируются с учётом попадания в сетку пульса (фаза определяется по
    автокорреляции онсетов), затем выбираются с паузой не меньше одного удара,
    чтобы не было двух трясок подряд и постоянного дрожания.
    """
    if not n:
        return []
    peaks = _peaks(env, 1.5, 5)
    if not peaks:
        return [0.0] * n
    strengths = [v for _, v in peaks]
    grid = _beat_grid(env, lag, ac)
    cut = max(1.8, _pct(strengths, 0.58))
    candidates = []
    for i, v in peaks:
        if v >= cut:
            weighted = v * (0.78 + 0.22 * _beat_alignment(i, grid))
            candidates.append((i, v, weighted))
    if not candidates:
        return [0.0] * n
    candidates.sort(key=lambda p: p[2], reverse=True)
    max_count = max(1, int(n * STEP / 0.95))
    min_sep = max(6, lag if grid else 5)
    kept: list[tuple[int, float]] = []
    for i, v, _weighted in candidates:
        if len(kept) >= max_count:
            break
        if any(abs(i - j) < min_sep for j, _ in kept):
            continue
        kept.append((i, v))
    kept.sort(key=lambda p: p[0])
    ref = max(1e-6, _pct(strengths, 0.95))
    peak_map: dict[int, float] = {}
    for i, v in kept:
        val = _clamp(v / ref)
        if val > peak_map.get(i, 0.0):
            peak_map[i] = val
    out = [0.0] * n
    decay = math.exp(-STEP / 0.15)
    cur = 0.0
    for i in range(n):
        cur *= decay
        p = peak_map.get(i)
        if p is not None and p > cur:
            cur = p
        if cur < 0.01:
            cur = 0.0
        out[i] = round(cur, 2)
    return out


def _entry_start(short_full: list[float], full: list[float], onset: list[float],
                 a: int, b: int, prev_end: int) -> int:
    """Подтягивает начало припева назад, к реальному скачку энергии.

    Сглаженный score пересекает порог уже после того, как громкость выросла,
    поэтому начало секции может отставать на 1–2 удара. Ищем в пределах 2.8 с
    до текущей границы самый ранний заметный устойчивый подъём громкости и
    ближайший сильный онсет — эффект включается вместе с первым ударом припева.
    """
    n = len(full)
    if a <= prev_end or a >= n:
        return a
    lo = max(prev_end, a - round(2.8 / STEP))
    hi = min(n - 1, a + round(0.12 / STEP))
    if hi <= lo:
        return a
    plateau_end = min(b, a + max(1, round(1.0 / STEP)))
    plateau = _pct(short_full[a:plateau_end], 0.65)
    # Префиксные суммы для средних по окнам (без лишних проходов по списку).
    pre = [0.0] * (n + 1)
    acc = 0.0
    for i, v in enumerate(short_full):
        acc += v
        pre[i + 1] = acc

    def avg(i: int, j: int) -> float:
        if j <= i:
            return short_full[min(i, n - 1)]
        return (pre[j] - pre[i]) / (j - i)

    rise_n = max(1, round(0.32 / STEP))
    sustain_n = max(1, round(0.90 / STEP))
    low_before = plateau - 3.5
    candles: list[tuple[int, float]] = []
    for t in range(lo, hi + 1):
        after = avg(t, min(n, t + rise_n))
        before = avg(max(0, t - rise_n), t)
        sustained = avg(t, min(n, t + sustain_n))
        # Вход в припев: до скачка было тише, после — устойчиво громко.
        if before >= low_before or sustained < plateau - 5.0:
            continue
        rise = after - before
        if rise > 0.0:
            candles.append((t, rise))
    candidate = None
    if candles:
        best_rise = max(r for _, r in candles)
        need = max(2.2, best_rise * 0.55)
        # Берём самый ранний заметный скачок: иначе поздний повторный подъём
        # внутри того же припева снова сдвинет начало на пару ударов вперёд.
        for t, rise in candles:
            if rise >= need:
                candidate = t
                break
    if candidate is None:
        # Мягкий вариант: первое устойчивое пересечение порога громкости.
        threshold = plateau - 5.0
        for t in range(lo, hi + 1):
            if (short_full[t] >= threshold and short_full[t - 1] < threshold
                    and avg(t, min(n, t + sustain_n)) >= threshold):
                candidate = t
                break
    if candidate is None:
        return a
    candidate = max(prev_end, min(b - 1, candidate))
    w = max(1, round(0.16 / STEP))
    s_lo = max(prev_end, candidate - w)
    s_hi = min(b - 1, candidate + w)
    if s_hi < s_lo:
        return a
    start = max(range(s_lo, s_hi + 1), key=lambda t: onset[t])
    # Если онсет слабый, оставляем границу там, где её нашёл классификатор.
    if onset[start] < 1.2:
        return min(a, candidate)
    return start


def _classify_states(low: list[float], mid: list[float], high: list[float], full: list[float],
                     onset: list[float], mood: dict) -> str:
    """Секции: 0 — без эффектов, 2 — припев/пик (только здесь работают басы и тряска)."""
    n = len(full)
    if not n:
        return ""
    if mood.get("calm"):
        return "0" * n

    def smooth(xs: list[float], width: int) -> list[float]:
        return _moving_mean(xs, width)

    def norm(xs: list[float], lo_q: float, hi_q: float, floor: float) -> list[float]:
        lo = _pct(xs, lo_q)
        hi = _pct(xs, hi_q)
        if hi - lo < floor:
            hi = lo + floor
        return [_clamp((v - lo) / (hi - lo)) for v in xs]

    w = 35  # ~1.4 с: сглаживаем секции, чтобы не дёргать эффекты на каждом такте
    full_s = smooth(full, w)
    upper_s = smooth([0.55 * mid[i] + 0.45 * high[i] for i in range(n)], w)
    low_s = smooth(low, w)
    perc_s = smooth(onset, w)
    nf = norm(full_s, 0.18, 0.95, 1.2)
    nu = norm(upper_s, 0.18, 0.95, 1.5)
    nl = norm(low_s, 0.18, 0.95, 2.0)
    np = norm(perc_s, 0.18, 0.95, 0.6)
    score = [0.30 * nf[i] + 0.36 * nu[i] + 0.12 * nl[i] + 0.22 * np[i] for i in range(n)]
    score = smooth(score, 25)  # ~1 с

    # Верхние ~31% по обобщённой энергии — припев; гистерезис удерживает секцию,
    # пока трек не провалится ниже ~42%.
    enter = _pct(score, 0.69)
    exit_ = _pct(score, 0.58)
    guard_full = _pct(full_s, 0.30)
    guard_up = _pct(upper_s, 0.22)
    arr = [0] * n
    on = False
    for i in range(n):
        ok = full_s[i] >= guard_full and upper_s[i] >= guard_up
        if on:
            if score[i] < exit_ or not ok:
                on = False
        elif score[i] >= enter and ok:
            on = True
        arr[i] = 1 if on else 0

    def segments() -> list[list[int]]:
        out: list[list[int]] = []
        i = 0
        while i < n:
            j = i + 1
            while j < n and arr[j] == arr[i]:
                j += 1
            out.append([i, j, arr[i]])
            i = j
        return out

    # Заполняем короткие паузы (<1.4 с) внутри активного участка.
    min_gap = max(1, round(1.4 / STEP))
    for _ in range(3):
        ss = segments()
        for k in range(1, len(ss) - 1):
            if (ss[k][2] == 0 and ss[k - 1][2] == 1 and ss[k + 1][2] == 1
                    and ss[k][1] - ss[k][0] < min_gap):
                for t in range(ss[k][0], ss[k][1]):
                    arr[t] = 1

    # Убираем слишком короткие всплески (<2.4 с).
    min_len = max(1, round(2.4 / STEP))
    for a, b, lvl in segments():
        if lvl == 1 and b - a < min_len:
            for t in range(a, b):
                arr[t] = 0

    # Начало припева подтягиваем к реальному скачку энергии (до ~2.8 с назад):
    # сглаживание даёт задержку в пару ударов, а эффект должен стартовать с первым.
    short_full = smooth(full, 7)
    prev_end = 0
    for a, b, lvl in [s for s in segments() if s[2] == 1]:
        start = _entry_start(short_full, full, onset, a, b, prev_end)
        if start < a:
            for t in range(start, a):
                arr[t] = 1
        prev_end = b

    # После сдвига начала могли остаться короткие паузы (<1.4 с) между
    # соседними припевами — склеиваем их, чтобы эффект не мигал.
    for _ in range(2):
        ss = segments()
        for k in range(1, len(ss) - 1):
            if (ss[k][2] == 0 and ss[k - 1][2] == 1 and ss[k + 1][2] == 1
                    and ss[k][1] - ss[k][0] < min_gap):
                for t in range(ss[k][0], ss[k][1]):
                    arr[t] = 1

    # Не даём эффектам занимать больше ~42% трека (припев, а не весь трек).
    total = sum(arr)
    cap = int(n * 0.42)
    if total > cap:
        active = sorted((s for s in segments() if s[2] == 1),
                        key=lambda s: sum(score[s[0]:s[1]]) / max(1, s[1] - s[0]))
        for a, b, _lvl in active:
            if total <= cap:
                break
            for t in range(a, b):
                arr[t] = 0
            total -= b - a

    # Границы припева подтягиваем к ближайшему сильному онсету (±0.35 с), чтобы
    # эффект включался/выключался в такт удару, а не посреди слова.
    active_segs = [s for s in segments() if s[2] == 1]
    if active_segs:
        w_start_back = max(1, round(0.12 / STEP))
        w_start_fwd = max(1, round(0.10 / STEP))
        w_end_back = max(1, round(0.12 / STEP))
        w_end_fwd = max(1, round(0.20 / STEP))
        snapped = [0] * n
        for idx, (a, b, _lvl) in enumerate(active_segs):
            prev_end = active_segs[idx - 1][1] if idx > 0 else 0
            next_start = active_segs[idx + 1][0] if idx + 1 < len(active_segs) else n
            s_lo = max(prev_end, a - w_start_back)
            s_hi = min(b - 1, a + w_start_fwd)
            start = max(range(s_lo, s_hi + 1), key=lambda t: onset[t]) if s_hi >= s_lo else a
            e_lo = max(start + 1, b - w_end_back)
            e_hi = min(next_start, b + w_end_fwd)
            end = (max(range(e_lo, e_hi + 1), key=lambda t: onset[t]) + 1
                   if e_hi >= e_lo else b)
            for t in range(start, end):
                snapped[t] = 1
        arr = snapped

    return "".join("2" if x else "0" for x in arr)


def _ensure_section_accents(beat: list[float], onset: list[float], state: str) -> list[float]:
    """Гарантирует свежий акцент на первом сильном ударе каждого припева."""
    n = len(state)
    if len(beat) != n or not n:
        return beat
    out = list(beat)
    decay = math.exp(-STEP / 0.15)
    head = max(1, round(0.32 / STEP))
    fallback = max(1, round(0.48 / STEP))
    tail = max(1, round(0.9 / STEP))
    i = 0
    while i < n:
        if state[i] != "2":
            i += 1
            continue
        j = i + 1
        while j < n and state[j] == "2":
            j += 1
        strong = [t for t in range(i, min(j, i + head + 1)) if onset[t] >= 1.2]
        if strong:
            # Самый первый сильный удар секции: эффект стартует сразу с него,
            # даже если через долю удара есть чуть более громкий акцент.
            peak_i = strong[0]
        else:
            hi = min(j - 1, i + fallback)
            peak_i = max(range(i, hi + 1), key=lambda t: onset[t]) if hi >= i else i
        if onset[peak_i] >= 1.2:
            val = 0.9
            t = peak_i
            end = min(n, peak_i + tail)
            while t < end and val >= 0.02:
                if val > out[t]:
                    out[t] = round(val, 2)
                val *= decay
                t += 1
        i = j
    return out


def _normalize_curve(levels: list[float], power: float = 1.0,
                     lo_q: float = 0.20, hi_q: float = 0.95) -> list[float]:
    lo = _pct(levels, lo_q)
    hi = _pct(levels, hi_q)
    if hi - lo < 4.0:
        hi = lo + 4.0
    out = [0.0] * len(levels)
    for i, v in enumerate(levels):
        x = _clamp((v - lo) / (hi - lo))
        out[i] = round(x ** power, 2)
    return out


def analyze_file(path: Path) -> dict | None:
    """Декодирует файл ffmpeg'ом и возвращает компактную карту трека (или None)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        log.info("ffmpeg не найден — карта трека не построена, останется анализ в реальном времени")
        return None
    with tempfile.TemporaryDirectory(prefix="alice-beatmap-") as td:
        tmp = Path(td)
        low_p, mid_p, high_p = tmp / "low.pcm", tmp / "mid.pcm", tmp / "high.pcm"
        fgraph = (
            "[0:a]aformat=channel_layouts=mono,asplit=3[a][b][c];"
            "[a]highpass=f=35,lowpass=f=180,lowpass=f=180,aresample=16000[low];"
            "[b]highpass=f=180,lowpass=f=2200,aresample=16000[mid];"
            "[c]highpass=f=2200,lowpass=f=8000,aresample=16000[high]"
        )
        cmd = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
            "-filter_complex", fgraph,
            "-map", "[low]", "-f", "s16le", "-ac", "1", "-ar", str(SR), str(low_p),
            "-map", "[mid]", "-f", "s16le", "-ac", "1", "-ar", str(SR), str(mid_p),
            "-map", "[high]", "-f", "s16le", "-ac", "1", "-ar", str(SR), str(high_p),
        ]
        try:
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                 timeout=180, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.info("ffmpeg: анализ не удался (%s)", e)
            return None
        if res.returncode != 0:
            msg = res.stderr.decode("utf-8", "replace").strip().splitlines()
            log.info("ffmpeg: анализ не удался (%s)", msg[-1] if msg else res.returncode)
            return None
        low_db = _band_db(_read_pcm(low_p))
        mid_db = _band_db(_read_pcm(mid_p))
        high_db = _band_db(_read_pcm(high_p))
    n = min(len(low_db), len(mid_db), len(high_db))
    if n < 8:
        return None
    low_db = [max(DB_FLOOR, x) for x in low_db[:n]]
    mid_db = [max(DB_FLOOR, x) for x in mid_db[:n]]
    high_db = [max(DB_FLOOR, x) for x in high_db[:n]]
    full_db = [10.0 * math.log10(10.0 ** (low_db[i] / 10.0)
                                 + 10.0 ** (mid_db[i] / 10.0)
                                 + 10.0 ** (high_db[i] / 10.0)) for i in range(n)]
    rl = _rises(low_db)
    rm = _rises(mid_db)
    rh = _rises(high_db)
    onset = [min(12.0, rl[i]) * 1.0 + min(12.0, rm[i]) * 0.75 + min(12.0, rh[i]) * 0.4
             for i in range(n)]
    base = _moving_mean(onset, 11)
    onset_env = [max(0.0, onset[i] - 0.45 * base[i]) for i in range(n)]
    onset_ac, onset_lag = _autocorr_best(onset_env, 6, 28)
    mood = _classify_mood(mid_db, high_db, full_db, onset, rh, onset_ac, onset_lag)
    beat = _build_beat(onset_env, n, onset_lag, onset_ac)
    state = _classify_states(low_db, mid_db, high_db, full_db, onset, mood)
    beat = _ensure_section_accents(beat, onset, state)
    # Для клиента: полосы приведены к 0..1 по самому треку, чтобы не «залипали» в 1.
    bass = _normalize_curve(low_db, power=1.12, lo_q=0.20, hi_q=0.95)
    mid = _normalize_curve(mid_db, power=1.05, lo_q=0.15, hi_q=0.95)
    high = _normalize_curve(high_db, power=1.05, lo_q=0.15, hi_q=0.95)
    mood_out = {k: v for k, v in mood.items() if k != "calm"}
    return {
        "version": VERSION,
        "step": STEP,
        "duration": round(n * STEP, 2),
        "bass": bass,
        "mid": mid,
        "high": high,
        "beat": beat,
        "state": state,
        "mood": mood_out,
        "active": round(state.count("2") / n, 2),
    }


def describe_beatmap(data: dict, path: Path | None = None) -> str:
    """Короткая человекочитаемая сводка карты трека (для --analyze-track и отладки)."""
    step = float(data.get("step") or STEP)
    state = str(data.get("state") or "")
    n = len(state)
    dur = float(data.get("duration") or n * step)
    mood = data.get("mood") or {}
    label = "энергичный" if mood.get("label") == "energetic" else "спокойный"
    lines: list[str] = []
    if path is not None:
        lines.append(f"Файл: {path}")
    lines.append(f"Длительность: {int(dur // 60)}:{int(dur % 60):02d} ({dur:.1f} с)")
    lines.append(
        f"Настроение: {label} (p={float(mood.get('energy') or 0):.2f}, "
        f"сила={float(mood.get('intensity') or 0):.2f})"
    )
    tempo = float(mood.get("tempo") or 0)
    lines.append(f"Пульс: ~{tempo:.0f} BPM" if tempo else "Пульс: не выражен")
    segments: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if state[i] == "2":
            j = i
            while j < n and state[j] == "2":
                j += 1
            segments.append((i, j))
            i = j
        else:
            i += 1
    active = data.get("active")
    if active is None:
        active = state.count("2") / n if n else 0.0
    tail = f", {len(segments)} шт." if segments else ""
    lines.append(f"Активные секции: {float(active) * 100:.0f}% трека{tail}")
    if segments:
        parts = [
            f"{int(a * step // 60)}:{int(a * step % 60):02d}–{int(b * step // 60)}:{int(b * step % 60):02d}"
            for a, b in segments
        ]
        lines.append("  " + ", ".join(parts))
    beats = data.get("beat") or []
    peaks = sum(
        1 for k in range(1, len(beats) - 1)
        if beats[k] >= 0.15 and beats[k] >= beats[k - 1] and beats[k] > beats[k + 1]
    )
    rate = peaks / dur if dur else 0.0
    lines.append(f"Акцентов: {peaks} (~{rate:.2f}/с)")
    return "\n".join(lines)


class BeatMapCache:
    """Кэш карт в памяти + на диске (по хэшу ключа трека)."""

    def __init__(self, directory: Path, memory_limit: int = 12):
        self.dir = directory
        self.memory_limit = memory_limit
        self.mem: OrderedDict[str, dict] = OrderedDict()

    def _path(self, key: str) -> Path:
        return self.dir / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")

    def _remember(self, key: str, data: dict) -> None:
        self.mem[key] = data
        self.mem.move_to_end(key)
        while len(self.mem) > self.memory_limit:
            self.mem.popitem(last=False)

    def get(self, key: str) -> dict | None:
        if not key:
            return None
        hit = self.mem.get(key)
        if hit is not None:
            if (isinstance(hit, dict) and hit.get("version") == VERSION
                    and hit.get("bass")):
                self.mem.move_to_end(key)
                return hit
            self.mem.pop(key, None)
        p = self._path(key)
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if (not isinstance(data, dict) or data.get("key") != key
                or data.get("version") != VERSION or not data.get("bass")):
            return None
        self._remember(key, data)
        return data

    def put(self, key: str, data: dict) -> None:
        data["key"] = key
        self._remember(key, data)
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            p = self._path(key)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False),
                           encoding="utf-8")
            tmp.replace(p)
            files = sorted(self.dir.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
            for old in files[80:]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except OSError as e:
            log.info("Не удалось сохранить карту трека: %s", e)
