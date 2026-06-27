// static/js/atelier.js
// Atelier panel: manage character "bibles" (structured appearance records) and
// compile image prompts from them. Talks to /api/atelier/* (see
// routes/atelier_routes.py). Self-contained — owns the #atelier-modal DOM.
// Image serving (ComfyUI/SDXL) is a later slice; "Compile" returns a prompt only.

let _open = false;
let _list = [];            // [{id, name, race, char_class, ...}]
let _selectedId = null;    // currently-edited character id, or null for a new draft
let _escHandler = null;

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"]/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]
  ));
}

// The six conventional descriptor keys the model documents; the form exposes
// exactly these (extra keys set via the API are preserved server-side).
const DESC_KEYS = ['face', 'hair', 'build', 'palette', 'gear', 'marks'];

async function api(path, opts = {}) {
  const res = await fetch('/api/atelier' + path, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (!res.ok) throw new Error((data && data.detail) || ('HTTP ' + res.status));
  return data;
}

// --- list -----------------------------------------------------------------

async function loadList() {
  const listEl = $('at-list');
  if (listEl) listEl.innerHTML = '<div class="at-hint">Loading…</div>';
  try {
    const data = await api('/characters');
    _list = (data && data.characters) || [];
    renderList();
  } catch (e) {
    if (listEl) listEl.innerHTML = '<div class="at-err">' + esc(e.message) + '</div>';
  }
}

function renderList() {
  const listEl = $('at-list');
  if (!listEl) return;
  if (!_list.length) {
    listEl.innerHTML = '<div class="at-hint">No characters yet. Create one to start a bible.</div>';
    return;
  }
  listEl.innerHTML = _list.map((c) => {
    const sub = [c.race, c.char_class].filter(Boolean).join(' ');
    const active = c.id === _selectedId ? ' active' : '';
    return '<button class="at-card' + active + '" data-id="' + esc(c.id) + '">'
      + '<span class="at-card-name">' + esc(c.name) + '</span>'
      + (sub ? '<span class="at-card-sub">' + esc(sub) + '</span>' : '')
      + '</button>';
  }).join('');
  listEl.querySelectorAll('.at-card').forEach((btn) => {
    btn.addEventListener('click', () => select(btn.getAttribute('data-id')));
  });
}

// --- editor ---------------------------------------------------------------

function newCharacter() {
  _selectedId = null;
  fillForm(null);
  renderList();
  $('at-empty')?.classList.add('hidden');
  $('at-editor')?.classList.remove('hidden');
  $('at-delete')?.classList.add('hidden');
  $('at-editor-title') && ($('at-editor-title').textContent = 'New character');
  setCompileOut(null);
  setImageOut(null);
  setTimeout(() => $('at-name')?.focus(), 30);
}

async function select(id) {
  try {
    const char = await api('/characters/' + id);
    _selectedId = char.id;
    fillForm(char);
    renderList();
    $('at-empty')?.classList.add('hidden');
    $('at-editor')?.classList.remove('hidden');
    $('at-delete')?.classList.remove('hidden');
    $('at-editor-title') && ($('at-editor-title').textContent = char.name);
    setCompileOut(null);
  setImageOut(null);
  } catch (e) {
    setStatus(e.message, true);
  }
}

function fillForm(char) {
  const c = char || {};
  $('at-name').value = c.name || '';
  $('at-race').value = c.race || '';
  $('at-class').value = c.char_class || '';
  const desc = c.descriptors || {};
  for (const k of DESC_KEYS) {
    const inp = $('at-desc-' + k);
    if (inp) inp.value = desc[k] || '';
  }
  $('at-personality').value = (c.personality || []).join(', ');
  $('at-negative').value = c.negative_prompt || '';
  renderEvolution(c.evolution_log || []);
  $('at-evo-note').value = '';
  $('at-evo-date').value = '';
  setStatus('');
}

function readForm() {
  const descriptors = {};
  for (const k of DESC_KEYS) {
    const v = ($('at-desc-' + k)?.value || '').trim();
    if (v) descriptors[k] = v;
  }
  return {
    name: ($('at-name')?.value || '').trim(),
    race: ($('at-race')?.value || '').trim(),
    char_class: ($('at-class')?.value || '').trim(),
    descriptors,
    personality: ($('at-personality')?.value || '').split(',').map((s) => s.trim()).filter(Boolean),
    negative_prompt: ($('at-negative')?.value || '').trim(),
  };
}

async function save() {
  const body = readForm();
  if (!body.name) { setStatus('Name is required.', true); $('at-name')?.focus(); return; }
  const btn = $('at-save');
  if (btn) btn.disabled = true;
  setStatus('Saving…');
  try {
    let char;
    if (_selectedId) {
      char = await api('/characters/' + _selectedId, { method: 'PATCH', body: JSON.stringify(body) });
    } else {
      char = await api('/characters', { method: 'POST', body: JSON.stringify(body) });
      _selectedId = char.id;
      $('at-delete')?.classList.remove('hidden');
    }
    $('at-editor-title') && ($('at-editor-title').textContent = char.name);
    setStatus('Saved ✓');
    await loadList();
  } catch (e) {
    setStatus(e.message, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function remove() {
  if (!_selectedId) return;
  const name = $('at-name')?.value || 'this character';
  if (!window.confirm('Delete ' + name + '? This cannot be undone.')) return;
  try {
    await api('/characters/' + _selectedId, { method: 'DELETE' });
    _selectedId = null;
    $('at-editor')?.classList.add('hidden');
    $('at-empty')?.classList.remove('hidden');
    await loadList();
  } catch (e) {
    setStatus(e.message, true);
  }
}

// --- evolution log --------------------------------------------------------

function renderEvolution(log) {
  const box = $('at-evo-list');
  if (!box) return;
  if (!log.length) { box.innerHTML = '<div class="at-hint">No recorded changes yet.</div>'; return; }
  box.innerHTML = log.map((e) => (
    '<div class="at-evo-item">'
    + (e.date ? '<span class="at-evo-date">' + esc(e.date) + '</span>' : '')
    + '<span class="at-evo-note">' + esc(e.note) + '</span></div>'
  )).join('');
}

async function addEvolution() {
  if (!_selectedId) { setStatus('Save the character before logging changes.', true); return; }
  const note = ($('at-evo-note')?.value || '').trim();
  const date = ($('at-evo-date')?.value || '').trim();
  if (!note) { $('at-evo-note')?.focus(); return; }
  try {
    const char = await api('/characters/' + _selectedId + '/evolution', {
      method: 'POST', body: JSON.stringify({ note, date }),
    });
    renderEvolution(char.evolution_log || []);
    $('at-evo-note').value = '';
    $('at-evo-date').value = '';
  } catch (e) {
    setStatus(e.message, true);
  }
}

// --- compiler -------------------------------------------------------------

async function compile() {
  if (!_selectedId) { setStatus('Save the character before compiling a prompt.', true); return; }
  const scene = ($('at-scene')?.value || '').trim();
  const extra = ($('at-extra-neg')?.value || '').trim();
  const btn = $('at-compile');
  if (btn) btn.disabled = true;
  setCompileOut({ loading: true });
  try {
    const out = await api('/compile', {
      method: 'POST',
      body: JSON.stringify({ character_id: _selectedId, scene, extra_negative: extra }),
    });
    setCompileOut(out);
  } catch (e) {
    setCompileOut({ error: e.message });
  } finally {
    if (btn) btn.disabled = false;
  }
}

function _copyField(text, label) {
  navigator.clipboard?.writeText(text).then(() => {
    if (label) { const t = label.textContent; label.textContent = 'Copied ✓'; setTimeout(() => (label.textContent = t), 1200); }
  }).catch(() => {});
}

function setCompileOut(out) {
  const box = $('at-compile-out');
  if (!box) return;
  if (!out) { box.classList.add('hidden'); box.innerHTML = ''; return; }
  box.classList.remove('hidden');
  if (out.loading) { box.innerHTML = '<div class="at-hint">Compiling…</div>'; return; }
  if (out.error) { box.innerHTML = '<div class="at-err">✖ ' + esc(out.error) + '</div>'; return; }
  box.innerHTML =
    '<div class="at-prompt-block"><div class="at-prompt-head"><span>Prompt</span>'
    + '<button class="at-copy" data-target="prompt">Copy</button></div>'
    + '<div class="at-prompt-text" id="at-out-prompt">' + esc(out.prompt) + '</div></div>'
    + '<div class="at-prompt-block"><div class="at-prompt-head"><span>Negative prompt</span>'
    + '<button class="at-copy" data-target="negative">Copy</button></div>'
    + '<div class="at-prompt-text neg" id="at-out-negative">' + esc(out.negative_prompt) + '</div></div>';
  box.querySelector('[data-target="prompt"]')?.addEventListener('click', (ev) => _copyField(out.prompt, ev.target));
  box.querySelector('[data-target="negative"]')?.addEventListener('click', (ev) => _copyField(out.negative_prompt, ev.target));
}

async function generate() {
  if (!_selectedId) { setStatus('Save the character before generating.', true); return; }
  const scene = ($('at-scene')?.value || '').trim();
  const extra = ($('at-extra-neg')?.value || '').trim();
  const btn = $('at-generate');
  if (btn) btn.disabled = true;
  setImageOut({ loading: true });
  try {
    const out = await api('/characters/' + _selectedId + '/generate', {
      method: 'POST', body: JSON.stringify({ scene, extra_negative: extra }),
    });
    setImageOut(out);
  } catch (e) {
    setImageOut({ error: e.message });
  } finally {
    if (btn) btn.disabled = false;
  }
}

function setImageOut(out) {
  const box = $('at-image-out');
  if (!box) return;
  if (!out) { box.classList.add('hidden'); box.innerHTML = ''; return; }
  box.classList.remove('hidden');
  if (out.loading) { box.innerHTML = '<div class="at-gen-wait"><span class="lk-spinner"></span> Rendering… this can take a minute on local hardware.</div>'; return; }
  if (out.error) { box.innerHTML = '<div class="at-err">✖ ' + esc(out.error) + '</div>'; return; }
  const imgs = (out && out.images) || [];
  if (!imgs.length) { box.innerHTML = '<div class="at-hint">No image returned.</div>'; return; }
  box.innerHTML = imgs.map((im) => (
    '<figure class="at-shot"><a href="' + esc(im.url) + '" target="_blank" rel="noopener">'
    + '<img src="' + esc(im.url) + '" alt="Generated portrait" loading="lazy" /></a>'
    + '<figcaption>seed ' + esc(im.seed) + ' · ' + esc(im.size || '') + (im.model ? ' · ' + esc(im.model) : '') + '</figcaption></figure>'
  )).join('');
}

function setStatus(text, isErr) {
  const el = $('at-status');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'at-status' + (isErr ? ' err' : '');
}

// --- wiring / lifecycle ---------------------------------------------------

function _wireOnce() {
  const modal = $('atelier-modal');
  if (!modal || modal._atWired) return;
  modal._atWired = true;
  $('at-new')?.addEventListener('click', newCharacter);
  $('at-save')?.addEventListener('click', save);
  $('at-delete')?.addEventListener('click', remove);
  $('at-evo-add')?.addEventListener('click', addEvolution);
  $('at-compile')?.addEventListener('click', compile);
  $('at-generate')?.addEventListener('click', generate);
  $('close-atelier-modal')?.addEventListener('click', () => closePanel());
  modal.addEventListener('mousedown', (e) => { if (e.target === modal) closePanel(); });
}

export function openPanel() {
  const modal = $('atelier-modal');
  if (!modal) return;
  _wireOnce();
  try { window._collapseSidebarToRail && window._collapseSidebarToRail(); } catch (_) {}
  modal.classList.remove('hidden');
  _open = true;
  _escHandler = (e) => { if (e.key === 'Escape') closePanel(); };
  document.addEventListener('keydown', _escHandler);
  loadList();
}

export function closePanel() {
  const modal = $('atelier-modal');
  if (modal) modal.classList.add('hidden');
  _open = false;
  try { window._restoreSidebarIfRouteCollapsed && window._restoreSidebarIfRouteCollapsed(); } catch (_) {}
  if (_escHandler) { document.removeEventListener('keydown', _escHandler); _escHandler = null; }
}

export function togglePanel() { _open ? closePanel() : openPanel(); }
export function isPanelOpen() { return _open; }

const atelierModule = { openPanel, closePanel, togglePanel, isPanelOpen };
export default atelierModule;
