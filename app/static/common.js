/* Shared by the working screen and the overview: API calls, offline banner, theme, small formatters. */
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const mins = m => { if (m == null) return '-'; if (m < 1) return 'now'; const r = Math.round(m); return r < 60 ? `${r} min` : `${Math.floor(r / 60)} h ${r % 60} min`; };
const dur = m => m == null ? '-' : m < 1 ? '<1 min' : mins(m);

function setOffline(off) { const b = $('offline'); if (b) b.hidden = !off; }

async function api(url, method = 'GET', body) {
  let r;
  try {
    r = await fetch(url, {method, headers: {'Content-Type': 'application/json'}, body: body !== undefined ? JSON.stringify(body) : undefined});
  } catch (e) { setOffline(true); return {ok: false, offline: true, data: {error: 'No connection to the server.'}}; }
  setOffline(false);
  if (r.status === 401) { location = '/login'; return {ok: false, data: {}}; }
  let data = {}; try { data = await r.json(); } catch (e) {}
  return {ok: r.ok, data};
}

/* Three colour themes: Teal (default, light), Night (dark) and Sand (warm, light). */
const THEMES = ['light', 'dark', 'sand'], THEME_NAME = {light: 'Teal', dark: 'Night', sand: 'Sand'};
function currentTheme() {
  const t = document.documentElement.dataset.theme;
  if (THEMES.includes(t)) return t;
  return window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
function initTheme() {
  const b = $('themeBtn'); if (!b) return;
  const label = () => { const n = THEMES[(THEMES.indexOf(currentTheme()) + 1) % THEMES.length]; b.textContent = `Theme: ${THEME_NAME[currentTheme()]}`; b.title = `Colour theme. Click for ${THEME_NAME[n]}.`; };
  label();
  b.onclick = () => {
    const t = THEMES[(THEMES.indexOf(currentTheme()) + 1) % THEMES.length];
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem('theme', t); } catch (e) {}
    label();
    if (window.onThemeChange) window.onThemeChange();
  };
}

function renderAlerts(list) {
  const box = $('alerts'); if (!box) return;
  box.innerHTML = list.map(a => `<div class="alert ${a.level}" role="alert"><span class="ico" aria-hidden="true">${a.level === 'critical' ? '&#9888;' : '&#9203;'}</span>
    <b>${a.level === 'critical' ? 'Act now' : 'Attention'}:</b> ${esc(a.text)}</div>`).join('');
}
