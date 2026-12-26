import { api, confirmDialog, esc, fmtBytes, fmtTime, toast } from '../utils.js';
import { icon } from '../icons.js';

let activeDevice = '';
let activeTab = 'treemap'; // treemap | large | duplicates | recommend
let drillPath = []; // array of child indices from root tree
let selectedRecs = new Set();

const EXT_COLORS = {
  xex: '#7C4DFF',
  bin: '#2563EB',
  asset: '#0D9488',
  png: '#059669',
  jpg: '#10B981',
  zip: '#D97706',
  ini: '#EA580C',
  txt: '#64748B',
  dir: '#4F46E5',
};
const PALETTE_DIRS = ['#5B46A8', '#0F766E', '#1D4ED8', '#B45309', '#9D174D', '#4338CA', '#047857', '#6D28D9'];

function layoutTreemap(items, x, y, w, h) {
  const total = items.reduce((s, it) => s + Math.max(0, it.size || 0), 0);
  if (!total || !items.length || w <= 2 || h <= 2) return [];
  const sorted = [...items].filter((i) => (i.size || 0) > 0).sort((a, b) => b.size - a.size);
  const rects = [];

  function slice(arr, rx, ry, rw, rh) {
    if (!arr.length || rw < 2 || rh < 2) return;
    if (arr.length === 1) {
      rects.push({ node: arr[0], x: rx, y: ry, w: rw, h: rh });
      return;
    }
    const sum = arr.reduce((a, b) => a + b.size, 0);
    let half = 0, split = 1;
    for (let i = 0; i < arr.length - 1; i++) {
      half += arr[i].size;
      if (half >= sum * 0.5) { split = i + 1; break; }
      split = i + 1;
    }
    const a = arr.slice(0, split);
    const b = arr.slice(split);
    const ratio = a.reduce((s, n) => s + n.size, 0) / sum;
    if (rw >= rh) {
      const aw = rw * ratio;
      slice(a, rx, ry, aw, rh);
      slice(b, rx + aw, ry, rw - aw, rh);
    } else {
      const ah = rh * ratio;
      slice(a, rx, ry, rw, ah);
      slice(b, rx, ry + ah, rw, rh - ah);
    }
  }
  slice(sorted, x, y, w, h);
  return rects;
}

export async function renderStorage(root, ctx) {
  const summary = await api('/api/storage/summary');
  const devs = summary.devices || [];
  if (!activeDevice && devs.length) activeDevice = devs[0].device_name;
  const treeRes = activeDevice ? await api(`/api/storage/tree/${encodeURIComponent(activeDevice)}`) : null;
  const recs = summary.recommendations || [];

  // Resolve current treemap node from drillPath
  let rootNode = treeRes?.tree?.children ? treeRes.tree : null;
  let currentNode = rootNode;
  const crumbs = [];
  if (currentNode) {
    crumbs.push({ name: currentNode.name || activeDevice, depth: 0 });
    for (let i = 0; i < drillPath.length; i++) {
      const idx = drillPath[i];
      const next = currentNode.children?.[idx];
      if (next && next.is_dir) {
        currentNode = next;
        crumbs.push({ name: next.name, depth: i + 1 });
      } else break;
    }
  }

  root.innerHTML = `
    <div class="row" style="margin-bottom:12px">
      <div class="small muted">Storage analysis · No formatting or health-check operations by design.</div>
      <span class="spacer"></span>
      <button class="btn primary sm" id="st-analyze">${icon('refresh')} Analyze Console Storage</button>
    </div>

    <div class="grid-3" style="margin-bottom:16px">
      ${devs.map((d) => `
        <section class="card" style="cursor:pointer;border-color:${d.device_name === activeDevice ? 'var(--md-primary)' : 'transparent'}" data-dev="${esc(d.device_name)}">
          <div class="row">
            <strong>${esc(d.device_name)}</strong>
            ${d.is_low ? '<span class="pill warn">Low Space</span>' : ''}
            <span class="spacer"></span>
            <span class="pill">${esc(d.size_source)}</span>
          </div>
          <div class="progress ${d.is_low ? 'warn' : ''}" style="margin:10px 0 6px"><div style="width:${d.pct_used ?? 0}%"></div></div>
          <div class="xs muted">
            ${d.total_bytes ? `${fmtBytes(d.used_bytes)} used · ${fmtBytes(d.free_bytes)} free of ${fmtBytes(d.total_bytes)}` : `${fmtBytes(d.used_bytes)} scanned (partition total unavailable via FTP)`}
          </div>
        </section>`).join('') || '<div class="card empty-state small">No storage devices analyzed yet. Click "Analyze Console Storage" above.</div>'}
    </div>

    <div class="tabs">
      <button class="tab ${activeTab === 'treemap' ? 'active' : ''}" data-st-tab="treemap">Interactive Treemap</button>
      <button class="tab ${activeTab === 'large' ? 'active' : ''}" data-st-tab="large">Large Files</button>
      <button class="tab ${activeTab === 'duplicates' ? 'active' : ''}" data-st-tab="duplicates">Duplicate Files</button>
      <button class="tab ${activeTab === 'recommend' ? 'active' : ''}" data-st-tab="recommend">Uninstall Recommendations (${recs.length})</button>
    </div>

    <section class="card">
      ${activeTab === 'treemap' ? `
        <div class="row" style="margin-bottom:10px">
          <div class="row" style="gap:4px">
            ${crumbs.map((c) => `<button class="btn sm tonal" data-crumb="${c.depth}">${esc(c.name)}</button>`).join('<span class="muted">›</span>')}
          </div>
          <span class="spacer"></span>
          <span class="xs muted">Click any folder block to drill down · Hover for path &amp; size</span>
        </div>
        <div id="tm-canvas" class="treemap-box"></div>
      ` : activeTab === 'large' ? `
        <div class="table-wrap">
          <table class="nx-table">
            <thead><tr><th>File</th><th>Path</th><th>Size</th></tr></thead>
            <tbody>
              ${(treeRes?.large_files || []).map((f) => `
                <tr><td><strong>${esc(f.name)}</strong></td><td class="mono xs muted">${esc(f.path)}</td><td><strong>${fmtBytes(f.size)}</strong></td></tr>`).join('') || '<tr><td colspan="3" class="empty-state small">Run storage analysis first.</td></tr>'}
            </tbody>
          </table>
        </div>
      ` : activeTab === 'duplicates' ? `
        ${(treeRes?.duplicates || []).length ? treeRes.duplicates.map((dup) => `
          <div class="card" style="background:var(--md-surface-container-low);margin-bottom:10px;padding:12px">
            <div class="row small" style="margin-bottom:6px">
              <strong>${fmtBytes(dup.size_bytes)} each</strong>
              <span class="pill warn">Wasted: ${fmtBytes(dup.wasted_bytes)}</span>
              <span class="pill">${esc(dup.verified)}</span>
            </div>
            ${dup.files.map((f) => `<div class="mono xs muted">${esc(f.path)}</div>`).join('')}
          </div>`).join('') : '<div class="empty-state small">No duplicate files detected on this drive.</div>'}
      ` : `
        <div class="row" style="margin-bottom:12px">
          <div class="xs muted">Favorites and protected games are automatically excluded. Nothing is ever uninstalled automatically.</div>
          <span class="spacer"></span>
          ${selectedRecs.size ? `<button class="btn danger sm" id="rec-bulk-del">${icon('trash')} Uninstall Selected (${selectedRecs.size})</button>` : ''}
        </div>
        <div class="table-wrap">
          <table class="nx-table">
            <thead><tr><th></th><th>Game</th><th>Recoverable</th><th>Score</th><th>Last Played / Playtime</th><th>Reasons</th></tr></thead>
            <tbody>
              ${recs.map((r) => `
                <tr>
                  <td><input type="checkbox" data-rec="${r.game_id}" ${selectedRecs.has(r.game_id) ? 'checked' : ''} /></td>
                  <td><strong>${esc(r.name)}</strong><div class="xs muted">${esc(r.storage_device)} · <span class="mono">${esc(r.title_id)}</span></div></td>
                  <td><strong>${fmtBytes(r.recoverable_bytes)}</strong></td>
                  <td><span class="pill ${r.score >= 60 ? 'err' : 'warn'}">${r.score}</span></td>
                  <td class="xs">${fmtTime(r.last_played_at)}<div class="muted">${r.playtime_minutes != null ? `${r.playtime_minutes} min (${r.playtime_source})` : 'Playtime unavailable'}</div></td>
                  <td class="xs muted">${esc(r.reasons.join(' · '))}</td>
                </tr>`).join('') || '<tr><td colspan="6" class="empty-state small">No uninstall candidates identified.</td></tr>'}
            </tbody>
          </table>
        </div>
      `}
    </section>
    <div id="tm-tip" class="tm-tooltip" style="display:none"></div>
  `;

  root.querySelector('#st-analyze').onclick = async () => {
    try {
      toast('Analyzing console storage…', 'Building treemap and checking duplicates', 'info');
      await api('/api/storage/analyze', { json: {} });
      drillPath = [];
      toast('Storage analysis complete', '', 'success');
      renderStorage(root, ctx);
    } catch (e) { toast('Analysis failed', e.message, 'error'); }
  };
  root.querySelectorAll('[data-dev]').forEach((card) => {
    card.onclick = () => { activeDevice = card.dataset.dev; drillPath = []; renderStorage(root, ctx); };
  });
  root.querySelectorAll('[data-st-tab]').forEach((t) => {
    t.onclick = () => { activeTab = t.dataset.stTab; renderStorage(root, ctx); };
  });
  root.querySelectorAll('[data-crumb]').forEach((b) => {
    b.onclick = () => { drillPath = drillPath.slice(0, Number(b.dataset.crumb)); renderStorage(root, ctx); };
  });

  // Render interactive squarified/binary-split treemap
  if (activeTab === 'treemap' && currentNode) {
    const box = root.querySelector('#tm-canvas');
    const tip = root.querySelector('#tm-tip');
    const children = (currentNode.children || []).filter((c) => c.size > 0);
    const width = box.clientWidth || 760;
    const height = box.clientHeight || 420;
    if (!children.length) {
      box.innerHTML = '<div class="empty-state small">No sized items inside this folder.</div>';
    } else {
      const rects = layoutTreemap(children, 0, 0, width, height);
      const total = currentNode.size || 1;
      box.innerHTML = rects.map((r, i) => {
        const bg = r.node.is_dir ? PALETTE_DIRS[i % PALETTE_DIRS.length] : (EXT_COLORS[r.node.ext] || '#475569');
        const showText = r.w > 46 && r.h > 28;
        const origIdx = currentNode.children.indexOf(r.node);
        return `<div class="tm-node" data-tm-idx="${origIdx}" data-tm-i="${i}" style="left:${r.x}px;top:${r.y}px;width:${Math.max(1, r.w)}px;height:${Math.max(1, r.h)}px;background:${bg}">
          ${showText ? `<div class="tm-name">${esc(r.node.name)}</div><div class="tm-size">${fmtBytes(r.node.size)} (${(r.node.size / total * 100).toFixed(1)}%)</div>` : ''}
        </div>`;
      }).join('');
      box.querySelectorAll('.tm-node').forEach((el) => {
        const r = rects[Number(el.dataset.tmI)];
        el.onmousemove = (ev) => {
          tip.style.display = 'block';
          tip.style.left = `${Math.min(window.innerWidth - 350, ev.clientX + 14)}px`;
          tip.style.top = `${Math.min(window.innerHeight - 100, ev.clientY + 14)}px`;
          tip.innerHTML = `<strong>${esc(r.node.name)}</strong> (${r.node.is_dir ? 'Folder' : 'File'})<br/>${fmtBytes(r.node.size)} · ${(r.node.size / total * 100).toFixed(1)}%<br/><span class="mono xs muted">${esc(r.node.path)}</span>`;
        };
        el.onmouseleave = () => { tip.style.display = 'none'; };
        el.onclick = () => {
          if (r.node.is_dir) {
            tip.style.display = 'none';
            drillPath.push(Number(el.dataset.tmIdx));
            renderStorage(root, ctx);
          }
        };
      });
    }
  }

  root.querySelectorAll('[data-rec]').forEach((cb) => {
    cb.onchange = () => {
      if (cb.checked) selectedRecs.add(cb.dataset.rec);
      else selectedRecs.delete(cb.dataset.rec);
      renderStorage(root, ctx);
    };
  });
  const bulkBtn = root.querySelector('#rec-bulk-del');
  if (bulkBtn) {
    bulkBtn.onclick = async () => {
      const ids = [...selectedRecs];
      if (!(await confirmDialog('Uninstall Recommended Games', `Permanently uninstall ${ids.length} game(s) and refresh storage stats?`, 'Uninstall'))) return;
      await api('/api/games/bulk', { json: { game_ids: ids, action: 'uninstall', confirmed: true } });
      selectedRecs.clear();
      toast('Uninstall complete', 'Storage statistics refreshed.', 'success');
      renderStorage(root, ctx);
    };
  }
}
