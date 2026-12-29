'use strict';
const $ = (s) => document.querySelector(s);
const MAX_MB = 10;
const ALLOWED = ['.pdf', '.txt', '.md', '.docx'];

// ---- identity ----
// dev mode: demo identity sent as X-* headers.  cognito mode: ID token sent as a Bearer token.
let authMode = 'dev';
const ident = JSON.parse(localStorage.getItem('atlas_ident') || '{"user":"anonymous","role":"member","tenant":"default"}');
if (ident.role === 'user') ident.role = 'member';
const tok = JSON.parse(sessionStorage.getItem('atlas_tokens') || 'null');   // {id_token, refresh_token}
let tokens = tok;
function saveTokens(t) { tokens = t; t ? sessionStorage.setItem('atlas_tokens', JSON.stringify(t)) : sessionStorage.removeItem('atlas_tokens'); }
function applyIdentity() {
  $('#user-id').value = ident.user; $('#role').value = ident.role; $('#tenant-id').value = ident.tenant;
  applyRole(ident.role);
}
$('#apply-id').onclick = () => {
  ident.user = $('#user-id').value.trim() || 'anonymous';
  ident.role = $('#role').value;
  ident.tenant = $('#tenant-id').value.trim() || 'default';
  localStorage.setItem('atlas_ident', JSON.stringify(ident));
  applyIdentity(); resetUi(); toast('Identity applied');
};
function resetUi() { convId = null; clearChat(); if (ident.role !== 'super_admin') loadConvos(); showTab(current); }

async function refreshTokens() {
  if (!tokens?.refresh_token) return false;
  try {
    const r = await fetch('/auth/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: tokens.refresh_token }) });
    if (!r.ok) return false;
    const d = await r.json(); saveTokens({ ...tokens, id_token: d.id_token }); return true;
  } catch { return false; }
}
function authHeaders() {
  return authMode === 'cognito' ? { Authorization: `Bearer ${tokens?.id_token || ''}` }
    : { 'X-User-Id': ident.user, 'X-Role': ident.role, 'X-Tenant-Id': ident.tenant };
}
let inflight = 0;
async function api(path, opts = {}, retried = false) {    // every call shows the global loading bar
  inflight++; $('#loader').classList.add('on');
  try { return await _api(path, opts, retried); }
  finally { if (--inflight === 0) $('#loader').classList.remove('on'); }
}
async function _api(path, opts = {}, retried = false) {
  const r = await fetch(path, { ...opts, headers: { ...authHeaders(), ...(opts.headers || {}) } });
  if (r.status === 401 && authMode === 'cognito' && !path.startsWith('/auth/')) {
    if (!retried && await refreshTokens()) return _api(path, opts, true);
    saveTokens(null); showLogin('Session expired. Please sign in again.'); throw new Error('Not signed in');
  }
  let data = null; try { data = await r.json(); } catch { /* empty body */ }
  if (!r.ok) throw new Error((data && (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail))) || `HTTP ${r.status}`);
  return data;
}

// ---- login (cognito mode) ----
let pendingChallenge = null;   // {email, session} when Cognito asks for a new password
function showLogin(msg = '', bad = false) {
  $('#login').hidden = false; const m = $('#login-msg'); m.textContent = msg; m.className = bad ? 'muted bad' : 'muted';
}
async function postJson(path, body) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Request failed');
  return d;
}
// ---- forgot password: 'request' (enter email) -> 'confirm' (code + new password) -> back to sign in ----
let resetMode = null;
const RESET_LABEL = { request: 'Send reset code', confirm: 'Reset password' };
function setResetMode(mode) {
  resetMode = mode;
  pendingChallenge = null;
  const reset = mode !== null;
  $('#login-pw-wrap').hidden = reset; $('#login-password').required = !reset;
  $('#login-code').hidden = mode !== 'confirm'; $('#login-code').required = mode === 'confirm';
  $('#login-new-wrap').hidden = mode !== 'confirm'; $('#login-new').required = mode === 'confirm';
  $('#forgot-link').hidden = reset; $('#back-link').hidden = !reset;
  $('#login-btn').textContent = reset ? RESET_LABEL[mode] : 'Sign in';
  if (!reset) { $('#login-code').value = ''; $('#login-new').value = ''; }
}
$('#forgot-link').onclick = () => { setResetMode('request'); showLogin('Enter your email and we will send you a verification code.'); $('#login-email').focus(); };
$('#back-link').onclick = () => { setResetMode(null); showLogin(''); };
async function handleReset() {
  const email = $('#login-email').value.trim(), btn = $('#login-btn');
  btn.disabled = true; btn.textContent = 'Please wait…';
  try {
    if (resetMode === 'request') {
      const d = await postJson('/auth/forgot-password', { email });
      setResetMode('confirm');
      showLogin(d.message + ' Enter it below with your new password.');
      $('#login-code').focus();
    } else {
      await postJson('/auth/reset-password', { email, code: $('#login-code').value.trim(), new_password: $('#login-new').value });
      setResetMode(null); $('#login-password').value = '';
      showLogin('Password changed. Sign in with your new password.');
    }
  } catch (err) { showLogin(err.message, true); }
  finally { btn.disabled = false; btn.textContent = resetMode ? RESET_LABEL[resetMode] : 'Sign in'; }
}

$('#login-form').onsubmit = async (e) => {
  e.preventDefault();
  if (resetMode) return handleReset();
  const email = $('#login-email').value.trim(), pw = $('#login-password').value;
  const btn = $('#login-btn'), label = btn.textContent;
  btn.disabled = true; btn.textContent = 'Please wait…';
  try {
    let d;
    if (pendingChallenge) {
      d = await postJson('/auth/new-password', { email: pendingChallenge.email, new_password: $('#login-new').value, session: pendingChallenge.session });
    } else {
      d = await postJson('/auth/login', { email, password: pw });
      if (d.challenge === 'NEW_PASSWORD_REQUIRED') {
        pendingChallenge = { email, session: d.session };
        $('#login-new-wrap').hidden = false; $('#login-new').focus();
        $('#login-btn').textContent = 'Set password & sign in';
        return showLogin('First sign-in: choose a new password.');
      }
    }
    pendingChallenge = null; $('#login-new-wrap').hidden = true; $('#login-btn').textContent = 'Sign in';
    $('#login-password').value = ''; $('#login-new').value = '';
    saveTokens(d); await enterApp();
  } catch (err) { showLogin(err.message, true); }
  finally { btn.disabled = false; btn.textContent = pendingChallenge ? 'Set password & sign in' : 'Sign in'; }
};
document.querySelectorAll('.pw-toggle').forEach((b) => b.onclick = () => {
  const inp = document.getElementById(b.dataset.target), show = inp.type === 'password';
  inp.type = show ? 'text' : 'password'; b.textContent = show ? 'Hide' : 'Show';
  b.setAttribute('aria-label', show ? 'Hide password' : 'Show password'); inp.focus();
});
$('#logout').onclick = () => { saveTokens(null); location.reload(); };

async function enterApp() {
  try {
    const me = await api('/auth/me');
    ident.user = me.user_id; ident.role = me.role; ident.tenant = me.tenant_id;
    applyRole(me.role);
    $('#who').textContent = `${me.user_id} · ${me.tenant_id} · ${me.role}`;
    $('#login').hidden = true; resetUi();
  } catch (err) { if (err.message !== 'Not signed in') showLogin(err.message, true); }
}

function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); setTimeout(() => t.classList.remove('show'), 2500); }
const fmtSize = (b) => b == null ? '' : b < 1048576 ? (b / 1024).toFixed(0) + ' KB' : (b / 1048576).toFixed(1) + ' MB';
const fmtDate = (s) => new Date(s).toLocaleString();
function el(tag, props = {}, ...kids) {           // safe DOM builder: text is never parsed as HTML
  const e = Object.assign(document.createElement(tag), props);
  kids.flat().forEach((k) => e.append(k));
  return e;
}

function loadingRow(tbodySel, cols) {   // only when empty, so polling refreshes don't flicker
  const t = $(tbodySel);
  if (!t.children.length) t.append(el('tr', { className: 'loading-row' }, el('td', { colSpan: cols, textContent: 'Loading…' })));
}

// ---- tabs ----
let current = 'chat', pollTimer = null;
function applyRole(role) {
  document.body.classList.toggle('not-admin', role !== 'admin');
  const allowed = [];
  document.querySelectorAll('nav button').forEach((b) => {
    const ok = b.dataset.roles.split(' ').includes(role); b.hidden = !ok; if (ok) allowed.push(b.dataset.tab);
  });
  if (!allowed.includes(current)) current = allowed[0];
}
document.querySelectorAll('nav button').forEach((b) => b.onclick = () => showTab(b.dataset.tab));
function showTab(name) {
  current = name;
  document.querySelectorAll('nav button').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.id === 'tab-' + name));
  $('#convos-wrap').style.display = name === 'chat' ? '' : 'none';
  clearTimeout(pollTimer);
  if (name === 'documents') loadDocs();
  if (name === 'approvals') loadApprovals();
  if (name === 'metrics') loadMetrics();
  if (name === 'team') loadTeam();
  if (name === 'platform') loadPlatform();
}

// ---- chat ----
let convId = null, busy = false;
const msgs = $('#messages');
function clearChat() { msgs.replaceChildren(el('div', { className: 'empty', textContent: 'Ask a question about your documents.' })); }
function scrollDown() { msgs.scrollTop = msgs.scrollHeight; }
function nearBottom() { return msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 80; }

// Citations: "[2]" in an answer becomes a button when source 2 exists. Only text nodes and buttons are created
// (never innerHTML), so model or document text cannot inject markup.
function renderBody(body, text, sources) {
  const known = new Map((sources || []).map((s) => [s.n, s]));
  const nodes = [];
  String(text ?? '').split(/(\[\d+\])/).forEach((part) => {
    const m = /^\[(\d+)\]$/.exec(part), s = m && known.get(Number(m[1]));
    if (s) {
      const b = el('button', { type: 'button', className: 'cite', textContent: part, title: srcLabel(s) });
      b.dataset.n = s.n; b.onclick = () => showSource(b.closest('.msg'), s); nodes.push(b);
    } else if (part) nodes.push(document.createTextNode(part));
  });
  body.replaceChildren(...nodes);
}
function srcLabel(s) { return `${s.filename}${s.page ? ', page ' + s.page : ''}`; }
function sourcesRow(sources) {
  return el('div', { className: 'sources' }, sources.map((s) => {
    const b = el('button', { type: 'button', textContent: `[${s.n}] ${s.filename}${s.page ? ' p.' + s.page : ''}`, title: 'Show the passage' });
    b.dataset.n = s.n; b.onclick = () => showSource(b.closest('.msg'), s); return b;
  }));
}
// Click a citation: show the passage the answer was based on, with a button to open the original file.
function showSource(msgEl, s) {
  const old = msgEl.querySelector('.srcpanel'), same = old && old.dataset.n === String(s.n);
  old?.remove();
  msgEl.querySelectorAll('button.on[data-n]').forEach((b) => b.classList.remove('on'));
  if (same) return;
  const panel = el('div', { className: 'srcpanel' },
    el('div', { className: 'srchead', textContent: `[${s.n}] ${srcLabel(s)}` }),
    s.text ? el('blockquote', { textContent: s.text })
           : el('div', { className: 'muted', textContent: 'The passage text was not saved for this older answer.' }),
    el('button', { type: 'button', className: 'srcopen', onclick: () => openDocument(s),
      textContent: s.page ? `Open document at page ${s.page}` : 'Open document' }));
  panel.dataset.n = s.n;
  (msgEl.querySelector('.sources') || msgEl.querySelector('.body')).after(panel);
  msgEl.querySelectorAll(`button[data-n="${s.n}"]`).forEach((b) => b.classList.add('on'));
}
async function openDocument(s) {
  const w = window.open('about:blank', '_blank');   // opened right away (inside the click) so pop-up blockers allow it
  if (w) w.opener = null;
  try {
    const r = await api(`/documents/${encodeURIComponent(s.doc_id)}/link${s.page ? '?page=' + s.page : ''}`);
    if (!/^https?:\/\//i.test(r.url)) throw new Error('Unexpected link');
    if (!w) return toast('Pop-up blocked. Allow pop-ups for this site to open documents.');
    w.location.href = r.url;
  } catch (e) { w?.close(); toast(e.message); }
}
function addFeedback(m, messageId) {
  const up = el('button', { textContent: '👍', title: 'Helpful' });
  const down = el('button', { textContent: '👎', title: 'Not helpful' });
  const send = async (rating) => {
    try { await api('/feedback', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message_id: messageId, rating }) });
      up.classList.toggle('on', rating === 1); down.classList.toggle('on', rating === -1); toast('Thanks for the feedback'); }
    catch (e) { toast(e.message); }
  };
  up.onclick = () => send(1); down.onclick = () => send(-1);
  m.append(el('div', { className: 'fb' }, up, down));
}
function addMsg(role, text, extra = {}) {
  msgs.querySelector('.empty')?.remove();
  const body = el('div', { className: 'body' });
  const m = el('div', { className: `msg ${role}${extra.blocked ? ' blocked' : ''}${extra.error ? ' error' : ''}` }, body);
  renderBody(body, text, extra.sources);
  if (extra.sources?.length) m.append(sourcesRow(extra.sources));
  if (extra.messageId) addFeedback(m, extra.messageId);
  msgs.append(m); scrollDown(); return m;
}

// POST /chat/stream and read the answer as it is written (newline-delimited JSON events).
async function openChatStream(payload) {
  const go = () => fetch('/chat/stream', { method: 'POST', body: payload,
    headers: { 'Content-Type': 'application/json', ...authHeaders() } });
  let r = await go();
  if (r.status === 401 && authMode === 'cognito') {
    if (await refreshTokens()) r = await go();
    else { saveTokens(null); showLogin('Session expired. Please sign in again.'); throw new Error('Not signed in'); }
  }
  if (!r.ok) {
    let d = null; try { d = await r.json(); } catch { /* not JSON */ }
    throw new Error((d && (typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail))) || `HTTP ${r.status}`);
  }
  return r;
}
// Reveals text at a steady typing pace. The model sends its answer in a few bursts (often the whole text within a
// fraction of a second), so showing each burst as it arrives looks instant. A small backlog is typed at a fixed
// speed; a large one speeds up, so even a long answer finishes typing in roughly a second and a half.
function makeTyper(draw) {
  let target = '', shown = 0, raf = 0, last = 0, finished = false, onDrained = null;
  const step = (t) => {
    const dt = Math.min(last ? t - last : 16.7, 50); last = t;
    const backlog = target.length - shown;
    if (backlog > 0) shown = Math.min(target.length, shown + Math.ceil(Math.max(3, backlog / 30) * dt / 16.7));
    draw(target.slice(0, shown));
    if (shown < target.length || !finished) raf = requestAnimationFrame(step);
    else { raf = 0; last = 0; onDrained?.(); }
  };
  return {
    push(piece) {
      target += piece;
      if (document.hidden) shown = target.length;          // a background tab does not animate: just show it
      if (!raf) raf = requestAnimationFrame(step);
    },
    // resolves once everything that arrived has been typed (with a timeout so it can never hang)
    async finish() {
      finished = true;
      if (!raf || shown >= target.length) return;
      await Promise.race([new Promise((res) => { onDrained = res; }), new Promise((res) => setTimeout(res, 10000))]);
    },
    stop() { if (raf) cancelAnimationFrame(raf); raf = 0; },
  };
}
async function streamAnswer(text, bubble) {
  const body = bubble.querySelector('.body');
  let sources = [], done = null, typing = false;
  const typer = makeTyper((partial) => {
    const stick = nearBottom();
    renderBody(body, partial, sources);
    if (stick) scrollDown();
  });
  try {
    const r = await openChatStream(JSON.stringify({ message: text, ...(convId ? { conversation_id: convId } : {}) }));
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = '';
    const handle = (e) => {
      if (e.type === 'sources') sources = e.sources;
      else if (e.type === 'status') { if (!typing) renderBody(body, e.text, []); }   // "Searching…" while waiting
      else if (e.type === 'delta') { typing = true; bubble.classList.remove('typing'); typer.push(e.text); }
      else if (e.type === 'done') done = e;
      else if (e.type === 'error') throw new Error(e.message || 'Something went wrong');
    };
    for (;;) {
      const { value, done: end } = await reader.read();
      if (end) break;
      buf += dec.decode(value, { stream: true });
      for (let i = buf.indexOf('\n'); i >= 0; i = buf.indexOf('\n')) {
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
        if (line) handle(JSON.parse(line));
      }
    }
    if (!done) throw new Error('The connection was interrupted before the answer finished.');
    await typer.finish();     // let the typing catch up before the final answer replaces it
    return done;
  } finally { typer.stop(); }
}
$('#chat-form').onsubmit = async (e) => {
  e.preventDefault();
  const input = $('#chat-input'), text = input.value.trim();
  if (!text || busy) return;
  busy = true; $('#send').disabled = true; input.value = ''; autosize();
  addMsg('user', text);
  const bubble = addMsg('assistant', 'Thinking'); bubble.classList.add('typing');
  try {
    const r = await streamAnswer(text, bubble);
    // The final event is authoritative: it can differ from the streamed text (refusal wording, output guardrail).
    bubble.classList.remove('typing');
    renderBody(bubble.querySelector('.body'), r.answer, r.sources);
    if (r.blocked) bubble.classList.add('blocked');
    if (r.sources?.length) bubble.append(sourcesRow(r.sources));
    if (r.message_id) addFeedback(bubble, r.message_id);
    scrollDown();
    const isNew = !convId; convId = r.conversation_id;
    if (r.approval_id) toast('Approval request submitted');
    if (isNew) loadConvos();
  } catch (err) {
    bubble.remove(); addMsg('assistant', err.message, { error: true });
  } finally { busy = false; $('#send').disabled = false; input.focus(); }
};
const input = $('#chat-input');
function autosize() { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 140) + 'px'; }
input.addEventListener('input', autosize);
input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#chat-form').requestSubmit(); } });

async function loadConvos() {
  try {
    const list = await api('/conversations');
    $('#convos').replaceChildren(...list.map((c) => {
      const li = el('li', { textContent: c.title || '(untitled)', title: c.title || '' });
      if (c.id === convId) li.classList.add('active');
      li.onclick = () => openConvo(c.id);
      return li;
    }));
  } catch (e) { toast(e.message); }
}
async function openConvo(id) {
  try {
    const rows = await api('/conversations/' + id);
    convId = id; msgs.replaceChildren();
    rows.forEach((m) => addMsg(m.role, m.content, { sources: m.sources, blocked: m.blocked,
      messageId: m.role === 'assistant' ? m.id : null }));
    loadConvos(); scrollDown();
  } catch (e) { toast(e.message); }
}
$('#new-chat').onclick = () => { convId = null; clearChat(); loadConvos(); input.focus(); };

// ---- documents ----
$('#file').onchange = async (e) => {
  const f = e.target.files[0]; e.target.value = '';
  if (!f) return;
  const ext = '.' + f.name.split('.').pop().toLowerCase();
  if (!ALLOWED.includes(ext)) return setUpload(`Unsupported type. Allowed: ${ALLOWED.join(', ')}`, true);
  if (f.size > MAX_MB * 1048576) return setUpload(`File too large (max ${MAX_MB} MB)`, true);
  setUpload(`Uploading ${f.name}…`);
  const fd = new FormData(); fd.append('file', f);
  try { await api('/documents/upload', { method: 'POST', body: fd });
    setUpload(`${f.name} uploaded. It will be searchable when its status is "ready".`); loadDocs(); }
  catch (err) { setUpload(err.message, true); }
};
function setUpload(msg, bad) { const s = $('#upload-msg'); s.textContent = msg; s.style.color = bad ? 'var(--bad)' : ''; }
async function loadDocs() {
  loadingRow('#docs', 5);
  try {
    const docs = await api('/documents');
    $('#docs').replaceChildren(...docs.map((d) => el('tr', {},
      el('td', {}, d.filename, d.error ? el('div', { className: 'err', textContent: d.error }) : ''),
      el('td', {}, el('span', { className: `pill s-${d.status}`, textContent: d.status })),
      el('td', { textContent: d.chunk_count }), el('td', { textContent: fmtSize(d.size_bytes) }),
      el('td', { textContent: fmtDate(d.created_at) }))));
    if (!docs.length) $('#docs').append(el('tr', {}, el('td', { colSpan: 5, className: 'muted', textContent: 'No documents yet.' })));
    clearTimeout(pollTimer);
    if (current === 'documents' && docs.some((d) => ['uploaded', 'processing'].includes(d.status))) pollTimer = setTimeout(loadDocs, 4000);
  } catch (e) { toast(e.message); }
}

// ---- approvals ----
$('#approval-filter').onchange = loadApprovals;
async function loadApprovals() {
  const st = $('#approval-filter').value;
  $('#approval-note').textContent = ident.role === 'admin' ? 'Showing all requests in this workspace.' : 'Showing your requests. Admins decide them.';
  loadingRow('#approvals', 6);
  try {
    const rows = await api('/approvals' + (st ? '?status=' + st : ''));
    $('#approvals').replaceChildren(...rows.map((a) => {
      const actions = el('td');
      if (a.status === 'pending' && ident.role === 'admin') {
        for (const [act, cls, label] of [['approve', 'ok', 'Approve'], ['reject', 'no', 'Reject']]) {
          actions.append(el('button', { className: `rowbtn ${cls}`, textContent: label, onclick: () => decide(a.id, act) }));
        }
      } else if (a.decided_by) actions.append(el('span', { className: 'muted', textContent: `by ${a.decided_by}${a.decision_note ? ': ' + a.decision_note : ''}` }));
      return el('tr', {}, el('td', { textContent: a.request_type }), el('td', { textContent: a.payload?.request || '' }),
        el('td', { textContent: a.requested_by }), el('td', {}, el('span', { className: `pill s-${a.status}`, textContent: a.status })),
        el('td', { textContent: fmtDate(a.created_at) }), actions);
    }));
    if (!rows.length) $('#approvals').append(el('tr', {}, el('td', { colSpan: 6, className: 'muted', textContent: 'Nothing here.' })));
  } catch (e) { toast(e.message); }
}
async function decide(id, action) {
  const note = prompt(`Optional note for ${action}:`, '');
  if (note === null) return;
  try { await api(`/approvals/${id}/${action}`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ note: note || null }) }); toast(`Request ${action}d (recorded only; no action executed)`); loadApprovals(); }
  catch (e) { toast(e.message); }
}

// ---- team (organization admin) ----
function inviteNote(sel, r, what) {
  const m = $(sel); m.style.color = '';
  m.textContent = r.temporary_password
    ? `${what} created. Temporary password (shown once): ${r.temporary_password}`
    : `${what} invited. They will receive an email with a temporary password.`;
}
function fail(sel, err) { const m = $(sel); m.textContent = err.message; m.style.color = 'var(--bad)'; }
$('#invite-form').onsubmit = async (e) => {
  e.preventDefault();
  const b = e.submitter; if (b) { b.disabled = true; b.textContent = 'Inviting…'; }
  try {
    const r = await api('/team/invite', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: $('#invite-email').value.trim() }) });
    $('#invite-email').value = ''; inviteNote('#invite-msg', r, 'Member'); loadTeam();
  } catch (err) { fail('#invite-msg', err); }
  finally { if (b) { b.disabled = false; b.textContent = 'Invite member'; } }
};
async function loadTeam() {
  loadingRow('#team', 5);
  try {
    const rows = await api('/team');
    $('#team').replaceChildren(...rows.map((u) => {
      const act = el('td');
      if (u.role === 'member') {
        const off = u.status !== 'disabled';
        act.append(el('button', { className: `rowbtn ${off ? 'no' : 'ok'}`, textContent: off ? 'Remove access' : 'Restore',
          onclick: async () => { try { await api(`/team/${encodeURIComponent(u.email)}/${off ? 'disable' : 'enable'}`, { method: 'POST' }); loadTeam(); } catch (e) { toast(e.message); } } }));
      }
      return el('tr', {}, el('td', { textContent: u.email }), el('td', { textContent: u.role }),
        el('td', {}, el('span', { className: `pill s-${u.status}`, textContent: u.status })),
        el('td', { textContent: u.invited_by || '' }), act);
    }));
  } catch (e) { toast(e.message); }
}

// ---- organizations (super admin) ----
$('#org-form').onsubmit = async (e) => {
  e.preventDefault();
  const b = e.submitter; if (b) { b.disabled = true; b.textContent = 'Creating…'; }
  try {
    const r = await api('/platform/tenants', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: $('#org-name').value.trim(), admin_email: $('#org-admin').value.trim() }) });
    $('#org-name').value = ''; $('#org-admin').value = ''; inviteNote('#org-msg', r, `Admin for "${r.name}"`); loadPlatform();
  } catch (err) { fail('#org-msg', err); }
  finally { if (b) { b.disabled = false; b.textContent = 'Create organization'; } }
};
async function loadPlatform() {
  loadingRow('#orgs', 7);
  try {
    const rows = await api('/platform/tenants');
    $('#orgs').replaceChildren(...rows.map((o) => {
      const on = o.status === 'active';
      return el('tr', {}, el('td', { textContent: o.name }), el('td', { textContent: o.id }),
        el('td', {}, el('span', { className: `pill s-${o.status}`, textContent: o.status })),
        el('td', { textContent: o.users }), el('td', { textContent: o.documents }), el('td', { textContent: o.answers_30d }),
        el('td', {}, el('button', { className: `rowbtn ${on ? 'no' : 'ok'}`, textContent: on ? 'Suspend' : 'Activate',
          onclick: async () => { if (on && !confirm(`Suspend ${o.name}? Its users will lose access.`)) return;
            try { await api(`/platform/tenants/${o.id}/${on ? 'suspend' : 'activate'}`, { method: 'POST' }); loadPlatform(); } catch (e) { toast(e.message); } } })));
    }));
    if (!rows.length) $('#orgs').append(el('tr', {}, el('td', { colSpan: 7, className: 'muted', textContent: 'No organizations yet.' })));
  } catch (e) { toast(e.message); }
}

// ---- metrics ----
$('#metrics-refresh').onclick = loadMetrics; $('#metrics-days').onchange = loadMetrics;
const card = (title, big, rows = []) => el('div', { className: 'card' }, el('h3', { textContent: title }),
  big != null ? el('div', { className: 'big', textContent: big }) : '',
  rows.map(([k, v]) => el('div', { className: 'row' }, el('span', { textContent: k }), el('b', { textContent: v }))));
async function loadMetrics() {
  $('#metric-cards').replaceChildren(el('div', { className: 'muted', textContent: 'Loading…' }));
  try {
    const m = await api('/metrics?days=' + $('#metrics-days').value);
    const obj = (o) => Object.entries(o).length ? Object.entries(o) : [['none', 0]];
    $('#metric-cards').replaceChildren(
      card('Answer latency (p50)', m.answer_latency_ms.p50 == null ? '–' : m.answer_latency_ms.p50 + ' ms',
        [['avg', (m.answer_latency_ms.avg ?? '–') + ' ms'], ['p95', (m.answer_latency_ms.p95 ?? '–') + ' ms'], ['answers', m.answer_latency_ms.count]]),
      card('Chat events', null, obj(m.chat_events)), card('Documents', null, obj(m.documents)),
      card('Approvals', null, obj(m.approvals)),
      card('Feedback', null, [['👍 helpful', m.feedback.up], ['👎 not helpful', m.feedback.down]]),
      card('Ingest failures', m.ingest_failures));
  } catch (e) { $('#metric-cards').replaceChildren(el('div', { className: 'muted', textContent: e.message })); }
}

(async function init() {
  try { authMode = (await (await fetch('/auth/config')).json()).mode; } catch { /* default dev */ }
  if (authMode === 'cognito') {
    $('#signin').hidden = true; $('#account').hidden = false;
    if (tokens?.id_token) await enterApp(); else showLogin();
  } else { applyIdentity(); resetUi(); }
})();
