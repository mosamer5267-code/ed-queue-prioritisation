/* Head of ED overview. Needs common.js. */
let OV = null;

function tile(value, label, note, cls = '') {
  return `<div class="tile ${cls}"><b>${value}</b><span>${label}</span>${note ? `<small>${note}</small>` : ''}</div>`;
}

function renderTiles(o) {
  const c = o.capacity, all = o.door_to_doctor[0], f = o.flags;
  const crit = o.waiting_by_esi.filter(r => r.esi <= 2).reduce((a, r) => a + r.waiting, 0);
  const over = o.waiting_by_esi.reduce((a, r) => a + r.over_target, 0);
  const decided = f.accepted + f.dismissed;
  $('tiles').innerHTML = [
    tile(c.waiting, 'waiting now', crit ? `<span class="over">&#9888; ${crit} ESI 1&ndash;2</span>` : 'no ESI 1&ndash;2 waiting', crit ? 'alarm' : ''),
    tile(over, 'past target wait', 'ESI 2&ndash;5', over ? 'warnt' : ''),
    tile(`${c.busy}/${c.doctors}`, 'doctors busy', `${(c.waiting / Math.max(c.doctors, 1)).toFixed(1)} waiting per doctor`),
    tile(dur(all.median), 'median door to doctor', `90th percentile ${dur(all.p90)} &middot; n=${all.n}`),
    tile(`${o.lwbs_pct}%`, 'left without being seen', `${o.lwbs} of ${o.arrivals} arrivals`, o.lwbs ? 'warnt' : ''),
    tile(f.raised, 'Risk flags raised', `${f.share_of_esi35}% of ESI 3&ndash;5 &middot; ${f.accepted} accepted, ${f.dismissed} dismissed, ${f.pending} open` +
      (decided ? ` &middot; dismiss rate ${Math.round(100 * f.dismissed / decided)}%` : '')),
    tile(o.fast_track.on ? o.fast_track.waiting : 'off', 'fast-track queue', o.fast_track.on ? `${o.fast_track.busy}/${o.fast_track.staff} staff busy &middot; longest ${o.fast_track.longest == null ? '-' : dur(o.fast_track.longest)} &middot; routing ${({esi45: 'ESI 4-5', quick: 'QUICK'})[o.fast_track.routing] || 'off'}` : 'set staff and routing in Edit staffing'),
    tile(f.quick, 'labelled QUICK', `fast-track candidates &middot; quick-first ${f.quick_mode ? '<b>on</b> (30-min guard)' : 'off'}`),
  ].join('');
}

function renderTables(o) {
  $('nowTbl').innerHTML = `<div class="tscroll"><table><thead><tr><th>ESI</th><th>Waiting</th><th>Longest wait</th><th>Past target</th><th>Target</th></tr></thead><tbody>` +
    o.waiting_by_esi.map(r => `<tr class="${r.esi <= 2 && r.waiting ? 'crit' : ''}"><td><span class="esi esi${r.esi}">ESI ${r.esi}</span></td><td>${r.waiting}</td>
      <td>${r.longest == null ? '-' : dur(r.longest)}</td><td class="${r.over_target ? 'over' : ''}">${r.over_target}</td>
      <td>${r.esi === 1 ? 'immediate' : r.target + ' min'}</td></tr>`).join('') + '</tbody></table></div>';
  $('d2dTbl').innerHTML = `<div class="tscroll"><table><thead><tr><th>ESI</th><th>Seen</th><th>Median</th><th>90th pct</th><th>Within target</th></tr></thead><tbody>` +
    o.door_to_doctor.map(r => `<tr><td>${r.esi === 'all' ? '<b>All</b>' : `<span class="esi esi${r.esi}">ESI ${r.esi}</span>`}</td><td>${r.n}</td>
      <td>${dur(r.median)}</td><td>${dur(r.p90)}</td><td>${r.within_target_pct == null ? '-' : r.within_target_pct + '%'}</td></tr>`).join('') + '</tbody></table></div>';
  document.querySelectorAll('.win').forEach(e => e.textContent = o.window_hours);
}

/* ---------- chart: bars = arrivals per hour, line = patients the doctors on duty could see per hour (same unit, one axis) */
const hh = ts => new Date(ts * 1000).getHours().toString().padStart(2, '0') + ':00';
function roundedBar(x, y, w, h, r) {           // 4px rounded data end, square at the baseline
  if (h <= 0) return '';
  r = Math.min(r, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}
function renderChart(o) {
  const el = $('chart'), W = Math.max(el.clientWidth, 320), H = 230, m = {l: 34, r: 12, t: 12, b: 26};
  const d = o.by_hour, n = d.length, iw = W - m.l - m.r, ih = H - m.t - m.b;
  const maxV = Math.max(4, ...d.map(r => r.arrivals), ...d.map(r => r.capacity));
  const step = maxV <= 10 ? 2 : maxV <= 25 ? 5 : 10, top = Math.ceil(maxV / step) * step;
  const y = v => m.t + ih - ih * v / top, slot = iw / n, bw = Math.max(3, slot - 2);   // 2px gap between bars
  let g = '';
  for (let v = 0; v <= top; v += step)
    g += `<line class="grid" x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/><text class="ax" x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
  d.forEach((r, i) => { if (i % 3 === 0) g += `<text class="ax" x="${m.l + slot * i + slot / 2}" y="${H - 8}" text-anchor="middle">${hh(r.hour_ts)}</text>`; });
  const bars = d.map((r, i) => `<path class="s1" d="${roundedBar(m.l + slot * i + 1, y(r.arrivals), bw, y(0) - y(r.arrivals), 4)}"/>`).join('');
  // capacity as a step line, with a 2px surface halo so it reads over the bars
  let pts = '';
  d.forEach((r, i) => { const x0 = m.l + slot * i, x1 = x0 + slot; pts += `${i ? 'L' : 'M'}${x0},${y(r.capacity)}L${x1},${y(r.capacity)}`; });
  const line = `<path class="halo" d="${pts}"/><path class="s2" d="${pts}"/>`;
  const last = d[n - 1];
  const lbl = `<text class="dl" x="${W - m.r}" y="${y(last.capacity) - 6}" text-anchor="end">capacity ${last.capacity}/h</text>`;
  const hits = d.map((r, i) => `<rect class="hit" x="${m.l + slot * i}" y="${m.t}" width="${slot}" height="${ih}" data-i="${i}"/>`).join('');
  el.innerHTML = `<svg width="${W}" height="${H}" role="img" aria-label="Arrivals per hour against doctor capacity per hour over the last 24 hours">${g}${bars}${line}${lbl}
    <line class="cross" id="cross" y1="${m.t}" y2="${m.t + ih}" visibility="hidden"/>${hits}</svg>`;
  const tip = $('tip'), cross = el.querySelector('#cross');
  el.querySelectorAll('.hit').forEach(h => {
    const show = ev => {
      const r = d[+h.dataset.i], x = m.l + slot * +h.dataset.i + slot / 2;
      cross.setAttribute('x1', x); cross.setAttribute('x2', x); cross.setAttribute('visibility', 'visible');
      const gap = r.arrivals - r.capacity;
      tip.innerHTML = `<b>${hh(r.hour_ts)}&ndash;${hh(r.hour_ts + 3600)}</b><div><span class="sw s1"></span>Arrivals: ${r.arrivals}</div>
        <div><span class="sw s2"></span>Capacity: ${r.capacity}/h (${r.doctors} doctor${r.doctors > 1 ? 's' : ''})</div>
        <div class="mute">${gap > 0 ? `${gap.toFixed(1)} more than capacity` : 'within capacity'}</div>`;
      tip.hidden = false;
      const b = el.getBoundingClientRect();
      tip.style.left = Math.min(b.left + x + 12, innerWidth - tip.offsetWidth - 8) + 'px';
      tip.style.top = (b.top + scrollY + 10) + 'px';
    };
    h.onmousemove = show; h.onclick = show;
  });
  el.onmouseleave = () => { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); };
  $('legend').innerHTML = `<span><span class="sw s1"></span>Arrivals per hour</span><span><span class="sw s2 ln"></span>Patients the doctors on duty could see per hour (estimate)</span>`;
  $('chartTbl').innerHTML = `<div class="tscroll"><table><thead><tr><th>Hour</th><th>Arrivals</th><th>Doctors</th><th>Capacity /h</th></tr></thead><tbody>` +
    d.map(r => `<tr><td>${hh(r.hour_ts)}</td><td>${r.arrivals}</td><td>${r.doctors}</td><td>${r.capacity}</td></tr>`).join('') + '</tbody></table></div>';
  $('capNote').textContent = `Capacity = doctors on duty x 60 / ${o.avg_consult_min} min, the assumed average consultation time for today's ESI mix. ` +
    'It is an estimate, not a measurement. Doctors per hour come from the staffing changes saved in the app.';
}

function render(o) {
  OV = o;
  renderAlerts(o.alerts); renderTiles(o); renderTables(o); renderChart(o);
  $('pillDoc').innerHTML = `Doctors <b>${o.capacity.busy}/${o.capacity.doctors}</b> busy &middot; nurses <b>${o.capacity.nurses}</b>`;
  $('updated').textContent = 'Updated ' + new Date(o.now * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}
async function refresh() { const {ok, data} = await api('/api/overview'); if (ok) render(data); }

(function init() {
  initTheme();
  window.onThemeChange = () => OV && renderChart(OV);
  $('tblBtn').onclick = () => {
    const show = $('chartTbl').hidden;
    $('chartTbl').hidden = !show; $('chart').hidden = show; $('legend').hidden = show;
    $('tblBtn').textContent = show ? 'Show as chart' : 'Show as table'; $('tblBtn').setAttribute('aria-pressed', show);
  };
  $('editStaff').onclick = () => { $('sd').value = OV.hospital.doctors; $('sn').value = OV.hospital.nurses; $('sf').value = OV.hospital.ft_staff; $('sr').value = OV.hospital.ft_routing; $('staffErr').innerHTML = ''; $('staffDlg').showModal(); };
  $('staffCancel').onclick = () => $('staffDlg').close();
  $('staffForm').onsubmit = async e => {
    e.preventDefault();
    const {ok, data} = await api('/api/hospital/staffing', 'POST', {doctors: $('sd').value, nurses: $('sn').value, ft_staff: $('sf').value, ft_routing: $('sr').value});
    if (!ok) { $('staffErr').innerHTML = '<div class="err"></div>'; $('staffErr').firstChild.textContent = data.error; return; }
    $('staffDlg').close(); refresh();
  };
  let rt; addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => OV && renderChart(OV), 150); });
  refresh(); setInterval(refresh, 15000);
})();
