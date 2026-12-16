/* Area picker shown after sign-in. Needs common.js. */
let H = null, pick = null;
const NAME = {main: 'Main ED', ft: 'Fast track'}, STATION = {main: 'main', ft: 'fasttrack'};
const clock = ts => new Date(ts * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});

function staffList(list) {
  if (!list.length) return '<span class="mute">Nobody has started a shift here yet.</span>';
  return list.map(s => `<span class="who"><b>${esc(s.name)}</b> <span class="role ${s.role}">${s.role === 'head' ? 'head' : s.role}</span>
    <span class="mute small">${esc(s.shift_label.split(' ')[0])}, since ${clock(s.since_ts)}</span></span>`).join('');
}
function stat(a) {
  const bits = [`<b>${a.waiting}</b> waiting`];
  if (a.longest != null) bits.push(`longest ${mins(a.longest)}`);
  if (a.esi12) bits.push(`<span class="over">&#9888; ${a.esi12} ESI 1&ndash;2</span>`);
  bits.push(`${a.busy}/${a.planned} ${a.label} busy`);
  return bits.join(' &middot; ');
}
function render(h) {
  H = h; const m = h.areas.main, f = h.areas.ft;
  $('statMain').innerHTML = stat(m); $('staffMain').innerHTML = staffList(m.staff);
  $('statFT').innerHTML = f.on || f.waiting ? stat(f) : '<span class="mute">Fast track is off. Set its staff and routing in Edit staffing.</span>';
  $('staffFT').innerHTML = staffList(f.staff);
  $('ftSub').textContent = f.routing === 'esi45' ? 'ESI 4–5 patients (routing rule set by the department)' :
    f.routing === 'quick' ? 'Patients the model labels QUICK: likely home without blood tests or scans' : 'Not in use at the moment';
  $('goFT').classList.toggle('off', !(f.on || f.waiting));
  const ms = h.my_shift;
  $('myShift').innerHTML = ms ? `On shift: <b>${ms.station === 'fasttrack' ? 'Fast track' : 'Main ED'}</b> &middot; ${esc(ms.shift_label.split(' ')[0])}` : 'Not on shift';
  $('endShift').hidden = !ms;
}
async function refresh() { const {ok, data} = await api('/api/home'); if (ok) render(data); }

function choose(area) {
  pick = area;
  const ms = H && H.my_shift;
  if (ms && ms.station === STATION[area]) { location = '/area/' + area; return; }      // already on shift here
  $('shiftTitle').textContent = `Start your shift in ${NAME[area]}`;
  const h = new Date().getHours(); $('shiftSel').value = h < 8 ? 'night' : h < 16 ? 'morning' : 'evening';
  $('shiftDlg').showModal();
}
$('goMain').onclick = () => choose('main');
$('goFT').onclick = () => choose('ft');
$('justLook').onclick = () => { $('shiftDlg').close(); location = '/area/' + pick; };
$('shiftForm').onsubmit = async e => {
  e.preventDefault();
  const {ok, data} = await api('/api/shift/start', 'POST', {station: STATION[pick], shift: $('shiftSel').value});
  if (!ok) { alert(data.error); return; }
  location = '/area/' + pick;
};
$('endShift').onclick = async () => { if (confirm('End your shift? Your name leaves the board and automatic call-next is switched off.')) { await api('/api/shift/end', 'POST'); refresh(); } };
initTheme(); refresh(); setInterval(refresh, 10000);
