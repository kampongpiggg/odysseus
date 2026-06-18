// static/js/lorekeeper.js
// Lorekeeper panel: paste a session recap, run the recap→draft pipeline, and
// show the drafts written into the vault's _inbox/. Talks to /api/lorekeeper/*
// (see routes/lorekeeper_routes.py). Kept self-contained — it owns the
// #lorekeeper-modal DOM and nothing else.

let _open = false;
let _running = false;
let _ready = false;
let _es = null;            // active EventSource for progress streaming
let _escHandler = null;
let _jobId = null;         // id of the in-flight run, for cancellation

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]
  ));
}
const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

async function loadConfig() {
  const banner = $('lk-banner');
  if (!banner) return;
  banner.className = 'lk-banner bad';
  banner.textContent = 'Checking configuration…';
  try {
    const res = await fetch('/api/lorekeeper/config', { credentials: 'same-origin' });
    if (res.status === 401) {
      banner.innerHTML = 'You are not logged in. <a href="/login">Log in</a> first.';
      return;
    }
    const c = await res.json();
    const problems = [];
    if (!c.vault_configured) problems.push('Vault: ' + (c.vault_reason || 'not configured'));
    if (!c.llm_configured) problems.push('LLM: ' + (c.llm_reason || 'not configured'));
    if (problems.length) {
      _ready = false;
      banner.className = 'lk-banner bad';
      banner.innerHTML = '⚠️ Not ready — ' + problems.map((p) => '<code>' + esc(p) + '</code>').join(' &nbsp; ');
    } else {
      _ready = true;
      banner.className = 'lk-banner ok';
      banner.innerHTML = '✓ Ready — vault: <code>' + esc(c.vault_path || '') + '</code>';
    }
  } catch (e) {
    _ready = false;
    banner.className = 'lk-banner bad';
    banner.textContent = 'Could not reach the server: ' + e;
  }
}

function setProgress(ev) {
  const phase = $('lk-phase'), msg = $('lk-msg'), bar = $('lk-bar');
  if (phase) phase.textContent = ev.phase ? cap(ev.phase) : (ev.status || 'Working');
  if (msg) msg.textContent = ev.message || '';
  if (bar) {
    const total = ev.total || 0, cur = ev.current || 0;
    bar.style.width = total > 0 ? Math.round((cur / total) * 100) + '%'
      : (ev.status === 'running' ? '15%' : '100%');
  }
}

function showResult(result) {
  const spin = $('lk-spin'), bar = $('lk-bar'), results = $('lk-results');
  if (spin) spin.classList.add('hidden');
  if (bar) bar.style.width = '100%';
  const drafts = (result && result.drafts) || [];
  let html = '<strong>' + esc((result && result.message) || 'Done') + '</strong>';
  if (result && result.note_count != null) {
    html += '<div class="lk-hint">' + result.entity_count + ' entities · ' + result.note_count + ' notes studied</div>';
  }
  for (const d of drafts) {
    const cls = d.mode === 'append' ? 'append' : 'new';
    html += '<div class="lk-draft"><div class="lk-title"><span class="lk-badge ' + cls + '">' + cls + '</span>'
      + esc(d.title) + '</div><div class="lk-path">' + esc(d.vault_path)
      + (d.appends_to ? ' → ' + esc(d.appends_to) : '') + '</div></div>';
  }
  if (!drafts.length) html += '<div class="lk-hint">No drafts written.</div>';
  if (results) { results.innerHTML = html; results.classList.remove('hidden'); }
}

function showError(text) {
  const spin = $('lk-spin'), results = $('lk-results');
  if (spin) spin.classList.add('hidden');
  _setCancelVisible(false);
  if (results) { results.innerHTML = '<div class="lk-err">✖ ' + esc(text) + '</div>'; results.classList.remove('hidden'); }
}

function _setCancelVisible(show) {
  const btn = $('lk-cancel');
  if (!btn) return;
  btn.classList.toggle('hidden', !show);
  if (show) btn.disabled = false;
}

async function cancel() {
  if (!_jobId) return;
  const btn = $('lk-cancel');
  if (btn) btn.disabled = true;
  setProgress({ status: 'running', phase: 'cancelling', message: 'Stopping…' });
  try {
    await fetch('/api/lorekeeper/cancel/' + _jobId, { method: 'POST', credentials: 'same-origin' });
    // The SSE stream will report the cancelled status and finalize the UI.
  } catch (e) {
    showError('Cancel failed: ' + e.message);
  }
}

async function fetchResult(jobId) {
  try {
    const res = await fetch('/api/lorekeeper/result/' + jobId, { method: 'POST', credentials: 'same-origin' });
    const data = await res.json();
    if (data.status === 'error') showError(data.error || 'Run failed');
    else if (data.result) showResult(data.result);
    else showError('No result available');
  } catch (e) {
    showError('Could not fetch result: ' + e.message);
  }
}

async function run() {
  if (_running) return;
  const recap = $('lk-recap'), session = $('lk-session'), runBtn = $('lk-run');
  const progress = $('lk-progress'), spin = $('lk-spin'), results = $('lk-results');
  if (!_ready) { loadConfig(); return; }
  const body = (recap?.value || '').trim();
  if (!body) { recap?.focus(); return; }

  _running = true;
  if (runBtn) runBtn.disabled = true;
  results?.classList.add('hidden');
  if (results) results.innerHTML = '';
  progress?.classList.remove('hidden');
  spin?.classList.remove('hidden');
  _setCancelVisible(true);
  setProgress({ status: 'running', phase: 'starting', message: 'Submitting recap…' });

  let jobId;
  try {
    const res = await fetch('/api/lorekeeper/run', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ recap: body, session_label: (session?.value || '').trim() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ('HTTP ' + res.status));
    jobId = data.job_id;
    _jobId = jobId;
  } catch (e) {
    showError('Failed to start: ' + e.message);
    _running = false;
    if (runBtn) runBtn.disabled = false;
    _setCancelVisible(false);
    return;
  }

  _es = new EventSource('/api/lorekeeper/stream/' + jobId);
  const done = () => {
    _running = false; _jobId = null;
    if (runBtn) runBtn.disabled = false;
    _setCancelVisible(false);
    if (_es) { _es.close(); _es = null; }
  };
  _es.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch (_) { return; }
    setProgress(ev);
    if (ev.final || ev.status === 'not_found') {
      done();
      if (ev.status === 'done') { ev.result ? showResult(ev.result) : fetchResult(jobId); }
      else if (ev.status === 'error') showError(ev.error || 'Run failed');
      else if (ev.status === 'cancelled') showError('Run cancelled');
      else if (ev.status === 'not_found') showError('Job not found');
    }
  };
  _es.onerror = () => { done(); fetchResult(jobId); };
}

function _wireOnce() {
  const modal = $('lorekeeper-modal');
  if (!modal || modal._lkWired) return;
  modal._lkWired = true;
  $('lk-run')?.addEventListener('click', run);
  $('lk-cancel')?.addEventListener('click', cancel);
  $('close-lorekeeper-modal')?.addEventListener('click', () => closePanel());
  // Click on the backdrop (the modal element itself, not its content) closes.
  modal.addEventListener('mousedown', (e) => { if (e.target === modal) closePanel(); });
}

export function openPanel() {
  const modal = $('lorekeeper-modal');
  if (!modal) return;
  _wireOnce();
  // Dock as a full-height workspace with the icon rail as nav (like Notes),
  // rather than floating a centered popup over the chat.
  try { window._collapseSidebarToRail && window._collapseSidebarToRail(); } catch (_) {}
  modal.classList.remove('hidden');
  _open = true;
  _escHandler = (e) => { if (e.key === 'Escape') closePanel(); };
  document.addEventListener('keydown', _escHandler);
  loadConfig();
  setTimeout(() => $('lk-recap')?.focus(), 50);
}

export function closePanel() {
  const modal = $('lorekeeper-modal');
  if (modal) modal.classList.add('hidden');
  _open = false;
  // Re-expand the sidebar if we were the one who collapsed it on open.
  try { window._restoreSidebarIfRouteCollapsed && window._restoreSidebarIfRouteCollapsed(); } catch (_) {}
  if (_escHandler) { document.removeEventListener('keydown', _escHandler); _escHandler = null; }
  if (_es) { _es.close(); _es = null; }
}

export function togglePanel() { _open ? closePanel() : openPanel(); }
export function isPanelOpen() { return _open; }

const lorekeeperModule = { openPanel, closePanel, togglePanel, isPanelOpen };
export default lorekeeperModule;
