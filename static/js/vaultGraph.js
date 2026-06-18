// vaultGraph.js — the Library's "Vault" view: an Obsidian-style force-directed
// graph of the Obsidian campaign-wiki vault (nodes = notes, edges = [[wikilinks]]),
// served by /api/obsidian/graph and laid out with the vendored d3 (lib/d3.v7.min.js).
//
// A dedicated, full-height docked panel (not a tab inside the doclib card grid):
// a small searchable note list on the left, the full-bleed graph on the right.
// Lazy-loads d3 only when first opened so it never weighs on initial page load.

let _open = false;
let _escHandler = null;
let _sim = null;            // active d3 force simulation (stopped on close)
let _data = null;          // last fetched {nodes, edges, stats}
let _includeDm = false;

/** Lazy-load the vendored d3 UMD bundle (exposes global `d3`). */
let _d3Ready = null;
function ensureD3() {
  if (_d3Ready) return _d3Ready;
  if (window.d3 && window.d3.forceSimulation) return (_d3Ready = Promise.resolve());
  _d3Ready = new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = '/static/lib/d3.v7.min.js';
    s.onload = resolve;
    s.onerror = () => reject(new Error('Failed to load graph library (d3)'));
    document.head.appendChild(s);
  });
  return _d3Ready;
}

// Stable-ish color per top-level area / folder, so clusters read at a glance.
const _AREA_COLORS = [
  '#7aa2f7', '#bb9af7', '#7dcfff', '#9ece6a', '#e0af68',
  '#f7768e', '#2ac3de', '#ff9e64', '#c0caf5', '#73daca',
];
const _areaColorCache = new Map();
function areaColor(area) {
  const key = area || '(root)';
  if (_areaColorCache.has(key)) return _areaColorCache.get(key);
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  const c = _AREA_COLORS[h % _AREA_COLORS.length];
  _areaColorCache.set(key, c);
  return c;
}

function $(id) { return document.getElementById(id); }
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function _buildModal() {
  if ($('vault-graph-modal')) return $('vault-graph-modal');
  const modal = document.createElement('div');
  modal.className = 'modal hidden';
  modal.id = 'vault-graph-modal';
  modal.innerHTML = `
    <div class="modal-content vgraph-modal-content" style="background:var(--bg);">
      <div class="modal-header">
        <h4 style="margin:0;margin-right:auto;display:flex;align-items:center;gap:6px;">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="5" cy="6" r="2.5"/><circle cx="19" cy="8" r="2.5"/><circle cx="12" cy="18" r="2.5"/><path d="M7 7l4 9M17 9.5l-4 6.5"/></svg>
          Vault Graph <span id="vgraph-stats" class="lk-ver" style="opacity:0.6;"></span>
        </h4>
        <label id="vgraph-dm-wrap" class="admin-switch" title="Include DM-only notes (admin)" style="margin-right:10px;display:none;align-items:center;gap:6px;font-size:12px;">
          <input type="checkbox" id="vgraph-dm-toggle" /><span class="admin-slider"></span><span style="opacity:0.7;">DM notes</span>
        </label>
        <button class="close-btn" id="vgraph-close" aria-label="Close vault graph">✖</button>
      </div>
      <div class="vgraph-body">
        <aside class="vgraph-sidebar">
          <input type="text" id="vgraph-search" class="memory-search-input" placeholder="Search notes…" aria-label="Search vault notes" />
          <div id="vgraph-list" class="vgraph-list"></div>
        </aside>
        <div class="vgraph-canvas-wrap">
          <div id="vgraph-status" class="vgraph-status"></div>
          <svg id="vgraph-svg" class="vgraph-svg"></svg>
        </div>
      </div>
    </div>`;
  document.body.appendChild(modal);

  $('vgraph-close').addEventListener('click', closeVaultGraph);
  $('vgraph-search').addEventListener('input', _renderList);
  $('vgraph-dm-toggle').addEventListener('change', (e) => {
    _includeDm = !!e.target.checked;
    _load();
  });
  return modal;
}

function _setStatus(msg) {
  const el = $('vgraph-status');
  if (el) { el.innerHTML = msg ? `<span>${esc(msg)}</span>` : ''; el.style.display = msg ? 'flex' : 'none'; }
}

export async function openVaultGraph() {
  if (_open) return;
  _open = true;
  _buildModal();
  // Dock as a full-height workspace beside the icon rail (like the Library).
  try { window._collapseSidebarToRail && window._collapseSidebarToRail(); } catch (_) {}
  $('vault-graph-modal').classList.remove('hidden');
  _escHandler = (e) => { if (e.key === 'Escape') closeVaultGraph(); };
  document.addEventListener('keydown', _escHandler);
  await _load();
}

export function closeVaultGraph() {
  if (!_open) return;
  _open = false;
  if (_sim) { try { _sim.stop(); } catch (_) {} _sim = null; }
  const modal = $('vault-graph-modal');
  if (modal) modal.classList.add('hidden');
  if (_escHandler) { document.removeEventListener('keydown', _escHandler); _escHandler = null; }
  // Only re-expand the sidebar if nothing else still wants it collapsed — e.g.
  // the Library may still be open underneath (we opened as an overlay from it).
  const libOpen = !!(window.documentModule && window.documentModule.isLibraryOpen && window.documentModule.isLibraryOpen());
  if (!libOpen) {
    try { window._restoreSidebarIfRouteCollapsed && window._restoreSidebarIfRouteCollapsed(); } catch (_) {}
  }
}

export function isVaultGraphOpen() { return _open; }

async function _load() {
  _setStatus('Loading vault…');
  try {
    await ensureD3();
  } catch (e) {
    _setStatus('Could not load the graph library.');
    return;
  }
  let res;
  try {
    res = await fetch(`/api/obsidian/graph?include_dm=${_includeDm ? 'true' : 'false'}`, { credentials: 'same-origin' });
  } catch (e) {
    _setStatus('Network error loading the vault graph.');
    return;
  }
  if (res.status === 403) {
    // DM scope is admin-only; revert the toggle and reload player-facing.
    _includeDm = false;
    const t = $('vgraph-dm-toggle'); if (t) t.checked = false;
    _setStatus('DM-only notes are admin-only.');
    return;
  }
  if (!res.ok) {
    let reason = `Vault graph unavailable (${res.status}).`;
    try { const j = await res.json(); if (j && j.detail) reason = j.detail; } catch (_) {}
    _setStatus(reason + ' Set the vault path in Settings.');
    return;
  }
  _data = await res.json();
  // Show the DM toggle only if the server lets us (admin) — probe by trying once.
  _maybeRevealDmToggle();
  if (!_data.nodes || !_data.nodes.length) {
    _setStatus('No notes found in the vault yet.');
    if ($('vgraph-list')) $('vgraph-list').innerHTML = '';
    return;
  }
  _setStatus('');
  const s = _data.stats || {};
  if ($('vgraph-stats')) $('vgraph-stats').textContent = `${s.notes || 0} notes · ${s.links || 0} links`;
  _renderList();
  _renderGraph();
}

async function _maybeRevealDmToggle() {
  // Reveal the DM toggle for admins. Cheap heuristic: ask the admin probe used
  // elsewhere; fall back to leaving it hidden for non-admins.
  try {
    const r = await fetch('/api/obsidian/graph?include_dm=true', { method: 'HEAD', credentials: 'same-origin' });
    if (r.status !== 403 && r.status !== 405) $('vgraph-dm-wrap').style.display = 'flex';
    else if (r.status === 405) {
      // HEAD not allowed; assume the GET gate is authoritative and show it —
      // a non-admin toggling it just gets the 403 path above.
      $('vgraph-dm-wrap').style.display = 'flex';
    }
  } catch (_) { /* leave hidden */ }
}

function _renderList() {
  const listEl = $('vgraph-list');
  if (!listEl || !_data) return;
  const q = ($('vgraph-search') && $('vgraph-search').value || '').trim().toLowerCase();
  const nodes = _data.nodes
    .filter((n) => !q || (n.title || '').toLowerCase().includes(q) || (n.type || '').toLowerCase().includes(q))
    .sort((a, b) => (b.degree - a.degree) || a.title.localeCompare(b.title));
  listEl.innerHTML = nodes.map((n) =>
    `<button class="vgraph-list-item" data-id="${esc(n.id)}" title="${esc(n.id)}">
       <span class="vgraph-dot" style="background:${areaColor(n.area)}"></span>
       <span class="vgraph-list-title">${esc(n.title)}</span>
       <span class="vgraph-list-deg">${n.degree}</span>
     </button>`).join('') || '<p class="vgraph-empty">No matches.</p>';
  listEl.querySelectorAll('.vgraph-list-item').forEach((btn) => {
    btn.addEventListener('click', () => _focusNode(btn.getAttribute('data-id')));
  });
}

let _focusNodeFn = null;
function _focusNode(id) { if (_focusNodeFn) _focusNodeFn(id); }

function _renderGraph() {
  const d3 = window.d3;
  const svgEl = $('vgraph-svg');
  if (!d3 || !svgEl || !_data) return;
  const wrap = svgEl.parentElement;
  const width = wrap.clientWidth || 800;
  const height = wrap.clientHeight || 600;

  // Fresh copies so d3 can mutate x/y without corrupting _data.
  const nodes = _data.nodes.map((n) => Object.assign({}, n));
  const links = _data.edges.map((e) => Object.assign({}, e));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  // Adjacency for hover-highlight of immediate neighbors.
  const adj = new Map(nodes.map((n) => [n.id, new Set()]));
  links.forEach((l) => {
    const a = typeof l.source === 'object' ? l.source.id : l.source;
    const b = typeof l.target === 'object' ? l.target.id : l.target;
    if (adj.has(a)) adj.get(a).add(b);
    if (adj.has(b)) adj.get(b).add(a);
  });

  const svg = d3.select(svgEl);
  svg.selectAll('*').remove();
  svg.attr('viewBox', [0, 0, width, height]).attr('width', width).attr('height', height);
  const root = svg.append('g');

  const linkSel = root.append('g').attr('stroke', 'var(--border)').attr('stroke-opacity', 0.5)
    .selectAll('line').data(links).join('line').attr('stroke-width', 1);

  const nodeSel = root.append('g').selectAll('g').data(nodes).join('g').style('cursor', 'pointer');
  const radius = (n) => 4 + Math.min(14, Math.sqrt(n.degree || 0) * 2.2);
  nodeSel.append('circle')
    .attr('r', radius)
    .attr('fill', (n) => areaColor(n.area))
    .attr('stroke', 'var(--bg)').attr('stroke-width', 1.5);
  nodeSel.append('text')
    .text((n) => n.title)
    .attr('x', (n) => radius(n) + 3).attr('y', 4)
    .attr('font-size', 10).attr('fill', 'var(--fg)')
    .attr('opacity', (n) => (n.degree >= 2 ? 0.85 : 0))  // label hubs by default
    .attr('pointer-events', 'none').style('paint-order', 'stroke')
    .attr('stroke', 'var(--bg)').attr('stroke-width', 3).attr('stroke-linejoin', 'round');

  nodeSel.append('title').text((n) => `${n.title}\n${n.id}`);

  function highlight(centerId) {
    const keep = centerId ? adj.get(centerId) : null;
    nodeSel.attr('opacity', (n) => !centerId || n.id === centerId || (keep && keep.has(n.id)) ? 1 : 0.15);
    nodeSel.selectAll('text').attr('opacity', (n) =>
      centerId ? (n.id === centerId || (keep && keep.has(n.id)) ? 1 : 0) : (n.degree >= 2 ? 0.85 : 0));
    linkSel.attr('stroke-opacity', (l) => {
      if (!centerId) return 0.5;
      const a = l.source.id || l.source, b = l.target.id || l.target;
      return (a === centerId || b === centerId) ? 0.9 : 0.05;
    });
  }
  nodeSel.on('mouseenter', (_e, n) => highlight(n.id)).on('mouseleave', () => highlight(null));

  _sim = d3.forceSimulation(nodes)
    .force('link', d3.forceLink(links).id((d) => d.id).distance(60).strength(0.6))
    .force('charge', d3.forceManyBody().strength(-180))
    .force('center', d3.forceCenter(width / 2, height / 2))
    .force('collide', d3.forceCollide().radius((n) => radius(n) + 4))
    .on('tick', () => {
      linkSel.attr('x1', (l) => l.source.x).attr('y1', (l) => l.source.y)
        .attr('x2', (l) => l.target.x).attr('y2', (l) => l.target.y);
      nodeSel.attr('transform', (n) => `translate(${n.x},${n.y})`);
    });

  // Zoom + pan.
  const zoom = d3.zoom().scaleExtent([0.15, 5]).on('zoom', (ev) => root.attr('transform', ev.transform));
  svg.call(zoom);

  // Drag nodes.
  nodeSel.call(d3.drag()
    .on('start', (ev, n) => { if (!ev.active) _sim.alphaTarget(0.3).restart(); n.fx = n.x; n.fy = n.y; })
    .on('drag', (ev, n) => { n.fx = ev.x; n.fy = ev.y; })
    .on('end', (ev, n) => { if (!ev.active) _sim.alphaTarget(0); n.fx = null; n.fy = null; }));

  // Click a node → pulse + scroll its list row into view.
  nodeSel.on('click', (_e, n) => _selectInList(n.id));

  // Focus from the sidebar: center the view on a node and flash it.
  _focusNodeFn = (id) => {
    const n = byId.get(id);
    if (!n) return;
    highlight(id);
    const t = d3.zoomIdentity.translate(width / 2 - n.x * 1.4, height / 2 - n.y * 1.4).scale(1.4);
    svg.transition().duration(450).call(zoom.transform, t);
    setTimeout(() => highlight(null), 1600);
  };
}

function _selectInList(id) {
  const listEl = $('vgraph-list');
  if (!listEl) return;
  const row = listEl.querySelector(`.vgraph-list-item[data-id="${CSS.escape(id)}"]`);
  if (row) {
    listEl.querySelectorAll('.vgraph-list-item.active').forEach((r) => r.classList.remove('active'));
    row.classList.add('active');
    row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}

if (typeof window !== 'undefined') {
  window.openVaultGraph = openVaultGraph;
  window.closeVaultGraph = closeVaultGraph;
}
