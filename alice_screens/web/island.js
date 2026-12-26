/* Остров: показывает события, которые присылает сервер (/ws/notices). */
const pill = document.getElementById('pill');
const txt = document.getElementById('txt');
const hint = document.getElementById('hint');
const ico = document.getElementById('ico');
const bar = document.getElementById('bar');

const LAYOUT_ICON = ico.innerHTML;
const DOT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4.5" fill="currentColor"/></svg>';

let hideTimer = 0;

function show(n) {
  const text = (n.text || n.title || '').toString().slice(0, 24);
  if (!text) return;

  const kind = n.kind || 'notice';
  const life = kind === 'layout' ? 1700 : 2600;
  txt.textContent = text;
  pill.dataset.kind = kind;
  ico.innerHTML = kind === 'layout' ? LAYOUT_ICON : DOT_ICON;
  hint.textContent = n.hint || (kind === 'layout' ? 'раскладка' : '');
  bar.style.animationDuration = life + 'ms';

  // заново запускаем анимацию, даже если пилюля уже была видна
  pill.classList.remove('on');
  void pill.offsetWidth;
  pill.classList.add('on');

  clearTimeout(hideTimer);
  hideTimer = setTimeout(() => pill.classList.remove('on'), life);
}

/** Остров живёт всё время, поэтому при обрыве переподключаемся. */
let retry = 0;
function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const ws = new WebSocket(`${proto}://${location.host}/ws/notices`);
  ws.onopen = () => { retry = 0; };
  ws.onmessage = e => {
    try {
      const m = JSON.parse(e.data);
      if (m.type === 'notice') show(m);
    } catch (err) { /* мусор в сокете не должен ломать остров */ }
  };
  ws.onclose = () => setTimeout(connect, Math.min(5000, 500 * ++retry));
}

connect();
