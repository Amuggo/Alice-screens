const $ = s => document.querySelector(s);
/* ?overlay=1 — страницу открыла desktop-оболочка: прозрачный фон, только экран ожидания */
const PARAMS = new URLSearchParams(location.search);
const OVERLAY = PARAMS.has('overlay');
/* ?widget=1 — окно-виджет на рабочем столе: компактная раскладка и облегчённая отрисовка (widget.css) */
const WIDGET = PARAMS.has('widget');
if (WIDGET) document.documentElement.dataset.widget = '1';
/* ?id=... — постоянный идентификатор экрана: окно приложения не копит новые экраны при каждом запуске */
const FIXED_ID = PARAMS.get('id');
/* окно приложения GTK/WebKit (alice_screens.window): в нём свои правила — курсор, F11, заголовок */
const IS_WINDOW = FIXED_ID === 'alice-window' && !WIDGET && !OVERLAY;
const stage = $('#stage'), seek = $('#seek'), vol = $('#vol');
let st = null, base = 0, recvAt = 0, dragging = false, volTouched = 0, volSent = 0;
let ws, retry = 0, curCover = null;

const fmt = s => {
  s = Math.max(0, Math.floor(s || 0));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
};
const ALICE = {LISTENING: 'Алиса слушает', SPEAKING: 'Алиса отвечает', BUSY: 'Алиса думает'};

/* идентификатор экрана: хранится в браузере, по нему сервер помнит настройки */
const DID = (() => {
  if (OVERLAY || FIXED_ID) return FIXED_ID || 'alice-pc';
  try {
    let v = localStorage.getItem('alice.display');
    if (!v) { v = [...crypto.getRandomValues(new Uint8Array(5))].map(b => b.toString(16).padStart(2, '0')).join(''); localStorage.setItem('alice.display', v); }
    return v;
  } catch (e) { return 'tmp' + Math.random().toString(16).slice(2, 10); }
})();
const KIND = (() => {
  if (OVERLAY) return 'desktop';
  if (WIDGET) return 'widget';
  if (IS_WINDOW) return 'window';
  const ua = navigator.userAgent;
  if (/iPad|Tablet/i.test(ua)) return 'tablet';
  if (/iPhone|Android.+Mobile|Mobile/i.test(ua) || Math.min(screen.width, screen.height) < 600) return 'phone';
  return 'desktop';
})();
/* настройки этого экрана приходят с сервера (меняются в панели управления) */
let cfg = {mode: 'auto', lyrics: true, idle_after_pause: 0, viz: 'both', clock: {seconds: false, h24: true, date: true}};
let pausedSince = 0;

function connect() {
  ws = new WebSocket((location.protocol === 'https:' ? 'wss' : 'ws') + '://' + location.host + '/ws/display?id=' + DID + '&kind=' + KIND + '&screen=' + innerWidth + 'x' + innerHeight);
  ws.onopen = () => { retry = 0; send({cmd: 'size', screen: innerWidth + 'x' + innerHeight}); };
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.type === 'state') { st = m.state; base = st.progress; recvAt = performance.now(); render(); }
    else if (m.type === 'lyrics') { lyr = m; buildLyrics(); applyView(); }
    else if (m.type === 'settings') {
      cfg = {...cfg, ...m.settings, clock: {...cfg.clock, ...(m.settings.clock || {})}};
      manual = null; lastAuto = null; applyView(); applyIdle(); tickClock(); VIZ.sync();
    }
    else if (m.type === 'reload') location.reload();
  };
  ws.onclose = () => {
    st = null; render();
    setTimeout(connect, Math.min(5000, 500 * ++retry));
  };
}
const send = o => { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); };

// перезапуск CSS-анимации на элементе (класс снимаем, пересчитываем стили, ставим заново)
function replay(el, cls) {
  if (!el) return;
  el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls);
}

/* поле, в котором печатают текст: там горячие клавиши не перехватываем.
   Ползунки (range) не считаются — им отдаём только стрелки, остальное работает как обычно */
const typing = e => !!(e.target && e.target.matches && e.target.matches('textarea, select, [contenteditable], input:not([type=range])'));
const onRange = e => !!(e.target && e.target.matches && e.target.matches('input[type=range]'));

const cssUrl = u => 'url("' + String(u).replace(/["\\\n\r]/g, c => '\\' + c) + '")';
/* цвет кольца: доминирующий цвет обложки, смешанный с фирменным акцентом */
const ACCENT = [182, 144, 255];
function updateRingColor(url) {
  const root = document.documentElement;
  root.style.removeProperty('--ring');
  if (!url) return;
  const img = new Image();
  img.crossOrigin = 'anonymous';
  img.onload = () => {
    try {
      const c = document.createElement('canvas');
      c.width = c.height = 24;
      const g = c.getContext('2d', {willReadFrequently: true});
      g.drawImage(img, 0, 0, 24, 24);
      const d = g.getImageData(0, 0, 24, 24).data;
      let r = 0, gr = 0, b = 0, n = 0;
      for (let i = 0; i < d.length; i += 4) {
        if (d[i + 3] < 128) continue;
        const lum = d[i] * .299 + d[i + 1] * .587 + d[i + 2] * .114;
        if (lum < 16 || lum > 242) continue;  // пропускаем белое/чёрное
        r += d[i]; gr += d[i + 1]; b += d[i + 2]; n++;
      }
      if (!n) return;
      r /= n; gr /= n; b /= n;
      const k = .55;  // немного акцента, чтобы всегда попадать в палитру интерфейса
      root.style.setProperty('--ring',
        `rgb(${Math.round(r * k + ACCENT[0] * (1 - k))},${Math.round(gr * k + ACCENT[1] * (1 - k))},${Math.round(b * k + ACCENT[2] * (1 - k))})`);
    } catch (e) { root.style.removeProperty('--ring'); }
  };
  img.src = url;
}
function setCover(url) {
  if (url === curCover) return;
  const first = curCover === null;
  curCover = url;
  const root = document.documentElement;
  if (url) root.style.setProperty('--cover', cssUrl(url));
  else root.style.removeProperty('--cover');
  updateRingColor(url);
  document.querySelector('.art').classList.toggle('has-cover', !!url);
  if (!first && url) replay(document.querySelector('.cover'), 'swap');
}

function render() {
  const online = !!(st && st.online);
  stage.classList.toggle('offline', !online);
  $('#conn').classList.toggle('offline', !online);
  $('#connText').textContent = online ? (st.name || 'Яндекс Станция') : 'Нет связи со станцией';

  const has = online && st.has_track;
  const playing = online && st.playing;
  stage.classList.toggle('playing', playing);
  document.body.classList.toggle('is-playing', playing);
  $('#title').textContent = has ? st.title : 'Ничего не играет';
  $('#artist').textContent = has ? st.artist : (online ? 'Скажите: «Алиса, включи музыку»' : 'Проверьте, что колонка включена и в одной сети с компьютером');
  document.title = has ? st.title + (st.artist ? ' — ' + st.artist : '') : (IS_WINDOW ? 'Alice Screens' : 'Алиса');
  setCover(has ? st.cover : '');
  const sig = has ? st.key : '';
  if (sig !== builtSig) {
    if (builtSig !== null && sig) replay(document.querySelector('.meta .txt'), 'swap');
    builtSig = sig; buildLyrics();
  }

  const a = online ? st.alice : 'IDLE';
  document.body.dataset.alice = a;
  $('#aliceText').textContent = ALICE[a] || '';

  const live = !(has && st.duration > 0);
  stage.classList.toggle('live', live);
  seek.max = has && st.duration > 0 ? st.duration : 100;
  $('#tAll').textContent = live ? '' : fmt(st.duration);

  if (online && Date.now() - volTouched > 1200) { vol.value = st.volume; setVolFill(st.volume); }
  applyView();
  applyIdle();
  VIZ.sync();
}

const RING = 2 * Math.PI * 48;  // длина окружности прогресс-кольца вокруг обложки
let ringEl = null;
function updateRing(frac) {
  if (!ringEl) ringEl = $('#ringFg');
  if (!ringEl) return;
  const f = Math.max(0, Math.min(1, frac || 0));
  ringEl.style.strokeDashoffset = (RING * (1 - f)).toFixed(1);
}

function tick() {
  if (!st || dragging) return;
  let pos = base;
  if (st.playing) pos += (performance.now() - recvAt) / 1000;
  if (st.duration > 0) pos = Math.min(pos, st.duration);
  seek.value = pos;
  seek.style.setProperty('--p', (st.duration > 0 ? pos / st.duration * 100 : 0) + '%');
  $('#tNow').textContent = st.has_track ? fmt(pos) : '0:00';
  updateRing(st.has_track && st.duration > 0 ? pos / st.duration : 0);
  syncLyrics(pos);
  VIZ.sync();
}
setInterval(tick, 250);

seek.addEventListener('input', () => {
  dragging = true;
  seek.style.setProperty('--p', (seek.value / seek.max * 100) + '%');
  $('#tNow').textContent = fmt(+seek.value);
  updateRing(+seek.value / +seek.max);
});
seek.addEventListener('change', () => {
  send({cmd: 'seek', position: +seek.value});
  base = +seek.value; recvAt = performance.now();
  dragging = false;
  VIZ.seek(+seek.value);
});
const setVolFill = v => vol.style.setProperty('--p', Math.max(0, Math.min(1, +(v || 0))) * 100 + '%');
vol.addEventListener('input', () => {
  volTouched = Date.now();
  setVolFill(vol.value);
  if (Date.now() - volSent > 120) { volSent = Date.now(); send({cmd: 'volume', value: +vol.value}); }
});
vol.addEventListener('change', () => { setVolFill(vol.value); send({cmd: 'volume', value: +vol.value}); });

function toggle() {
  if (!st || !st.online) return;
  send({cmd: st.playing ? 'pause' : 'play'});
  base += st.playing ? (performance.now() - recvAt) / 1000 : 0;
  recvAt = performance.now();
  st.playing = !st.playing; render();
}
$('#toggle').onclick = toggle;
$('#prev').onclick = () => send({cmd: 'prev'});
$('#next').onclick = () => send({cmd: 'next'});
addEventListener('keydown', e => {
  if (OVERLAY || typing(e)) return;
  const range = onRange(e);
  if (e.code === 'Space') { e.preventDefault(); toggle(); }
  if (!range && e.code === 'ArrowRight') send({cmd: 'next'});
  if (!range && e.code === 'ArrowLeft') send({cmd: 'prev'});
});

/* текст песни */
let lyr = null, lines = [], curLine = -1, userScrollUntil = 0, lyrMode = false, builtSig = null, depthLo = 0, depthHi = -1;
const scroller = $('#scroller');

function buildLyrics() {
  const box = $('#lines');
  box.textContent = ''; lines = []; curLine = -1; depthLo = 0; depthHi = -1;
  scroller.classList.remove('plain');
  $('#lsrc').textContent = '';
  const note = t => { const d = document.createElement('div'); d.className = 'note'; d.textContent = t; box.appendChild(d); };
  if (!st || !st.online || !st.has_track) return note('Включите музыку, и текст появится здесь');
  if (!lyr || lyr.key !== st.key || lyr.status === 'loading') return note('Ищу текст…');
  if (lyr.status === 'error') return note('Не удалось загрузить текст. Проверьте интернет на компьютере с плеером');
  if (lyr.instrumental) return note('Инструментальный трек, слов нет');
  if (lyr.status !== 'ok') return note('Текст для этого трека не найден');
  if (lyr.synced) {
    lyr.synced.forEach(([t, text]) => {
      const p = document.createElement('div');
      p.className = 'l' + (text ? '' : ' gap');
      p.textContent = text; p.dataset.t = t;
      if (text) p.onclick = () => seekTo(t);
      box.appendChild(p); lines.push(p);
    });
  } else {
    scroller.classList.add('plain');
    (lyr.plain || '').split('\n').forEach(text => {
      const p = document.createElement('div'); p.className = 'l'; p.textContent = text || '\u00a0'; box.appendChild(p);
    });
  }
  $('#lsrc').textContent = 'Текст: ' + lyr.source;
}
/* data-d: расстояние строки от текущей (1..6), по нему CSS делает дальние строки тусклее и мягче */
function setDepth(idx) {
  for (let i = depthLo; i <= depthHi; i++) if (lines[i]) delete lines[i].dataset.d;
  depthLo = Math.max(0, idx - 6); depthHi = Math.min(lines.length - 1, idx + 6);
  for (let i = depthLo; i <= depthHi; i++) {
    const d = Math.abs(i - idx);
    if (d > 0) lines[i].dataset.d = d;
  }
}
function seekTo(t) { send({cmd: 'seek', position: t}); base = t; recvAt = performance.now(); }
function syncLyrics(pos) {
  if (!lyrMode || !lines.length) return;
  let idx = -1;
  for (let i = 0; i < lines.length; i++) { if (+lines[i].dataset.t <= pos + 0.3) idx = i; else break; }
  if (idx === curLine) return;
  if (curLine >= 0) lines[curLine].classList.remove('cur');
  curLine = idx;
  setDepth(idx);
  if (idx < 0) return;
  const el = lines[idx];
  el.classList.add('cur');
  if (Date.now() > userScrollUntil) {
    const top = el.offsetTop - scroller.clientHeight / 2 + el.offsetHeight / 2;
    scroller.scrollTo({top, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
  }
}
let userTimer = 0;
['wheel', 'touchmove'].forEach(ev => scroller.addEventListener(ev, () => {
  userScrollUntil = Date.now() + 4000;
  scroller.classList.add('user');  // пока листаете вручную, строки чёткие
  clearTimeout(userTimer); userTimer = setTimeout(() => scroller.classList.remove('user'), 4000);
}, {passive: true}));
const hasTrack = () => !!(st && st.online && st.has_track);
const lyrAvail = () => cfg.lyrics && hasTrack() && !!lyr && lyr.key === st.key && lyr.status === 'ok' && !lyr.instrumental && !!(lyr.synced || lyr.plain);
const lyrLoading = () => cfg.lyrics && hasTrack() && (!lyr || lyr.key !== st.key || lyr.status === 'loading');
/* Текст показывается только когда он найден. Нет текста: обычный плеер без кнопки. */
function applyView() {
  const avail = lyrAvail(), loading = lyrLoading();
  const show = lyrMode && (avail || (loading && stage.classList.contains('lyr')));
  stage.classList.toggle('lyr', show);
  const btn = $('#lyrBtn');
  btn.classList.toggle('off', !(avail || loading));
  btn.setAttribute('aria-pressed', String(show));
  tick();
}
function setLyr(on) {
  lyrMode = on;
  try { localStorage.setItem('lyr', on ? '1' : '0'); } catch (e) {}
  userScrollUntil = 0; curLine = -1; applyView();
}
const toggleLyr = () => { if (lyrAvail() || lyrLoading()) setLyr(!stage.classList.contains('lyr')); };
$('#lyrBtn').onclick = toggleLyr;
document.querySelector('.art').onclick = () => { if (lyrAvail() || lyrLoading()) setLyr(true); };
addEventListener('keydown', e => { if (!OVERLAY && !typing(e) && e.code === 'KeyL') toggleLyr(); });
try { lyrMode = localStorage.getItem('lyr') === '1'; } catch (e) {}

/* экран ожидания */
let manual = null, lastAuto = null, quietTimer = 0, wake = null, wasIdle = false;
const idleBox = $('#clockbox');
const isAuto = () => {
  if (!(st && st.online && st.has_track)) return true;  // нет колонки или трека
  return cfg.idle_after_pause > 0 && pausedSince > 0 && Date.now() - pausedSince > cfg.idle_after_pause * 1000;
};
const baseIdle = () => cfg.mode === 'idle' || (cfg.mode === 'auto' && isAuto());
const idleShown = () => manual === 'idle' ? true : manual === 'player' ? false : baseIdle();

async function keepAwake(on) {
  if (OVERLAY) return;  // экран не гасит сама desktop-оболочка
  try {
    if (on && !wake && 'wakeLock' in navigator) wake = await navigator.wakeLock.request('screen');
    else if (!on && wake) { await wake.release(); wake = null; }
  } catch (e) { wake = null; }
}
function wakeUI() {
  document.body.classList.remove('quiet');
  clearTimeout(quietTimer);
  if (document.body.classList.contains('is-idle')) quietTimer = setTimeout(() => document.body.classList.add('quiet'), 4000);
}
/* курсор мыши прячется после 2.5 с покоя в окне приложения, в полном экране и на часах */
let cursorTimer = 0;
function armCursor() {
  clearTimeout(cursorTimer);
  // сначала всегда показываем курсор: иначе в окне он исчезал после 2.5 с и не возвращался
  document.body.classList.remove('cursor-idle');
  const want = IS_WINDOW || !!document.fullscreenElement || document.body.classList.contains('is-idle');
  if (!want) return;
  cursorTimer = setTimeout(() => document.body.classList.add('cursor-idle'), 2500);
}
function applyIdle() {
  if (st && st.has_track && !st.playing) { if (!pausedSince) pausedSince = Date.now(); } else pausedSince = 0;
  const auto = isAuto();
  if (lastAuto !== null && auto !== lastAuto) manual = null;  // событие колонки возвращает автоматический режим
  lastAuto = auto;
  const on = idleShown();
  const changed = on !== wasIdle;
  wasIdle = on;
  document.body.classList.toggle('is-idle', on);
  $('#idleBtn').setAttribute('aria-pressed', String(on));
  // «тихий» режим (верхние кнопки растворяются) включаем только после простоя:
  // обычные обновления состояния его не сбрасывают, только действия пользователя
  if (on && changed) wakeUI();
  else if (!on) {
    // ушли с часов — снимаем «тихий» режим и обязательно гасим его таймер,
    // иначе он сработает уже во время музыки и спрячет верхние кнопки
    clearTimeout(quietTimer);
    document.body.classList.remove('quiet');
  }
  if (changed) armCursor();
  const status = !st ? 'Нет связи со скриптом' : !st.online ? 'Колонка не в сети' : !st.has_track ? 'Ничего не играет' : '';
  const s = $('#istatus');
  s.textContent = status; s.dataset.bad = (!st || !st.online) ? '1' : '0';
  $('#ihint').textContent = (st && st.online && !st.has_track) ? 'Скажите: «Алиса, включи музыку»' : '';
  $('#inow').textContent = (st && st.online && st.has_track) ? (st.playing ? '▶  ' : '❚❚  ') + st.title + (st.artist ? ' — ' + st.artist : '') : '';
  keepAwake(on);
}
function toggleIdle() {  // временное переключение на этом экране; настройка режима меняется в панели управления
  manual = idleShown() ? 'player' : 'idle';
  applyIdle();
}
function tickClock() {
  const d = new Date(), c = cfg.clock, pad = n => String(n).padStart(2, '0');
  let h = d.getHours(), suffix = '';
  if (!c.h24) { suffix = h >= 12 ? ' PM' : ' AM'; h = h % 12 || 12; }
  $('#cH').textContent = c.h24 ? pad(h) : String(h);
  $('#cM').textContent = pad(d.getMinutes());
  $('#cX').textContent = (c.seconds ? ':' + pad(d.getSeconds()) : '') + suffix;
  const dateEl = $('#cDate');
  dateEl.style.display = c.date ? '' : 'none';
  dateEl.textContent = d.toLocaleDateString('ru-RU', {weekday: 'long', day: 'numeric', month: 'long'});
  if (d.getSeconds() === 0) {  // лёгкий дрейф раз в минуту, чтобы не выгорал экран
    const r = () => (Math.random() * 8 - 4).toFixed(1) + 'vmin';
    idleBox.style.transform = 'translate(' + r() + ',' + r() + ')';
  }
}
setInterval(tickClock, 1000); tickClock();
setInterval(() => { if (cfg.idle_after_pause > 0) applyIdle(); }, 3000);  // пауза дольше заданного: часы
$('#idleBtn').onclick = toggleIdle;
const wakeMouse = () => { wakeUI(); armCursor(); };
['pointermove', 'mousemove', 'pointerdown', 'mousedown', 'wheel'].forEach(ev => addEventListener(ev, wakeMouse, {passive: true}));
addEventListener('mouseenter', wakeMouse, {passive: true});
document.documentElement.addEventListener('mouseenter', wakeMouse, {passive: true});
document.addEventListener('fullscreenchange', armCursor);
addEventListener('dragstart', e => e.preventDefault());
// окно развернули/потянули за угол — сообщаем серверу новый размер для панели управления
let sizeTimer = 0;
addEventListener('resize', () => {
  clearTimeout(sizeTimer);
  sizeTimer = setTimeout(() => send({cmd: 'size', screen: innerWidth + 'x' + innerHeight}), 350);
});
document.addEventListener('visibilitychange', () => { if (!document.hidden && document.body.classList.contains('is-idle')) keepAwake(true); });
addEventListener('keydown', e => {
  wakeUI(); armCursor();
  if (OVERLAY || typing(e)) return;
  if (e.code === 'KeyI') toggleIdle();
  // в окне приложения полный экран переключает GTK (F11); в браузере и на телефоне — сам браузер
  if (e.code === 'KeyF' && !IS_WINDOW && !WIDGET) {
    if (document.fullscreenElement) document.exitFullscreen();
    else if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(() => {});
  }
});

/* оверлей на рабочем столе: оболочка присылает, простаивает ли ПК */
if (OVERLAY) {
  document.documentElement.dataset.overlay = '1';
  document.documentElement.dataset.overlayVisible = '0';
  const desk = window.aliceDesktop;
  if (desk && desk.onOverlayState) {
    desk.onOverlayState(s => {
      document.documentElement.dataset.overlayVisible = s && s.visible ? '1' : '0';
    });
  }
}

/* ---- визуализация реального звука ----
   Как это работает:
   1. Сервер по токену Яндекс Музыки находит mp3 того же трека, что играет на колонке,
      и отдаёт его через локальный прокси /api/audio (с поддержкой Range).
   2. Скрытый <audio> беззвучно проигрывает этот поток в такт позиции колонки.
      Звук в колонки не идёт: граф Web Audio замкнут на анализатор и нулевой усилитель.
   3. AnalyserNode каждый кадр отдаёт реальный сигнал (спектр и осциллограмму), а canvas
      рисует выбранный визуал. Никаких таймеров и выдуманного «ритма» здесь нет.
   Режимы (настройка viz / ?viz=... для теста):
     both, left, right, bottom, bottom-corners — спектрограмма по краям;
     ring   — радиальный спектр вокруг обложки;
     wave   — живая волна-осциллограмма по нижнему краю;
     aurora — дышащее сияние и частицы, реагирующие на низа/середку/верха. */
const VIZ = (() => {
  const canvas = $('#viz');
  const audio = $('#vizAudio');
  const ctx = canvas ? canvas.getContext('2d') : null;
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const FMIN = 40, FMAX = 16000;
  const VIZ_VALUES = new Set(['off', 'both', 'left', 'right', 'bottom', 'bottom-corners', 'ring', 'wave', 'aurora']);
  const VIZ_FORCED = VIZ_VALUES.has(PARAMS.get('viz') || '') ? PARAMS.get('viz') : '';
  const SPECIAL = new Set(['ring', 'wave', 'aurora']);
  const vizMode = () => VIZ_FORCED || cfg.viz || 'both';
  // Синхронизация с колонкой: мелкое расхождение догоняем скоростью playbackRate
  // (звук всё равно беззвучный), большое — перемоткой.
  const SYNC_HARD = 0.6, SYNC_DEAD = 0.025, SYNC_GAIN = 2, SYNC_MAX = 0.25;
  // Сглаживание огибающей во времени: быстрая атака, мягкий спад.
  const ATTACK_TAU = 0.055, RELEASE_TAU = 0.26;
  const MIN_DB = -90, MAX_DB = -24;
  let actx = null, analyser = null, freq = null, freqByte = null, power = null, timeBuf = null, timeByte = null;
  let key = '', failedKey = '', blocked = false;
  let active = false, raf = 0, bars = new Float32Array(0), raw = new Float32Array(0);
  let bands = [], bandN = 0;
  let cvW = 0, cvH = 0, color = '#b690ff', rgb = [182, 144, 255], rgb2 = [255, 154, 122];
  let frameNo = 0, lastFrame = 0, seekGuard = 0, geomCache = null, geomAt = 0;
  // Для «волны» и «сияния»
  let waveVal = null, waveRaw = null;
  let energy = {bass: 0, mid: 0, high: 0, all: 0}, prevBass = 0, beat = 0, parts = [];
  // Свои «часы» позиции трека: состояние колонки приходит с шагом в секунду и с сетевым
  // дрожанием, поэтому небольшие расхождения плавно подтягиваем скоростью, а не прыжком.
  const CLOCK_SNAP = 0.6, CLOCK_WINDOW = 1.2, CLOCK_MAX = 0.10;
  let clockPos = 0, clockAt = 0, clockRate = 1, clockPlaying = false, clockKey = '', lastRecvAt = -1, lastBase = -1;

  // Важно: аудиоэлемент не должен быть muted/volume=0 — иначе Chromium отдаёт в анализатор тишину.
  // Тишина на выходе обеспечивается нулевой громкостью отдельного GainNode в графе.
  if (audio) { audio.muted = false; audio.volume = 1; }

  function keyOf(s) { return s.key || [s.artist, s.title, s.duration].join('|'); }
  function clockTarget(now) {
    if (!clockPlaying) return clockPos;
    const el = Math.max(0, (now - clockAt) / 1000);
    const k = clockRate - 1;
    // скорость плавно возвращается к 1, чтобы часы не убегали при редких обновлениях
    return clockPos + el + k * CLOCK_WINDOW * (1 - Math.exp(-el / CLOCK_WINDOW));
  }
  function updateClock() {
    const now = performance.now();
    if (!st || !st.online || !st.has_track) {
      clockPos = 0; clockAt = now; clockRate = 1; clockPlaying = false;
      clockKey = ''; lastRecvAt = recvAt; lastBase = -1;
      return;
    }
    const k = keyOf(st);
    const playing = !!st.playing;
    if (recvAt === lastRecvAt && k === clockKey && playing === clockPlaying) return;
    const observed = Math.max(0, +base || 0);
    const samePos = k === clockKey && playing === clockPlaying && observed === lastBase;
    lastRecvAt = recvAt; lastBase = observed;
    if (samePos) return;  // изменилось не позиция (громкость, Алиса и т.п.) — часы не трогаем
    const predicted = clockTarget(recvAt);
    const jump = k !== clockKey || playing !== clockPlaying || !clockAt || Math.abs(observed - predicted) > CLOCK_SNAP;
    if (jump) {
      clockPos = observed; clockAt = recvAt; clockRate = 1;
    } else {
      const err = observed - predicted;
      clockPos = predicted; clockAt = recvAt;
      clockRate = 1 + Math.max(-CLOCK_MAX, Math.min(CLOCK_MAX, err / CLOCK_WINDOW));
    }
    clockPlaying = playing;
    clockKey = k;
  }
  function targetPos() {
    if (!st) return 0;
    let p = clockTarget(performance.now());
    if (st.duration > 0) p = Math.min(p, st.duration);
    return Math.max(0, p || 0);
  }
  function parseRgb(c) {
    let m = /^#([0-9a-f]{3,8})$/i.exec(c);
    if (m) {
      let h = m[1];
      if (h.length <= 4) h = h.split('').map(ch => ch + ch).join('');
      const n = parseInt(h.slice(0, 6), 16);
      return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    }
    m = /rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i.exec(c);
    if (m) return [+m[1], +m[2], +m[3]];
    return [182, 144, 255];
  }
  const rgba = (c, a) => 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + Math.max(0, Math.min(1, a)).toFixed(3) + ')';
  function readColor() {
    color = getComputedStyle(document.documentElement).getPropertyValue('--ring').trim() || '#b690ff';
    rgb = parseRgb(color);
    // тёплый оттенок-компаньон: цвет обложки, подмешанный к коралловому акценту
    rgb2 = [Math.round(rgb[0] * .5 + 255 * .5), Math.round(rgb[1] * .5 + 154 * .5), Math.round(rgb[2] * .5 + 122 * .5)];
  }
  function resize() {
    if (!canvas || !ctx) return;
    cvW = Math.max(1, innerWidth); cvH = Math.max(1, innerHeight);
    const dpr = Math.min(window.devicePixelRatio || 1, WIDGET ? 1.25 : 1.75);
    canvas.width = Math.round(cvW * dpr);
    canvas.height = Math.round(cvH * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    bars = new Float32Array(0); raw = new Float32Array(0); bands = []; bandN = 0;
    waveVal = null; waveRaw = null; parts = []; geomCache = null;
    readColor();
  }
  function initAudio() {
    if (actx) {
      if (actx.state === 'suspended') actx.resume().catch(() => {});
      return !!(analyser && freq);
    }
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC || !audio) return false;
    try {
      actx = new AC();
      const src = actx.createMediaElementSource(audio);
      analyser = actx.createAnalyser();
      analyser.fftSize = 4096;               // ~10.8 Гц на бин при 44.1 кГц — низы читаются точнее
      analyser.smoothingTimeConstant = 0.3;   // лишь лёгкое встроенное усреднение
      analyser.minDecibels = MIN_DB;
      analyser.maxDecibels = MAX_DB;
      src.connect(analyser);
      // выход анализатора — в нулевой усилитель: звука нет, но граф работает в любом браузере
      const silent = actx.createGain();
      silent.gain.value = 0;
      analyser.connect(silent);
      silent.connect(actx.destination);
      freq = new Float32Array(analyser.frequencyBinCount);
      freqByte = new Uint8Array(analyser.frequencyBinCount);
      power = new Float32Array(analyser.frequencyBinCount);
      timeBuf = new Float32Array(analyser.fftSize);
      timeByte = new Uint8Array(analyser.fftSize);
      if (actx.state === 'suspended') actx.resume().catch(() => {});
      return true;
    } catch (e) {
      actx = null; analyser = null; freq = null; freqByte = null; power = null; timeBuf = null; timeByte = null;
      return false;
    }
  }
  function stop() {
    active = false;
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    if (bars.length) bars.fill(0);
    if (waveVal) waveVal.fill(0);
    energy.bass = energy.mid = energy.high = energy.all = 0;
    prevBass = 0; beat = 0; parts = [];
    if (canvas) canvas.classList.remove('show');
    if (ctx && cvW && cvH) ctx.clearRect(0, 0, cvW, cvH);
  }
  function unload() {
    const had = !!key || !!(audio && audio.hasAttribute('src'));
    key = ''; failedKey = ''; blocked = false;
    if (audio && had) {
      audio.pause();
      audio.removeAttribute('src');
      try { audio.load(); } catch (e) {}
    }
    if (had || active) stop();
  }
  function load(k) {
    key = k; failedKey = ''; blocked = false; seekGuard = 0;
    stop();
    if (!audio) return;
    audio.pause();
    audio.playbackRate = 1;
    audio.src = '/api/audio?v=' + encodeURIComponent(k);
    try { audio.load(); } catch (e) {}
  }
  function clampTime(t) {
    const dur = isFinite(audio.duration) && audio.duration > 0 ? audio.duration - 0.15 : t;
    return Math.max(0, Math.min(t, dur));
  }
  function seekToTarget(force) {
    if (!audio || !key || failedKey === key) return;
    const now = performance.now();
    if (!force && now < seekGuard) return;
    audio.playbackRate = 1;
    if (audio.readyState < 1) return;
    seekGuard = now + 600;
    try { audio.currentTime = clampTime(targetPos()); } catch (e) {}
  }
  // Мягкая подгонка: если поток отстал/убежал на доли секунды, меняем скорость на несколько
  // процентов, а не дёргаем перемотку (она даёт паузу на буферизацию и как раз «отставание»).
  function alignPlayback() {
    if (!audio || !key || failedKey === key) return;
    const want = st && st.online && st.playing && !document.body.classList.contains('is-idle');
    if (!want || audio.paused) {
      if (audio.playbackRate !== 1) audio.playbackRate = 1;
      return;
    }
    if (audio.readyState < 2 || audio.seeking) return;
    const drift = targetPos() - audio.currentTime;  // > 0: наш поток отстаёт от колонки
    if (Math.abs(drift) > SYNC_HARD) { seekToTarget(); return; }
    if (Math.abs(drift) < SYNC_DEAD) {
      if (audio.playbackRate !== 1) audio.playbackRate = 1;
      return;
    }
    const rate = 1 + Math.max(-SYNC_MAX, Math.min(SYNC_MAX, drift * SYNC_GAIN));
    if (Math.abs(audio.playbackRate - rate) > 0.002) audio.playbackRate = rate;
  }
  function start() {
    if (!canvas || !ctx || !analyser || active) return;
    if (reduced.matches || vizMode() === 'off' || OVERLAY) return;
    if (document.body.classList.contains('is-idle')) return;
    if (!cvW || !cvH) resize();
    canvas.classList.add('show');
    active = true;
    lastFrame = performance.now();
    if (!raf) raf = requestAnimationFrame(frame);
  }
  function ringGeom() {
    const now = performance.now();
    if (geomCache && now - geomAt < 250) return geomCache;
    geomAt = now;
    const ring = document.querySelector('.art .ring'), art = document.querySelector('.art');
    const el = ring || art;
    if (!el) { geomCache = null; return null; }
    const r = el.getBoundingClientRect();
    const size = Math.min(r.width, r.height);
    if (size < 24) { geomCache = null; return null; }
    geomCache = {cx: r.left + r.width / 2, cy: r.top + r.height / 2, r: (ring ? 0.48 : 0.5) * size};
    return geomCache;
  }
  function countFor(pos, geom) {
    if (pos === 'ring') return Math.max(18, Math.min(48, Math.round((geom ? geom.r : 120) * 0.26)));
    if (pos === 'aurora') return 36;
    if (pos === 'bottom') return Math.max(16, Math.min(64, Math.round(cvW / 18)));
    if (pos === 'bottom-corners') {
      const cluster = Math.min(cvW * 0.36, 380);
      return Math.max(10, Math.min(28, Math.round(cluster / 12)));
    }
    const avail = Math.max(80, cvH - 102);
    return Math.max(16, Math.min(40, Math.round(avail / 15)));
  }
  function buildBands(n) {
    const binHz = (actx.sampleRate / 2) / freq.length;  // ширина одного бина БПФ, Гц
    bands = [];
    for (let i = 0; i < n; i++) {
      const f0 = FMIN * Math.pow(FMAX / FMIN, i / n);
      const f1 = FMIN * Math.pow(FMAX / FMIN, (i + 1) / n);
      const lo = f0 / binHz, hi = f1 / binHz;
      bands.push({
        lo, hi,
        k0: Math.max(1, Math.ceil(lo)),
        k1: Math.min(freq.length - 1, Math.floor(hi)),
        tilt: 0.80 + 0.44 * (i / Math.max(1, n - 1)),  // в музыке верхов меньше — чуть поднимаем
      });
    }
    bandN = n;
  }
  function readSpectrum(dt, n) {
    // 1. Спектр в децибелах: 4096 точек БПФ, лёгкое встроенное сглаживание.
    if (analyser.getFloatFrequencyData) {
      analyser.getFloatFrequencyData(freq);
    } else {
      analyser.getByteFrequencyData(freqByte);
      for (let k = 0; k < freq.length; k++) freq[k] = MIN_DB + freqByte[k] / 255 * (MAX_DB - MIN_DB);
    }
    for (let k = 0; k < freq.length; k++) {
      const db = Math.max(MIN_DB - 30, Math.min(0, freq[k]));
      power[k] = Math.pow(10, db / 10);
    }
    // 2. Логарифмические полосы: складываем мощность бинов внутри каждой полосы.
    //    Если полоса уже бина — линейно интерполируем между соседними бинами.
    for (let i = 0; i < n; i++) {
      const b = bands[i];
      let db;
      if (b.k1 < b.k0) {
        const x = (b.lo + b.hi) / 2;
        const k = Math.max(0, Math.min(freq.length - 2, Math.floor(x)));
        const f = Math.max(0, Math.min(1, x - k));
        db = freq[k] * (1 - f) + freq[k + 1] * f;
      } else {
        let sum = 0;
        for (let k = b.k0; k <= b.k1; k++) sum += power[k];
        db = 10 * Math.log10(Math.max(1e-30, sum / (b.k1 - b.k0 + 1)));
      }
      let v = Math.max(0, Math.min(1, (db - MIN_DB) / (MAX_DB - MIN_DB)));
      v = Math.pow(v, 1.35) * b.tilt;
      raw[i] = Math.max(0, Math.min(1, v));
    }
    // 3. Сглаживание: по соседним полосам (без задержки) и по времени (с учётом dt кадра),
    //    быстрая атака + медленный спад. Поэтому полосы не дёргаются и не отстают.
    const aA = 1 - Math.exp(-dt / ATTACK_TAU);
    const aR = 1 - Math.exp(-dt / RELEASE_TAU);
    for (let i = 0; i < n; i++) {
      const l = raw[i > 0 ? i - 1 : 0], c = raw[i], r = raw[i < n - 1 ? i + 1 : n - 1];
      const target = l * 0.22 + c * 0.56 + r * 0.22;
      const prev = bars[i];
      bars[i] = prev + (target - prev) * (target > prev ? aA : aR);
    }
  }
  function updateEnergy(dt) {
    const n = bandN;
    const c1 = Math.max(1, Math.round(n * 0.34)), c2 = Math.max(c1 + 1, Math.round(n * 0.70));
    let b = 0, m = 0, h = 0;
    for (let i = 0; i < c1; i++) b += bars[i];
    for (let i = c1; i < c2; i++) m += bars[i];
    for (let i = c2; i < n; i++) h += bars[i];
    b /= c1; m /= (c2 - c1); h /= Math.max(1, n - c2);
    const sm = (cur, target, up, down) => cur + (target - cur) * (1 - Math.exp(-dt / (target > cur ? up : down)));
    energy.bass = sm(energy.bass, Math.min(1, b * 1.25), 0.06, 0.30);
    energy.mid = sm(energy.mid, Math.min(1, m * 1.35), 0.07, 0.34);
    energy.high = sm(energy.high, Math.min(1, h * 1.55), 0.05, 0.22);
    energy.all = (energy.bass + energy.mid + energy.high) / 3;
    const kick = Math.max(0, energy.bass - prevBass);
    prevBass = energy.bass;
    beat = Math.max(beat * Math.exp(-dt / 0.34), Math.min(1, kick * 4.5));
  }
  function drawBars(pos) {
    const n = bandN;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineCap = 'round';
    ctx.globalAlpha = 0.5;
    if (pos === 'left' || pos === 'right' || pos === 'both') {
      const top = 78, bottom = 28;
      const avail = Math.max(40, cvH - top - bottom);
      const step = avail / n;
      ctx.lineWidth = Math.max(1.6, Math.min(3, step * 0.36));
      const maxLen = Math.max(48, Math.min(160, cvW * 0.13));
      const side = left => {
        ctx.beginPath();
        for (let i = 0; i < n; i++) {
          const y = top + avail - (i + 0.5) * step;  // низкие частоты внизу
          const len = Math.max(2, bars[i] * maxLen);
          const x0 = left ? 15 : cvW - 15;
          const x1 = left ? x0 + len : x0 - len;
          ctx.moveTo(x0, y); ctx.lineTo(x1, y);
        }
        ctx.stroke();
      };
      if (pos === 'left' || pos === 'both') side(true);
      if (pos === 'right' || pos === 'both') side(false);
    } else if (pos === 'bottom') {
      const m = 18, avail = cvW - m * 2, step = avail / n;
      ctx.lineWidth = Math.max(1.8, Math.min(4, step * 0.42));
      const maxLen = Math.max(36, Math.min(120, cvH * 0.16));
      ctx.beginPath();
      for (let i = 0; i < n; i++) {
        const x = m + (i + 0.5) * step;
        const len = Math.max(2, bars[i] * maxLen);
        ctx.moveTo(x, cvH - 16); ctx.lineTo(x, cvH - 16 - len);
      }
      ctx.stroke();
    } else if (pos === 'bottom-corners') {
      const cluster = Math.min(cvW * 0.36, 380);
      const m = 18, baseY = cvH - 16, step = cluster / n;
      ctx.lineWidth = Math.max(1.8, Math.min(3.5, step * 0.42));
      const maxLen = Math.max(36, Math.min(120, cvH * 0.16));
      const corner = left => {
        ctx.beginPath();
        for (let i = 0; i < n; i++) {
          const off = (i + 0.5) * step;
          const x = left ? m + off : cvW - m - off;  // низкие частоты у внешних краёв
          const len = Math.max(2, bars[i] * maxLen);
          ctx.moveTo(x, baseY); ctx.lineTo(x, baseY - len);
        }
        ctx.stroke();
      };
      corner(true); corner(false);
    }
    ctx.restore();
  }
  // «Кольцо»: радиальный спектр вокруг обложки, низкие частоты внизу, высокие — сверху.
  function drawRing(g) {
    const n = bandN;
    const maxLen = Math.max(24, Math.min(92, g.r * 0.46));
    const baseR = g.r + Math.max(4, g.r * 0.03);
    const lw = Math.max(1.2, Math.min(2.8, g.r * 0.014));
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineCap = 'round';
    for (let pass = 0; pass < 2; pass++) {
      ctx.globalAlpha = pass === 0 ? 0.12 : 0.62;
      ctx.lineWidth = pass === 0 ? lw * 3.2 : lw;
      for (let side = -1; side <= 1; side += 2) {
        ctx.beginPath();
        for (let i = 0; i < n; i++) {
          const f = (i + 0.5) / n;
          const a = Math.PI / 2 - side * f * Math.PI;
          const len = Math.max(1.5, Math.pow(bars[i], 1.05) * maxLen);
          const c = Math.cos(a), s = Math.sin(a);
          ctx.moveTo(g.cx + c * baseR, g.cy + s * baseR);
          ctx.lineTo(g.cx + c * (baseR + len), g.cy + s * (baseR + len));
        }
        ctx.stroke();
      }
    }
    ctx.restore();
  }
  // «Волна»: настоящая осциллограмма трека — мягкая лента вдоль нижнего края.
  function drawWave(dt) {
    if (!timeBuf) return;
    const fft = analyser.fftSize;
    if (analyser.getFloatTimeDomainData) analyser.getFloatTimeDomainData(timeBuf);
    else {
      analyser.getByteTimeDomainData(timeByte);
      for (let i = 0; i < fft; i++) timeBuf[i] = (timeByte[i] - 128) / 128;
    }
    const N = Math.max(64, Math.min(200, Math.round(cvW / 6)));
    if (!waveVal || waveVal.length !== N) { waveVal = new Float32Array(N); waveRaw = new Float32Array(N); }
    let sumSq = 0;
    for (let i = 0; i < fft; i += 4) sumSq += timeBuf[i] * timeBuf[i];
    const rms = Math.sqrt(sumSq / (fft / 4));
    const gain = Math.max(1, Math.min(3.6, 0.42 / Math.max(0.06, rms)));
    const per = fft / N;
    for (let i = 0; i < N; i++) {
      const a = Math.floor(i * per), b = Math.min(fft, Math.max(a + 1, Math.floor((i + 1) * per)));
      let s = 0;
      for (let k = a; k < b; k++) s += timeBuf[k];
      waveRaw[i] = s / Math.max(1, b - a);
    }
    const k = 1 - Math.exp(-dt / 0.045);
    for (let i = 0; i < N; i++) {
      const a = waveRaw[i > 0 ? i - 1 : 0], c = waveRaw[i], d = waveRaw[i < N - 1 ? i + 1 : N - 1];
      const t = ((a + 2 * c + d) / 4) * gain;
      waveVal[i] += (t - waveVal[i]) * k;
    }
    ctx.clearRect(0, 0, cvW, cvH);
    const maxAmp = Math.max(18, Math.min(72, cvH * 0.082));
    const baseY = cvH - Math.max(10, cvH * 0.022);
    const stepX = cvW / (N - 1);
    const yAt = i => baseY - Math.max(-1, Math.min(1, Math.tanh(waveVal[i] * 1.15))) * maxAmp;
    const g = ctx.createLinearGradient(0, 0, cvW, 0);
    g.addColorStop(0, rgba(rgb, 0));
    g.addColorStop(0.12, rgba(rgb, 1));
    g.addColorStop(0.88, rgba(rgb, 1));
    g.addColorStop(1, rgba(rgb, 0));
    const trace = () => {
      ctx.beginPath();
      ctx.moveTo(0, yAt(0));
      for (let i = 1; i < N - 1; i++) {
        const x = i * stepX;
        ctx.quadraticCurveTo(x, yAt(i), x + stepX / 2, (yAt(i) + yAt(i + 1)) / 2);
      }
      ctx.lineTo(cvW, yAt(N - 1));
    };
    ctx.save();
    // мягкое свечение под волной
    const glow = ctx.createLinearGradient(0, baseY - maxAmp * 2.2, 0, cvH);
    glow.addColorStop(0, rgba(rgb, 0));
    glow.addColorStop(0.65, rgba(rgb, 0.055));
    glow.addColorStop(1, rgba(rgb, 0));
    ctx.fillStyle = glow;
    ctx.fillRect(0, baseY - maxAmp * 2.2, cvW, maxAmp * 2.2 + Math.max(10, cvH * 0.022));
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    ctx.strokeStyle = g;
    for (const [w, a] of [[10, 0.07], [4.5, 0.16], [1.8, 0.72]]) {
      ctx.globalAlpha = a; ctx.lineWidth = w;
      trace(); ctx.stroke();
    }
    ctx.restore();
  }
  // «Сияние»: мягкие световые пятна и искры, которые дышат вместе с музыкой.
  function ensureParts() {
    const want = WIDGET ? 16 : Math.max(22, Math.min(52, Math.round(cvW * cvH / 23000)));
    if (parts.length === want) return;
    parts = [];
    for (let i = 0; i < want; i++) {
      parts.push({
        x: Math.random() * cvW, y: Math.random() * cvH,
        vx: (Math.random() - .5) * 6, vy: -(4 + Math.random() * 10),
        r: 0.7 + Math.random() * 1.7, ph: Math.random() * Math.PI * 2,
        sp: 0.4 + Math.random() * 0.9, warm: Math.random() < 0.35,
      });
    }
  }
  function drawAurora(dt, now) {
    ensureParts();
    const t = now / 1000, e = energy, M = Math.max(cvW, cvH);
    ctx.clearRect(0, 0, cvW, cvH);
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    // четыре больших пятна: низа раздувают и разжигают свет, середина и верха двигают его
    const blobs = [
      {x: cvW * (0.14 + 0.04 * Math.sin(t * 0.11)), y: cvH * (0.22 + 0.03 * Math.cos(t * 0.09)),
       r: M * (0.32 + 0.10 * e.mid + 0.10 * beat), c: rgb, a: 0.10 + 0.20 * e.bass + 0.12 * beat},
      {x: cvW * (0.86 + 0.04 * Math.cos(t * 0.08 + 1)), y: cvH * (0.70 + 0.04 * Math.sin(t * 0.10)),
       r: M * (0.34 + 0.10 * e.bass), c: rgb2, a: 0.07 + 0.16 * e.mid + 0.08 * beat},
      {x: cvW * (0.78 + 0.05 * Math.sin(t * 0.13 + 2)), y: cvH * (0.16 + 0.03 * Math.sin(t * 0.07)),
       r: M * (0.20 + 0.10 * e.high), c: [255, 255, 255], a: 0.025 + 0.085 * e.high},
      {x: cvW * (0.12 + 0.04 * Math.cos(t * 0.12 + 3)), y: cvH * (0.82 + 0.03 * Math.sin(t * 0.08)),
       r: M * (0.24 + 0.08 * e.mid), c: rgb, a: 0.04 + 0.12 * e.mid},
    ];
    for (const b of blobs) {
      if (b.a <= 0.005) continue;
      const a = Math.min(0.42, b.a);
      const g = ctx.createRadialGradient(b.x, b.y, 0, b.x, b.y, b.r);
      g.addColorStop(0, rgba(b.c, a));
      g.addColorStop(0.55, rgba(b.c, a * 0.35));
      g.addColorStop(1, rgba(b.c, 0));
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, cvW, cvH);
    }
    // свечение вокруг обложки
    const g = ringGeom();
    if (g) {
      const R = g.r * (1.9 + 0.35 * e.bass + 0.25 * beat);
      const gr = ctx.createRadialGradient(g.cx, g.cy, g.r * 0.55, g.cx, g.cy, R);
      gr.addColorStop(0, rgba(rgb, 0));
      gr.addColorStop(0.55, rgba(rgb, 0.05 + 0.16 * e.bass + 0.10 * beat));
      gr.addColorStop(1, rgba(rgb, 0));
      ctx.fillStyle = gr;
      ctx.fillRect(0, 0, cvW, cvH);
    }
    // искры: поднимаются вверх, ярче и крупнее на верхах и бите
    const active = 0.35 + 0.65 * Math.min(1, e.high * 1.3 + beat * 0.8);
    for (const p of parts) {
      p.x += (p.vx + Math.sin(t * p.sp + p.ph) * 6) * dt;
      p.y += p.vy * (0.6 + 0.8 * e.mid) * dt;
      if (p.y < -12) { p.y = cvH + 12; p.x = Math.random() * cvW; }
      if (p.x < -12) p.x = cvW + 12; else if (p.x > cvW + 12) p.x = -12;
      const tw = 0.45 + 0.55 * Math.sin(t * 1.7 * p.sp + p.ph);
      const a = Math.max(0, (0.10 + 0.45 * active) * tw);
      if (a < 0.02) continue;
      const rad = p.r * (0.8 + 0.7 * e.high + 0.4 * beat);
      const c = p.warm ? rgb2 : rgb;
      ctx.fillStyle = rgba(c, a);
      ctx.beginPath(); ctx.arc(p.x, p.y, rad, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = rgba([255, 255, 255], a * 0.55);
      ctx.beginPath(); ctx.arc(p.x, p.y, rad * 0.45, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
  }
  function draw(now) {
    if (!ctx || !analyser) return;
    const dt = Math.min(0.05, Math.max(0.004, (now - lastFrame) / 1000 || 0.016));
    lastFrame = now;
    if ((++frameNo % 120) === 1) readColor();
    const pos = vizMode();
    const style = SPECIAL.has(pos) ? pos : 'bars';
    if (style === 'wave') { drawWave(dt); return; }
    const geom = style === 'ring' ? ringGeom() : null;
    const drawAsRing = style === 'ring' && !!geom;
    const n = style === 'aurora' ? 36 : drawAsRing ? countFor('ring', geom) : countFor(pos === 'ring' ? 'both' : pos);
    if (bandN !== n || !bands.length) {
      buildBands(n);
      bars = new Float32Array(n);
      raw = new Float32Array(n);
    }
    readSpectrum(dt, n);
    if (style === 'aurora') {
      updateEnergy(dt);
      drawAurora(dt, now);
      return;
    }
    ctx.clearRect(0, 0, cvW, cvH);
    if (drawAsRing) drawRing(geom);
    else drawBars(pos === 'ring' ? 'both' : pos);
  }
  function frame(now) {
    raf = 0;
    if (!active) return;
    alignPlayback();
    draw(now);
    raf = requestAnimationFrame(frame);
  }
  function sync() {
    const pos = vizMode();
    if (document.body.dataset.viz !== pos) document.body.dataset.viz = pos;
    updateClock();
    if (!canvas || !ctx || !audio) return;
    const disabled = OVERLAY || reduced.matches || pos === 'off';
    if (disabled) {
      if (actx) audio.pause();
      unload();
      return;
    }
    if (!st || !st.online || !st.has_track) { unload(); return; }
    const k = keyOf(st);
    if (k !== key) load(k);
    if (failedKey === k) { stop(); return; }
    if (!st.playing || document.body.classList.contains('is-idle')) {
      if (!audio.paused) audio.pause();
      if (audio.playbackRate !== 1) audio.playbackRate = 1;
      stop();
      return;
    }
    if (!initAudio()) { stop(); return; }
    if (audio.ended) {
      const t = targetPos();
      if (st.duration > 0 && t >= st.duration - 0.75) { stop(); return; }
      seekToTarget(true);
    }
    if (audio.paused && !blocked) {
      if (audio.readyState >= 1 && Math.abs(targetPos() - audio.currentTime) > 0.05) seekToTarget(true);
      const p = audio.play();
      if (p && p.catch) p.catch(err => { if (key === k && err && err.name === 'NotAllowedError') blocked = true; });
    }
    alignPlayback();
    if (!audio.paused && audio.readyState >= 2) start();
  }
  if (audio) {
    audio.addEventListener('loadedmetadata', () => {
      if (!st || !st.online || !st.has_track || keyOf(st) !== key || failedKey === key) return;
      seekToTarget(true);
      if (st.playing && !document.body.classList.contains('is-idle') && !blocked) {
        const p = audio.play();
        if (p && p.catch) p.catch(err => { if (err && err.name === 'NotAllowedError') blocked = true; });
      }
    });
    audio.addEventListener('playing', () => {
      if (!key || failedKey === key || !st || !st.playing || document.body.classList.contains('is-idle')) return;
      audio.muted = false; audio.volume = 1;
      start();
    });
    audio.addEventListener('error', () => {
      if (!key) return;
      failedKey = key;
      stop();
    });
  }
  addEventListener('resize', resize);
  const resume = () => {
    blocked = false;
    if (actx && actx.state === 'suspended') actx.resume().catch(() => {});
    sync();
  };
  ['pointerdown', 'keydown', 'touchstart'].forEach(ev => addEventListener(ev, resume, {passive: true}));
  if (reduced.addEventListener) reduced.addEventListener('change', () => { if (reduced.matches) { audio && audio.pause(); stop(); } else sync(); });
  function seek(t) {
    const now = performance.now();
    clockPos = Math.max(0, +t || 0); clockAt = now; clockRate = 1;
    clockPlaying = !!(st && st.playing);
    clockKey = st ? keyOf(st) : '';
    lastRecvAt = recvAt; lastBase = Math.max(0, +base || 0);
    if (!audio || !key || failedKey === key) return;
    audio.playbackRate = 1;
    if (audio.readyState < 1) return;
    seekGuard = now + 600;
    try { audio.currentTime = clampTime(t); } catch (e) {}
  }
  return { sync, seek, resize };
})();

render();
connect();
