/* Nurse and doctor working screen. Needs common.js. */
const pc = v => v >= 99.5 ? '>99' : v.toFixed(0);
const ROLE = window.APP.role, ME = window.APP.me;
const AREA = window.APP.area || 'main';
let FTON = false, RFV = {}, ST = null, RANGES = {}, TARGETS = {}, LAST_ADDED = null, RANGE_OK_KEY = null, WARN = {}, WARN_SOURCES = "";

/* ---------------- header + capacity */
function renderCap(s) {
  const c = s.capacity, h = s.hospital;
  $('pillDoc').innerHTML = `Doctors <b>${c.busy}/${c.doctors}</b> busy`;
  $('pillNurse').innerHTML = `Nurses <b>${c.nurses}</b> &middot; ${c.per_nurse} waiting per nurse`;
  $('auto').checked = h.auto_apply; $('quickMode').checked = h.quick_mode;
  const e3 = c.est_new['3'], e2 = c.est_new['2'], e4 = c.est_new['4'];
  let cls, head;
  if (c.waiting === 0 && c.free_doctors > 0) { cls = 'ok'; head = `No wait expected: ${c.free_doctors} of ${c.doctors} doctor${c.doctors > 1 ? 's are' : ' is'} free and nobody is waiting`; }
  else if (e3 < 5) { cls = 'ok'; head = `Little or no wait expected for a new ESI 3 patient (${mins(e3)})`; }
  else if (e3 <= 30) { cls = 'mid'; head = `Wait expected: about ${mins(e3)} for a new ESI 3 patient`; }
  else { cls = 'bad'; head = `Long wait expected: about ${mins(e3)} for a new ESI 3 patient`; }
  const st = s.stats;
  const p90 = st.p90_wait == null ? '' : `<span class="chip" title="9 in 10 patients seen this shift waited less than this">This shift: median ${dur(st.median_wait)}, 90th percentile ${dur(st.p90_wait)}</span>`;
  $('cap').className = 'cap ' + cls;
  const ft = c.ft, ftChip = ft.on || ft.waiting ? `<span class="chip">Fast track: ${ft.waiting} waiting, ${ft.busy}/${ft.staff} busy</span>` : '';
  $('cap').innerHTML = `<span class="head">${esc(head)}</span>${ftChip}<span class="chip">New ESI 2: ${mins(e2)}</span><span class="chip">ESI 3: ${mins(e3)}</span><span class="chip">ESI 4: ${mins(e4)}</span>${p90}<span class="small mute">estimates, if a patient arrived now</span>`;
}

/* ---------------- lists */
function vitals(i) {
  const b = [`${Math.round(i.age)}${i.sex || ''}`], has = v => v !== '' && v != null;
  if (has(i.pulse)) b.push(`HR ${Math.round(i.pulse)}`);
  if (has(i.bpsys)) b.push(`BP ${Math.round(i.bpsys)}/${has(i.bpdias) ? Math.round(i.bpdias) : '?'}`);
  if (has(i.resp)) b.push(`RR ${Math.round(i.resp)}`);
  if (has(i.popct)) b.push(`SpO2 ${Math.round(i.popct)}`);
  if (has(i.temp)) b.push(`T ${(+i.temp).toFixed(1)}`);
  if (has(i.pain)) b.push(`pain ${Math.round(i.pain)}`);
  return b.join(' &middot; ');
}
function who(p) {
  return `<b>${esc(p.label)}</b>${p.name ? ` <span class="small mute">${esc(p.code)}</span>` : ''}
    <div class="small mute">${vitals(p.inputs)}</div><div class="small mute">${esc(RFV[p.inputs.rfv_grp] || '')}</div>`;
}
function targetBar(p) {
  if (p.esi === 1) return `<div class="small over">target: immediate</div>`;
  const pct = Math.min(100, 100 * p.wait_min / p.target_min);
  return `<span class="tbar ${p.over_target ? 'over' : ''}" title="Waited ${Math.round(p.wait_min)} of ${p.target_min} min target"><i style="width:${pct}%"></i></span>
    <div class="small ${p.over_target ? 'over' : 'mute'}">${p.over_target ? 'past' : 'target'} ${p.target_min} min</div>`;
}
function waitRow(p, truth) {
  const flagTag = p.flag ? (p.flag_status === 'dismissed' ? '<span class="tag dis">flag dismissed</span>' : `<span class="tag flag">RISK FLAG${p.flag_status === 'accepted' ? ' &#10003;' : ''}</span>`) : '';
  const up = p.moved_up > 0 ? `<span class="tag up" title="Places gained versus plain ESI order">&#9650;${p.moved_up}</span>` : '';
  const t = (truth && p.demo_truth) ? '<span class="tag truth">turned out critical</span>' : '';
  const qk = p.quick ? `<span class="tag quick" title="Likely sent home without blood tests or scans">QUICK${p.quick_first ? ' &#9650;' : ''}</span>` : '';
  const acts = [];
  if (p.flag && p.flag_status !== 'accepted' && p.flag_status !== 'dismissed')
    acts.push(`<button class="small" onclick="flagAct(${p.id},'accept')">Accept</button>`, `<button class="small" onclick="flagAct(${p.id},'dismiss')">Dismiss</button>`);
  else if (p.flag) acts.push(`<button class="small" onclick="flagAct(${p.id},'reset')">Undo</button>`);
  if (ROLE !== 'head' && FTON) {
    if (p.stream === 'ft') acts.push(`<button class="small" title="Needs tests or admission: back to the main ED, keeping their place by arrival time" onclick="moveStream(${p.id},'main')">&rarr; Main ED</button>`);
    else if (p.esi >= 3 && !(p.flag && p.flag_status !== 'dismissed')) acts.push(`<button class="small" title="Send to the fast-track queue" onclick="moveStream(${p.id},'ft')">&rarr; Fast track</button>`);
  }
  if (ROLE !== 'head') acts.push(`<button class="small" title="Patient left before a doctor saw them" onclick="leftPt(${p.id})">Left</button>`);
  if (ROLE === 'nurse') acts.push(`<button class="small" title="Remove a patient entered by mistake" onclick="removePt(${p.id})">Remove</button>`);
  const risk = p.esi >= 3 ? `risk percentile ${pc(p.pct)}` : '';
  return `<tr class="${p.promoted ? 'promoted' : ''} ${p.esi <= 2 ? 'crit' : ''}"><td class="pos">${p.position}</td><td>${who(p)}
      ${(p.flag || p.promoted || p.quick_first || /Waited over/.test(p.reason)) ? `<div class="why ${p.quick_first ? 'q' : ''}">${esc(p.reason)}</div>` : ''}</td>
    <td><span class="esi esi${p.esi}">ESI ${p.esi}</span></td>
    <td>${dur(p.wait_min)}${targetBar(p)}<div class="small mute">${p.est_wait_min == null ? 'no fast-track staff on duty' : p.est_wait_min < 1 ? 'est. next up' : 'est. start in ' + mins(p.est_wait_min)}</div></td>
    <td>${flagTag}${qk}${up}${t}<div class="small mute">${risk}</div><div class="small mute">${p.notable.map(esc).join(', ')}</div></td>
    <td class="acts">${acts.join(' ')}</td></tr>`;
}
function queueTable(s, truth) {
  if (!s.queue.length) return '<div class="empty">Nobody is waiting.</div>';
  const crit = s.queue.filter(p => p.esi <= 2), rest = s.queue.filter(p => p.esi >= 3);
  const head = '<thead><tr><th>#</th><th>Patient</th><th>ESI</th><th>Waiting</th><th>Model</th><th></th></tr></thead>';
  let body = '';
  if (crit.length) body += `<tr class="band"><td colspan="6">&#9888; ESI 1&ndash;2: seen first. Model flags never move anyone above this line.</td></tr>` + crit.map(p => waitRow(p, truth)).join('');
  if (rest.length) body += `<tr class="band2"><td colspan="6">ESI 3&ndash;5: flagged patients first, then ESI order, first come first served</td></tr>` + rest.map(p => waitRow(p, truth)).join('');
  return `<div class="tscroll"><table>${head}<tbody>${body}</tbody></table></div>`;
}
function render(s) {
  const truth = $('truth').checked;
  FTON = s.capacity.ft.on || s.ft_queue.length > 0 || AREA === 'ft';
  renderStaff(s);
  renderCap(s);
  renderAlerts(s.alerts);
  $('count').textContent = `(${s.queue.length})`;
  $('queue').innerHTML = queueTable(s, truth);
  $('ftQueueCard').hidden = !FTON;
  if (FTON) {
    const f = s.capacity.ft, r = {esi45: 'ESI 4-5', quick: 'QUICK label', off: 'off (moved by staff only)'}[f.routing];
    $('ftCount').textContent = `(${s.ft_queue.length})`;
    $('ftInfo').textContent = `Routing: ${r}. ${f.staff} fast-track staff, ${f.busy} busy. First come first served.`;
    $('ftQueue').innerHTML = s.ft_queue.length ? `<div class="tscroll"><table><thead><tr><th>#</th><th>Patient</th><th>ESI</th><th>Waiting</th><th>Model</th><th></th></tr></thead><tbody>${s.ft_queue.map(p => waitRow(p, truth)).join('')}</tbody></table></div>` : '<div class="empty">Nobody waiting for fast track.</div>';
  }
  $('consult').innerHTML = s.in_consult.length
    ? `<div class="tscroll"><table><thead><tr><th>Patient</th><th>ESI</th><th>Doctor</th><th>In consultation</th><th></th></tr></thead><tbody>${s.in_consult.map(p =>
        `<tr class="${p.doctor_id === ME ? 'mine' : ''}"><td>${who(p)}${p.consult_station === 'fasttrack' ? ' <span class="tag quick">FAST TRACK</span>' : ''}</td><td><span class="esi esi${p.esi}">ESI ${p.esi}</span></td>
         <td>${esc(p.doctor_name || '')}</td><td>${dur(p.elapsed_min)}<div class="small mute">waited ${dur(p.waited_min)}</div></td>
         <td>${ROLE !== 'doctor' ? '' : p.doctor_id === ME ? `<button class="primary" onclick="finishPt(${p.id})">Finish</button>` : `<button class="small" title="Finish for a colleague" onclick="finishPt(${p.id})">Finish</button>`}</td></tr>`).join('')}</tbody></table></div>`
    : '<div class="empty">No consultations in progress.</div>';
  $('seen').innerHTML = s.seen.length ? s.seen.map(p =>
    `${esc(p.label)} &middot; ESI ${p.esi} &middot; waited ${dur(p.waited_min)} &middot; consult ${dur(p.consult_min)}${p.flag ? ' &middot; flagged' : ''}${(truth && p.demo_truth) ? ' &middot; <span class="tag truth">turned out critical</span>' : ''}`).join('<br>')
    : '<span class="mute">No one yet.</span>';
  const st = s.stats;
  $('stats').innerHTML = `<div><b>${st.seen}</b><span class="mute small">patients seen</span></div>
    <div><b>${dur(st.median_wait)}</b><span class="mute small">median wait</span></div>
    <div><b>${dur(st.p90_wait)}</b><span class="mute small">90th percentile wait</span></div>`;
  $('statsNote').innerHTML = (st.n_flagged && st.n_other_esi35)
    ? `ESI 3&ndash;5 average wait: flagged ${mins(st.mean_wait_flagged)} (n=${st.n_flagged}) versus not flagged ${mins(st.mean_wait_other_esi35)} (n=${st.n_other_esi35}).` : '';
  const station = s.user.station || 'main', atFT = station === 'fasttrack';
  if (ROLE === 'nurse') {
    $('ftCard').hidden = AREA !== 'ft' && !atFT; $('ftStation').checked = atFT; $('ftWork').hidden = !atFT;
  }
  if ($('stationSeg')) {
    $('stationSeg').hidden = !FTON && !atFT;
    $('stationSeg').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.s === station));
    $('callBtn').textContent = atFT ? 'Call next fast-track patient' : 'Call next patient';
  }
  if (ROLE === 'doctor' || (ROLE === 'nurse' && atFT)) {
    const c = atFT ? {...s.capacity, free_doctors: s.capacity.ft.free, doctors: s.capacity.ft.staff, waiting: s.ft_queue.length + s.queue.filter(p => p.esi >= 3).length} : s.capacity;
    const mineP = s.in_consult.find(p => p.doctor_id === ME), mine = !!mineP, auto = s.user.auto_next;
    const nxt = atFT ? (s.ft_queue[0] || s.queue.find(p => p.esi >= 3)) : (s.queue[0] || s.ft_queue[0]);
    $('autoNext').checked = auto;
    $('myPt').innerHTML = mineP ? `<div class="mypt"><div class="small mute">You are seeing</div><div class="big">${esc(mineP.label)} <span class="esi esi${mineP.esi}">ESI ${mineP.esi}</span></div>
        <div class="small mute">${vitals(mineP.inputs)} &middot; ${esc(RFV[mineP.inputs.rfv_grp] || '')}</div>
        <div class="small mute">in consultation ${dur(mineP.elapsed_min)}, waited ${dur(mineP.waited_min)}</div>
        <button class="primary bigcall" onclick="finishPt(${mineP.id})">${auto && s.queue.length ? 'Finish and take next patient' : 'Finish'}</button></div>`
      : `<div class="mypt idle">${auto ? (s.queue.length ? 'Waiting for a free doctor slot...' : 'You are free. The next arrival will be given to you.') : 'No patient with you.'}</div>`;
    $('callBtn').hidden = auto;
    $('callBtn').disabled = c.waiting === 0 || c.free_doctors === 0 || (ROLE === 'nurse' && mine);
    $('callInfo').innerHTML = c.free_doctors === 0 ? `All ${c.doctors} ${atFT ? 'fast-track staff are' : 'doctors are'} busy.${mine ? ' Finish your current patient first.' : ''}` : !nxt ? 'Nobody is waiting.' :
      `Next: <b>${esc(nxt.label)}</b> <span class="esi esi${nxt.esi}">ESI ${nxt.esi}</span> waited ${dur(nxt.wait_min)}<div class="small mute">${esc(nxt.reason)}</div>`;
  }
}
async function refresh() { const {ok, data} = await api('/api/state'); if (ok) { ST = data; render(data); } }

/* ---------------- actions */
async function flagAct(id, action) { await api(`/api/patients/${id}/flag`, 'POST', {action}); refresh(); }
async function removePt(id) { if (confirm('Remove this patient? Use this only for an entry made by mistake.')) { await api(`/api/patients/${id}/remove`, 'POST'); refresh(); } }
async function leftPt(id) { if (confirm('Record that this patient left before a doctor saw them?')) { await api(`/api/patients/${id}/left`, 'POST'); refresh(); } }
function renderStaff(s) {
  const st = AREA === 'ft' ? 'fasttrack' : 'main', here = s.on_shift.filter(x => x.station === st);
  const clock = ts => new Date(ts * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
  const docs = here.filter(x => x.role === 'doctor').length, nurses = here.filter(x => x.role === 'nurse').length;
  const plan = AREA === 'ft' ? `Planned fast-track staff: ${s.capacity.ft.staff}` : `Planned on duty: ${s.capacity.doctors} doctors, ${s.capacity.nurses} nurses`;
  const gap = AREA === 'main' && docs && docs < s.capacity.doctors ? ` <span class="over">(${docs} doctor${docs > 1 ? 's' : ''} signed in on shift)</span>` : '';
  $('staffOn').innerHTML = (here.length ? `<div class="whos">${here.map(x => `<span class="who ${x.user_id === ME ? 'me' : ''}"><b>${esc(x.name)}</b> <span class="role ${x.role}">${x.role}</span>
      <span class="small mute">${esc(x.shift_label)} &middot; since ${clock(x.since_ts)}</span></span>`).join('')}</div>`
    : '<div class="mute small">Nobody has started a shift here yet.</div>') + `<div class="small mute" style="margin-top:6px">${plan}${gap}. Waiting-time estimates use the planned numbers.</div>`;
}
async function moveStream(id, stream) {
  const {ok, data} = await api(`/api/patients/${id}/stream`, 'POST', {stream});
  if (!ok) alert(data.error); refresh();
}
async function setStation(st) {
  const {ok, data} = await api('/api/me/station', 'POST', {station: st});
  if (!ok) alert(data.error); refresh();
}
async function finishPt(id) {
  const {ok, data} = await api(`/api/patients/${id}/finish`, 'POST');
  if (ok && data.next && $('callMsg')) $('callMsg').innerHTML = `<div class="undo">Next patient: <b>${esc(data.next.label)}</b></div>`;
  refresh();
}

/* ---------------- nurse form */
const FIELDS = ['name', 'age', 'esi', 'pulse', 'resp', 'popct', 'bpsys', 'bpdias', 'temp', 'pain'];
const VLABEL = {pulse: 'Pulse', resp: 'Resp rate', popct: 'SpO2', bpsys: 'Systolic BP', bpdias: 'Diastolic BP', temp: 'Temp', pain: 'Pain'};
function formData() {
  const n = new Date(), d = n.getDay();
  const f = {name: $('name').value, age: $('age').value, sex: $('sex').value, esi: $('esi').value, rfv_grp: $('rfv').value,
    ambulance: $('ambulance').checked ? '1' : '', injury: $('injury').checked ? '1' : '', hour: n.getHours(), weekend: (d === 0 || d === 6) ? '1' : ''};
  ['pulse', 'resp', 'popct', 'bpsys', 'bpdias', 'temp', 'pain'].forEach(k => f[k] = $(k).value);
  return f;
}
function outOfRange(f) {
  const bad = [];
  for (const [k, [lo, hi]] of Object.entries(RANGES)) {
    const v = f[k]; if (v === '' || v == null) continue;
    const x = +v; if (!(x >= lo && x <= hi)) bad.push(`${VLABEL[k] || k} ${v} (expected ${lo}-${hi})`);
    $(k).classList.toggle('bad', !(x >= lo && x <= hi));
  }
  return bad;
}
function showResult(res) {
  let h = '<div class="rhead">RAPID-Q scoring module</div>';
  if (res.risk !== null && res.esi >= 3) {
    const p = Math.max(0, Math.min(100, res.pct));
    h += `<div class="rrow"><span class="rlab">Risk flag</span><span>${res.flag ? '<span class="tag flag">RISK FLAG</span> <b>Top 10% risk among ESI 3&ndash;5</b>' : '<b>Not flagged</b>'}</span></div>
          <div class="meter" title="Risk percentile among ESI 3-5 patients"><i style="width:${p}%"></i><s style="left:90%"></s></div>
          <div class="small">Higher risk than <b>${pc(res.pct)}%</b> of ESI 3&ndash;5 patients in the training data. A flag needs 90% (the line).</div>`;
  } else if (res.risk !== null) h += `<div class="rrow"><span class="rlab">Risk flag</span><b>ESI ${res.esi}: always seen first</b></div><div class="mute small">Flags only apply to ESI 3&ndash;5.</div>`;
  if (res.esi >= 3 && res.pquick != null)
    h += `<div class="rrow"><span class="rlab">QUICK label</span><span>${res.quick ? '<span class="tag quick">QUICK</span> Likely home without blood tests or scans: fast-track candidate.' : 'Not labelled QUICK: may need tests or admission.'}</span></div>`;
  if (res.notable.length)
    h += `<div class="rrow start"><span class="rlab">Warning signs</span><span class="chips">${res.notable.map(n => `<span class="vchip">${esc(n)}</span>`).join('')}</span></div>
          <div class="small mute">Warning limits from the ${esc(WARN_SOURCES)}. They explain the result; they are not the model's rule.</div>`;
  h += `<div class="small mute" style="margin-top:6px">Estimate without ESI: higher risk than ${pc(res.pct_noesi)}% of patients in the training data.</div>`;
  $('out').innerHTML = `<div class="result ${res.flag ? 'flag' : ''}">${h}</div>` + res.warnings.map(w => `<div class="warn">${esc(w)}</div>`).join('');
}
function warnCheck() {
  const hits = [];
  for (const k of ['pulse', 'resp', 'popct', 'bpsys', 'temp', 'pain']) {
    const w = WARN[k], el = $(k); if (!w || !el) continue;
    const v = el.value, x = +v;
    const past = v !== '' && isFinite(x) && (('gt' in w && x > w.gt) || ('ge' in w && x >= w.ge) || ('lt' in w && x < w.lt) || ('le' in w && x <= w.le));
    el.classList.toggle('alertv', past);
    if (past) hits.push(`${VLABEL[k] || k} ${v}`);
  }
  if ($('vitalHint')) $('vitalHint').innerHTML = hits.length ? `<span class="vwarn">&#9888; Past warning limits: ${hits.map(esc).join(', ')}</span>` : '';
}
function showErr(m) { $('out').innerHTML = '<div class="err"></div>'; $('out').firstChild.textContent = m; }
async function checkRisk() { outOfRange(formData()); const {ok, data} = await api('/api/score', 'POST', formData()); ok ? showResult(data) : showErr(data.error); }
async function addPatient() {
  const f = formData(), bad = outOfRange(f), key = JSON.stringify(f);
  if (bad.length && RANGE_OK_KEY !== key) {       // ask once; a second click with the same values adds anyway
    RANGE_OK_KEY = key;
    $('rangeWarn').innerHTML = `<div class="warn"><b>Check these values:</b> ${bad.map(esc).join('; ')}. They will be treated as not measured. Correct them, or click <b>Add anyway</b>.</div>`;
    $('addBtn').textContent = 'Add anyway';
    return;
  }
  const {ok, data} = await api('/api/patients', 'POST', f);
  if (!ok) return showErr(data.error);
  RANGE_OK_KEY = null; $('rangeWarn').innerHTML = ''; $('addBtn').textContent = 'Add to queue';
  showResult(data.result);
  LAST_ADDED = {id: data.id, label: f.name || 'patient'};
  $('undo').innerHTML = `<div class="undo">Added ${esc(LAST_ADDED.label)}. <button class="small" onclick="undoAdd()">Undo</button></div>`;
  FIELDS.forEach(k => { $(k).value = ''; $(k).classList.remove('bad', 'alertv'); }); warnCheck(); $('sex').value = ''; $('rfv').value = ''; $('ambulance').checked = false; $('injury').checked = false;
  $('name').focus();
  refresh();
}
async function undoAdd() {
  if (!LAST_ADDED) return;
  const {ok, data} = await api(`/api/patients/${LAST_ADDED.id}/remove`, 'POST');
  $('undo').innerHTML = ok ? `<div class="undo">Removed ${esc(LAST_ADDED.label)}.</div>` : `<div class="err">${esc(data.error)}</div>`;
  LAST_ADDED = null; refresh();
}

/* ---------------- init */
(async function init() {
  initTheme();
  if (AREA === 'ft' && $('ftSlot')) { $('ftSlot').replaceWith($('ftQueueCard')); $('mainCard').classList.add('dim'); }
  if (AREA === 'ft' && ROLE === 'nurse') $('ftCard').classList.add('o1');
  const c = await api('/api/config');
  RANGES = c.data.ranges || {}; TARGETS = c.data.target_min || {}; WARN = c.data.warn || {}; WARN_SOURCES = c.data.warn_sources || '';
  $('tgtList').textContent = [2, 3, 4, 5].map(e => `ESI ${e}: ${TARGETS[e]}`).join(', ');
  c.data.rfv.forEach(o => { RFV[o.value] = o.label; if ($('rfv')) { const e = document.createElement('option'); e.value = o.value; e.textContent = o.label; $('rfv').appendChild(e); } });
  const m = c.data.metrics;
  $('metrics').innerHTML =
    `<div><b>${(m.caught * 100).toFixed(1)}%</b><span class="mute small">of critical ESI 3&ndash;5 patients flagged<br>(95% CI ${(m.caught_ci[0] * 100).toFixed(1)}&ndash;${(m.caught_ci[1] * 100).toFixed(1)}%)</span></div>
     <div><b>${(m.flagged_share * 100).toFixed(1)}%</b><span class="mute small">of ESI 3&ndash;5 patients flagged</span></div>
     <div><b>${(m.precision * 100).toFixed(1)}%</b><span class="mute small">of flagged turn out critical</span></div>`;
  $('metricsNote').innerHTML = `Held-out 2022 national survey data. Within ESI 3&ndash;5 the scoring module ranks critical patients with AUROC ${m.auroc_esi35.toFixed(3)} versus ${m.esi_only_auroc_esi35.toFixed(3)} for the ESI level alone. Most flagged patients are <b>not</b> critical: a flag means "look again".`;

  if ($('ftStation')) $('ftStation').onchange = () => setStation($('ftStation').checked ? 'fasttrack' : 'main');
  if ($('stationSeg')) $('stationSeg').querySelectorAll('button').forEach(b => b.onclick = () => setStation(b.dataset.s));
  if (ROLE === 'nurse') {
    $('checkBtn').onclick = checkRisk; $('addBtn').onclick = addPatient;
    ['pulse', 'resp', 'popct', 'bpsys', 'bpdias', 'temp', 'pain'].forEach(k => { $(k).inputMode = 'decimal'; $(k).oninput = () => { outOfRange(formData()); warnCheck(); RANGE_OK_KEY = null; $('addBtn').textContent = 'Add to queue'; $('rangeWarn').innerHTML = ''; }; });
    $('age').inputMode = 'numeric';
  }
  $('callBtn').onclick = async () => {
    const {ok, data} = await api('/api/call-next', 'POST');
    $('callMsg').innerHTML = ok ? `<div class="undo">Now seeing <b>${esc(data.label)}</b>.</div>` : '<div class="err"></div>'; if (!ok) $('callMsg').lastChild.textContent = data.error;
    refresh();
  };
  $('autoNext').onchange = async () => { const r = await api('/api/me/auto-next', 'POST', {on: $('autoNext').checked}); if (!r.ok) alert(r.data.error); refresh(); };
  $('auto').onchange = async () => { await api('/api/settings', 'POST', {auto_apply: $('auto').checked}); refresh(); };
  $('quickMode').onchange = async () => {
    if ($('quickMode').checked && !confirm('Quick-first lowers the average wait but makes complex ESI 3-5 patients wait longer (in the simulation, the slowest 5% waited 9-36 min more). Switch it on?')) { $('quickMode').checked = false; return; }
    await api('/api/settings', 'POST', {quick_mode: $('quickMode').checked}); refresh();
  };
  $('demoBtn').onclick = async () => { const b = $('demoBtn'); b.disabled = true; b.textContent = 'Loading...'; await api('/api/demo', 'POST', {n: 25}); b.disabled = false; b.textContent = 'Add 25 demo patients'; refresh(); };
  $('clearBtn').onclick = async () => { if (confirm('Remove everyone from the waiting list?')) { await api('/api/clear-waiting', 'POST'); refresh(); } };
  $('truth').onchange = () => ST && render(ST);
  $('editStaff').onclick = () => { $('sd').value = ST.hospital.doctors; $('sn').value = ST.hospital.nurses; $('sf').value = ST.hospital.ft_staff; $('sr').value = ST.hospital.ft_routing; $('staffErr').innerHTML = ''; $('staffDlg').showModal(); };
  $('staffCancel').onclick = () => $('staffDlg').close();
  $('staffForm').onsubmit = async e => {
    e.preventDefault();
    const {ok, data} = await api('/api/hospital/staffing', 'POST', {doctors: $('sd').value, nurses: $('sn').value, ft_staff: $('sf').value, ft_routing: $('sr').value});
    if (!ok) { $('staffErr').innerHTML = '<div class="err"></div>'; $('staffErr').firstChild.textContent = data.error; return; }
    $('staffDlg').close(); refresh();
  };
  refresh(); setInterval(refresh, 5000);
})();
