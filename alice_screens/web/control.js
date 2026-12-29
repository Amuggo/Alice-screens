(() => {
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const store = {
  get: k => { try { return sessionStorage.getItem(k) || ''; } catch (e) { return ''; } },
  set: (k, v) => { try { sessionStorage.setItem(k, v); } catch (e) {} },
};
let KEY = new URLSearchParams(location.search).get('key') || store.get('alice.key');
if (KEY) store.set('alice.key', KEY);

let ws, opened = false, tries = 0, snap = {displays: [], state: null, phones: null, urls: []};
let base = 0, recvAt = 0, pendingRender = false, volTouched = 0, volSent = 0;

const ICONS = {
  phone: '<svg viewBox="0 0 24 24"><rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/></svg>',
  tablet: '<svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="2.5"/><path d="M11 18h2"/></svg>',
  desktop: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M9 20h6M12 16v4"/></svg>',
  window: '<svg viewBox="0 0 24 24"><rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="M3 8.5h18M8.5 13.5l2.6 2 4.4-4"/></svg>',
  widget: '<svg viewBox="0 0 24 24"><rect x="3" y="7" width="18" height="10" rx="3"/><circle cx="8" cy="12" r="2"/><path d="M13 10.5h4M13 13.5h3"/></svg>',
};
const fmt = s => { s = Math.max(0, Math.floor(s || 0)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
function ago(ts) {
  if (!ts) return 'ещё не подключался';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return 'только что';
  if (s < 3600) return Math.floor(s / 60) + ' мин назад';
  if (s < 86400) return Math.floor(s / 3600) + ' ч назад';
  return Math.floor(s / 86400) + ' дн назад';
}
let toastTimer = 0;
function toast(text) {
  const t = $('#toast'); t.textContent = text; t.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('show'), 2800);
}
const send = o => { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); };

/* ---------- подключение ---------- */
function setConn(ok) {
  $('#conn .dot').classList.toggle('on', ok);
  $('#connText').textContent = ok ? 'Подключено' : 'Нет связи с сервером';
}
function connect() {
  ws = new WebSocket((location.protocol === 'https:' ? 'wss' : 'ws') + '://' + location.host + '/ws/control' + (KEY ? '?key=' + encodeURIComponent(KEY) : ''));
  ws.onopen = () => { opened = true; tries = 0; setConn(true); $('#keybox').hidden = true; };
  ws.onclose = () => {
    setConn(false);
    if (!opened && ++tries >= 2) $('#keybox').hidden = false;  // ни разу не подключились: возможно, нужен ключ
    setTimeout(connect, Math.min(5000, 600 * (tries + 1)));
  };
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.type === 'snapshot') { snap = m; base = m.state.progress; recvAt = performance.now(); renderAll(); }
    else if (m.type === 'displays') { snap.displays = m.displays; renderDisplays(); }
    else if (m.type === 'state') { snap.state = m.state; base = m.state.progress; recvAt = performance.now(); renderNow(); renderVoice(); }
    else if (m.type === 'phones') { snap.phones = m.phones; renderPhones(); }
    else if (m.type === 'toast') toast(m.text);
  };
}
$('#keyOk').onclick = () => { KEY = $('#keyInput').value.trim(); store.set('alice.key', KEY); tries = 0; $('#keybox').hidden = true; try { ws.close(); } catch (e) {} };
$('#keyInput').addEventListener('keydown', e => { if (e.key === 'Enter') $('#keyOk').click(); });

/* ---------- сейчас играет ---------- */
function renderNow() {
  const st = snap.state, now = $('#now');
  const on = !!(st && st.online), has = on && st.has_track;
  now.classList.toggle('off', !on);
  now.classList.toggle('is-playing', on && st.playing);
  $('#nTitle').textContent = has ? st.title : (on ? 'Ничего не играет' : 'Колонка не в сети');
  $('#nArtist').textContent = has ? st.artist : '';
  $('#nT1').textContent = has && st.duration ? fmt(st.duration) : '';
  if (has && st.cover) now.style.setProperty('--cover', 'url("' + String(st.cover).replace(/["\\\n\r]/g, c => '\\' + c) + '")'); else now.style.removeProperty('--cover');
  // обложка меняется — мягко проявляем её заново
  if (has && st.key !== lastKey) { lastKey = st.key; const c = $('#nCover'); c.classList.remove('swap'); void c.offsetWidth; c.classList.add('swap'); }
  if (on && Date.now() - volTouched > 1200) { $('#nVol').value = st.volume; setVolFill(st.volume); }
  tickNow();
}
let lastKey = '';
const setVolFill = v => $('#nVol').style.setProperty('--p', Math.max(0, Math.min(1, +(v || 0))) * 100 + '%');
function tickNow() {
  const st = snap.state;
  if (!st || !st.has_track) { $('#nFill').style.width = '0'; $('#nT0').textContent = '0:00'; return; }
  let pos = base + (st.playing ? (performance.now() - recvAt) / 1000 : 0);
  if (st.duration > 0) pos = Math.min(pos, st.duration);
  $('#nFill').style.width = (st.duration > 0 ? pos / st.duration * 100 : 0) + '%';
  $('#nT0').textContent = fmt(pos);
}
setInterval(tickNow, 500);
$('#bPrev').onclick = () => send({cmd: 'prev'});
$('#bNext').onclick = () => send({cmd: 'next'});
$('#bPlay').onclick = () => send({cmd: snap.state && snap.state.playing ? 'pause' : 'play'});
$('#nBar').onclick = e => {
  const st = snap.state; if (!st || !st.duration) return;
  const r = e.currentTarget.getBoundingClientRect();
  send({cmd: 'seek', position: Math.round((e.clientX - r.left) / r.width * st.duration)});
};
$('#nVol').addEventListener('input', e => {
  volTouched = Date.now();
  setVolFill(e.target.value);
  if (Date.now() - volSent > 120) { volSent = Date.now(); send({cmd: 'volume', value: +e.target.value}); }
});
$('#nVol').addEventListener('change', e => { setVolFill(e.target.value); send({cmd: 'volume', value: +e.target.value}); });

/* ---------- экраны ---------- */
const PAUSE_OPTS = [[0, 'только без трека'], [60, 'через 1 мин'], [300, 'через 5 мин'], [900, 'через 15 мин']];
const MODES = [['auto', 'Авто'], ['player', 'Плеер'], ['idle', 'Часы']];
const VIZ_OPTS = [
  ['both', 'Спектр: с обеих сторон'], ['left', 'Спектр: слева'], ['right', 'Спектр: справа'],
  ['bottom', 'Спектр: снизу'], ['bottom-corners', 'Спектр: снизу по бокам'],
  ['ring', 'Кольцо вокруг обложки'], ['wave', 'Волна-лента'], ['aurora', 'Сияние и частицы'],
  ['off', 'Выключить'],
];

function displayCard(d) {
  const s = d.settings, c = s.clock;
  const sw = (opt, label, val, title) => `<label class="sw"${title ? ` title="${esc(title)}"` : ''}><input type="checkbox" data-opt="${opt}" ${val ? 'checked' : ''}><span></span>${label}</label>`;
  const pct = v => Math.round((Number.isFinite(+v) ? +v : 1) * 100) + '%';
  const rng = (opt, label, val, min, max) => {
    const v = Number.isFinite(+val) ? +val : 1;
    const fill = (v - min) / (max - min) * 100;
    return `<label class="rng"><span class="rl"><span>${label}</span><b>${pct(v)}</b></span><input type="range" data-opt="${opt}" min="${min}" max="${max}" step="0.05" value="${v}" style="--p:${fill.toFixed(1)}%"></label>`;
  };
  return `<article class="card disp" data-id="${esc(d.id)}">
    <div class="dhead">
      <span class="ico">${ICONS[d.kind] || ICONS.desktop}</span>
      <input class="name" data-name value="${esc(d.name)}" maxlength="40" aria-label="Название экрана">
    </div>
    <div class="meta"><span class="state"><i class="dot ${d.online ? 'on' : ''}"></i>${d.online ? 'в сети' : 'не в сети · ' + ago(d.last_seen)}</span>${d.screen ? ' · ' + esc(d.screen) : ''}</div>
    <div class="seg" role="group" aria-label="Режим экрана">
      ${MODES.map(([m, t]) => `<button data-mode="${m}" aria-pressed="${s.mode === m}">${t}</button>`).join('')}
    </div>
    <div class="opts">
      ${sw('lyrics', 'Текст песен', s.lyrics)}${sw('clock.date', 'Дата', c.date)}
      ${sw('clock.seconds', 'Секунды', c.seconds)}${sw('clock.h24', 'Формат 24 ч', c.h24)}
      ${sw('hype', 'Басы (hype)', s.hype, 'Усиленное отображение басов на басовых треках')}
      ${sw('smart', 'Умный режим', s.smart, 'Сам определяет по звуку: басы, припев или без эффектов')}
      <label class="sel">Часы при паузе
        <select data-opt="idle_after_pause">${PAUSE_OPTS.map(([v, t]) => `<option value="${v}" ${s.idle_after_pause === v ? 'selected' : ''}>${t}</option>`).join('')}</select>
      </label>
      <label class="sel">Визуализация
        <select data-opt="viz">${VIZ_OPTS.map(([v, t]) => `<option value="${v}" ${(s.viz || 'both') === v ? 'selected' : ''}>${t}</option>`).join('')}</select>
      </label>
      ${rng('viz_activity', 'Активность спектра', s.viz_activity, 0.4, 2)}
      ${rng('viz_width', 'Широта спектра', s.viz_width, 0.5, 2)}
    </div>
    <div class="acts">
      <button data-act="reload" ${d.online ? '' : 'disabled'}>Перезагрузить</button>
      <button data-act="forget" ${d.online ? 'disabled' : ''}>Забыть</button>
    </div>
  </article>`;
}
function renderDisplays() {
  const box = $('#displays');
  if (box.contains(document.activeElement) && /INPUT|SELECT/.test(document.activeElement.tagName)) { pendingRender = true; return; }  // не мешаем вводу имени
  pendingRender = false;
  box.innerHTML = snap.displays.map(displayCard).join('');
  $('#noDisplays').hidden = snap.displays.length > 0;
}
$('#displays').addEventListener('focusout', () => { if (pendingRender) setTimeout(renderDisplays, 0); });
$('#displays').addEventListener('click', e => {
  const card = e.target.closest('.disp'); if (!card) return;
  const id = card.dataset.id, btn = e.target.closest('button'); if (!btn) return;
  if (btn.dataset.mode) send({cmd: 'display_set', id, patch: {mode: btn.dataset.mode}});
  else if (btn.dataset.act === 'reload') send({cmd: 'display_reload', id});
  else if (btn.dataset.act === 'forget') send({cmd: 'display_forget', id});
});
$('#displays').addEventListener('input', e => {
  const t = e.target;
  if (!t.matches('input[type=range][data-opt]')) return;
  const box = t.closest('.rng');
  if (box) {
    const out = box.querySelector('b');
    if (out) out.textContent = Math.round(+t.value * 100) + '%';
  }
  t.style.setProperty('--p', ((+t.value - +t.min) / (+t.max - +t.min) * 100).toFixed(1) + '%');
});
$('#displays').addEventListener('change', e => {
  const card = e.target.closest('.disp'); if (!card) return;
  const id = card.dataset.id, t = e.target;
  if (t.matches('[data-name]')) { const name = t.value.trim(); if (name) send({cmd: 'display_set', id, patch: {name}}); return; }
  const opt = t.dataset.opt; if (!opt) return;
  if (opt === 'idle_after_pause') send({cmd: 'display_set', id, patch: {idle_after_pause: +t.value}});
  else if (opt === 'viz') send({cmd: 'display_set', id, patch: {viz: t.value}});
  else if (opt === 'viz_activity' || opt === 'viz_width') send({cmd: 'display_set', id, patch: {[opt]: +t.value}});
  else if (opt.startsWith('clock.')) send({cmd: 'display_set', id, patch: {clock: {[opt.slice(6)]: t.checked}}});
  else send({cmd: 'display_set', id, patch: {[opt]: t.checked}});
});
$('#displays').addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('[data-name]')) e.target.blur(); });
document.querySelectorAll('[data-bulk]').forEach(b => b.onclick = () => send({cmd: 'display_set', id: 'all', patch: {mode: b.dataset.bulk}}));

/* ---------- телефоны по USB ---------- */
function renderPhones() {
  const box = $('#phones'), p = snap.phones;
  if (p === null || p === undefined) { box.innerHTML = '<p class="hint">Не найден adb. Установите Android platform-tools и перезапустите сервер, чтобы управлять телефоном по USB.</p>'; return; }
  if (!p.length) { box.innerHTML = '<p class="hint">Телефон не подключён. Подключите кабель и включите «Отладку по USB».</p>'; return; }
  box.innerHTML = p.map(d => {
    const ready = d.state === 'device';
    const status = ready ? '<span class="state"><i class="dot on"></i>готов</span>'
      : '<span class="warn">' + (d.state === 'unauthorized' ? 'Разрешите этот компьютер на экране телефона' : 'Состояние: ' + esc(d.state)) + '</span>';
    return `<article class="card phone" data-serial="${esc(d.serial)}">
      <div class="dhead"><span class="ico">${ICONS.phone}</span><strong>${esc(d.model || 'Android')}</strong></div>
      <div class="meta">${esc(d.serial)} · ${status}</div>
      <div class="pacts">
        <button data-pa="open" ${ready ? '' : 'disabled'}>Открыть плеер</button>
        <button data-pa="wake" ${ready ? '' : 'disabled'}>Разбудить</button>
        <button data-pa="sleep" ${ready ? '' : 'disabled'}>Погасить</button>
        <button data-pa="stayon_on" ${ready ? '' : 'disabled'}>Не гасить на USB</button>
        <button data-pa="stayon_off" ${ready ? '' : 'disabled'}>Обычный режим</button>
      </div></article>`;
  }).join('');
}
$('#phones').addEventListener('click', e => {
  const b = e.target.closest('button[data-pa]'), card = e.target.closest('.phone'); if (!b || !card) return;
  send({cmd: 'phone', serial: card.dataset.serial, action: b.dataset.pa});
});
$('#phonesRefresh').onclick = () => send({cmd: 'phones_refresh'});

/* ---------- адреса ---------- */
function renderUrls() {
  const u = snap.urls || [];
  $('#urls').innerHTML = (u.length ? u : [location.origin + '/']).map(x => `<a href="${esc(x)}" target="_blank" rel="noopener">${esc(x)}</a>`).join('');
}
/* ---------- голос и уведомления ---------- */
function renderVoice() {
  const online = !!(snap.state && snap.state.online);
  document.querySelectorAll('[data-voice="say"],[data-voice="text"]').forEach(b => {
    if (b.dataset.title === undefined) b.dataset.title = b.title;
    b.disabled = !online;
    b.title = b.dataset.title + (online ? '' : ' (станция не подключена)');
  });
}
function sendVoice(act) {
  const input = $('#voiceText'), text = input.value.trim();
  if (!text) { input.focus(); return; }
  send({cmd: act, text});
}
document.querySelectorAll('[data-voice]').forEach(b => b.onclick = () => sendVoice(b.dataset.voice));
$('#voiceForm').addEventListener('submit', e => e.preventDefault());
$('#voiceText').addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); if (!$('[data-voice="say"]').disabled) sendVoice('say'); }
});

function renderAll() { renderNow(); renderDisplays(); renderPhones(); renderUrls(); renderVoice(); }

renderAll(); setConn(false); connect();
})();
