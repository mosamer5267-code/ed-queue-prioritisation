/* ED assistant chat panel. Needs common.js. Conversation lives only in this page (not stored). */
(function () {
  const ROLE_ = (window.APP || {}).role;
  const CHIPS = {
    doctor: ['Who is next?', 'How busy are we?', 'Who is past target?', 'Show flagged patients', 'Call next patient', 'Finish my patient'],
    nurse: ['How busy are we?', 'Who has waited longest?', 'Who is past target?', 'Show quick patients', 'How accurate is the flag?'],
    head: ['How busy are we?', 'Door-to-doctor today?', 'Who is past target?', 'How accurate is the flag?'],
  }[ROLE_] || ['How busy are we?'];
  let history = [], busy = false;
  const md = s => esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/_\((.+?)\)_/g, '<i>($1)</i>').replace(/\*(.+?)\*/g, '<i>$1</i>').replace(/\n/g, '<br>');
  function add(cls, html) { const d = document.createElement('div'); d.className = 'ai-msg ' + cls; d.innerHTML = html; $('aiMsgs').appendChild(d); $('aiMsgs').scrollTop = 1e9; return d; }
  function open(o) { $('aiPanel').hidden = !o; $('aiFab').setAttribute('aria-expanded', o); if (o) $('aiIn').focus(); }
  async function send(text) {
    if (busy || !text.trim()) return;
    busy = true; $('aiIn').value = '';
    add('me', esc(text)); history.push({role: 'user', content: text});
    const wait = add('bot', '<span class="mute">Thinking&hellip;</span>');
    const {ok, data} = await api('/api/assistant', 'POST', {messages: history.slice(-12)});
    busy = false;
    if (!ok) { wait.innerHTML = `<span class="over">${esc(data.error || 'Something went wrong.')}</span>`; history.pop(); return; }
    wait.innerHTML = md(data.reply);
    history.push({role: 'assistant', content: data.reply + (data.action ? ` [proposed: ${data.action.summary}]` : '')});
    if (data.action) {
      const c = add('bot act', `<div><b>Confirm action</b></div><div>${esc(data.action.summary)}</div>
        <div class="btns"><button class="small" data-c="0">Cancel</button><button class="small primary" data-c="1">Confirm</button></div>`);
      c.querySelectorAll('button').forEach(b => b.onclick = async () => {
        c.querySelectorAll('button').forEach(x => x.disabled = true);
        const r = await api('/api/assistant/confirm', 'POST', {token: data.action.token, confirm: b.dataset.c === '1'});
        const msg = r.ok ? r.data.message : (r.data.error || 'Failed.');
        add(r.ok ? 'bot done' : 'bot', r.ok ? '&#10003; ' + esc(msg) : `<span class="over">${esc(msg)}</span>`);
        history.push({role: 'assistant', content: msg});
        if (typeof refresh === 'function') refresh();
      });
    }
  }
  $('aiFab').onclick = () => open($('aiPanel').hidden);
  $('aiClose').onclick = () => open(false);
  $('aiForm').onsubmit = e => { e.preventDefault(); send($('aiIn').value); };
  $('aiChips').innerHTML = CHIPS.map(c => `<button type="button" class="small">${esc(c)}</button>`).join('');
  $('aiChips').querySelectorAll('button').forEach(b => b.onclick = () => send(b.textContent));
  api('/api/assistant/status').then(({ok, data}) => {
    if (!ok) return;
    $('aiMode').textContent = data.mode === 'claude' ? ` · Claude (${data.model})` : ' · offline helper';
    add('bot', data.mode === 'claude'
      ? 'Hi. Ask me about the queue, or tell me what to do. I propose actions; you confirm them.'
      : 'Hi. I am the offline helper (no AI key set), so I understand short requests like the buttons below. Type <b>help</b> for the list.');
  });
  addEventListener('keydown', e => { if (e.key === 'Escape' && !$('aiPanel').hidden) open(false); });
})();
