import { api, confirmDialog, esc, fmtBytes, toast } from '../utils.js';
import { icon } from '../icons.js';

let selectedAssetPath = '';
let assetData = null;
let selectedSlot = 'boxart';
let localPreviewFile = null;
let localPreviewUrl = '';

export async function renderAssets(root, ctx) {
  let listRes = { assets: [], backups: [] };
  let loadErr = '';
  try {
    listRes = await api('/api/assets/list');
  } catch (e) {
    loadErr = e.message;
  }
  const assets = listRes.assets || [];
  const backups = listRes.backups || [];
  if (selectedAssetPath && !assetData) {
    try { assetData = await api(`/api/assets/inspect?remote_path=${encodeURIComponent(selectedAssetPath)}`); } catch (e) { loadErr = e.message; }
  }

  const entries = assetData?.entries || [];
  const curEntry = entries.find((e) => e.name === selectedSlot) || entries[0] || null;
  if (curEntry) selectedSlot = curEntry.name;

  root.innerHTML = `
    <div class="grid-2" style="grid-template-columns:300px 1fr;gap:16px">
      <section class="card" style="max-height:78vh;overflow-y:auto">
        <div class="card-header">
          <div class="card-title">Aurora .asset Files</div>
          <button class="btn icon-only" id="ast-ref">${icon('refresh')}</button>
        </div>
        <label class="btn tonal sm" style="width:100%;margin-bottom:10px;cursor:pointer">${icon('upload')} Inspect Local .asset<input type="file" accept=".asset" id="ast-local" hidden /></label>
        ${loadErr ? `<div class="xs" style="color:var(--md-warning);margin-bottom:8px">${esc(loadErr)}</div>` : ''}
        <div class="stack" style="gap:4px">
          ${assets.map((a) => `
            <button class="nav-item ${selectedAssetPath === a.remote_path ? 'active' : ''}" data-asset="${esc(a.remote_path)}">
              <div style="min-width:0;flex:1">
                <div class="small" style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(a.game_name)}</div>
                <div class="xs muted mono">${esc(a.filename)} · ${fmtBytes(a.size_bytes)}</div>
              </div>
            </button>`).join('') || '<div class="empty-state small">No .asset files found on console.</div>'}
        </div>
        ${backups.length ? `
          <div class="nav-group-label" style="margin-top:14px">Backups (${backups.length})</div>
          <div class="stack xs">${backups.slice(0, 6).map((b) => `
            <div class="row"><span class="mono" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:165px">${esc(b.filename)}</span><span class="spacer"></span>${selectedAssetPath ? `<button class="btn sm tonal" data-restore="${esc(b.filename)}">Restore</button>` : ''}</div>`).join('')}
          </div>` : ''}
      </section>

      <section class="card">
        ${!assetData ? `<div class="empty-state">Select a game's <code>.asset</code> file on the left (or open a local <code>.asset</code>) to browse, edit, convert, and replace Icons, Banners, Covers, Backgrounds, and Screenshots (RXEA v1).</div>` : `
          <div class="row" style="margin-bottom:12px">
            <div>
              <div class="card-title">${esc(selectedAssetPath || 'Local .asset')}</div>
              <div class="xs muted">Format: RXEA v${assetData.version} · ${assetData.entry_count} populated slot(s) · ${assetData.screenshot_count} screenshot(s) · ${fmtBytes(assetData.total_file_bytes)}</div>
            </div>
            <span class="spacer"></span>
            ${selectedAssetPath ? `<a class="btn sm tonal" href="/api/assets/export?remote_path=${encodeURIComponent(selectedAssetPath)}&slot=${selectedSlot}&fmt=asset">${icon('download')} Export .asset</a>` : ''}
          </div>

          <div class="tabs">
            ${['icon', 'banner', 'boxart', 'slot', 'background', 'screenshot_1', 'screenshot_2', 'screenshot_3'].map((s) => {
              const info = entries.find((e) => e.name === s);
              return `<button class="tab ${selectedSlot === s ? 'active' : ''}" data-slot="${s}">${esc(s.replace('_', ' '))}${info?.present ? ' •' : ''}</button>`;
            }).join('')}
          </div>

          <div class="grid-2">
            <div class="stack">
              <div class="small" style="font-weight:700">Current Slot: ${esc(selectedSlot)}</div>
              ${curEntry?.present && curEntry.preview_data_url ? `
                <img class="asset-thumb" src="${curEntry.preview_data_url}" />
                <div class="xs muted">${curEntry.width}×${curEntry.height} · ${esc(curEntry.format_name)} · ${fmtBytes(curEntry.size)}</div>
                ${selectedAssetPath ? `<div class="row">
                  <a class="btn sm tonal" href="/api/assets/export?remote_path=${encodeURIComponent(selectedAssetPath)}&slot=${selectedSlot}&fmt=PNG">Export PNG</a>
                  <a class="btn sm tonal" href="/api/assets/export?remote_path=${encodeURIComponent(selectedAssetPath)}&slot=${selectedSlot}&fmt=JPEG">JPG</a>
                  <a class="btn sm tonal" href="/api/assets/export?remote_path=${encodeURIComponent(selectedAssetPath)}&slot=${selectedSlot}&fmt=WEBP">WebP</a>
                  <button class="btn sm danger" id="ast-clear">Clear</button>
                </div>` : ''}
              ` : `<div class="empty-state small" style="border:1px dashed var(--md-outline-variant);border-radius:12px">Slot is empty. Import an image on the right to populate it.</div>`}
            </div>

            <div class="stack">
              <div class="small" style="font-weight:700">Import, Edit &amp; Preview Before Applying</div>
              <label class="btn tonal sm" style="cursor:pointer">${icon('upload')} Choose PNG / JPG / WebP / BMP<input type="file" accept="image/*" id="ast-img-in" hidden /></label>
              ${localPreviewUrl ? `<img class="asset-thumb" id="ast-edit-prev" src="${localPreviewUrl}" />` : ''}
              <div class="grid-2" style="gap:8px">
                <div class="field"><label>Brightness (${1.0})</label><input type="range" id="ed-bri" min="0.4" max="1.8" step="0.05" value="1" /></div>
                <div class="field"><label>Contrast</label><input type="range" id="ed-con" min="0.4" max="1.8" step="0.05" value="1" /></div>
                <div class="field"><label>Saturation</label><input type="range" id="ed-sat" min="0" max="2" step="0.05" value="1" /></div>
                <div class="field"><label>Rotate</label>
                  <select id="ed-rot"><option value="0">0°</option><option value="90">90°</option><option value="180">180°</option><option value="270">270°</option></select>
                </div>
              </div>
              <div class="row small">
                <label class="switch"><input type="checkbox" id="ed-rec" checked /> Fit recommended Aurora dimensions</label>
                <label class="switch"><input type="checkbox" id="ed-fh" /> Flip H</label>
              </div>
              <div class="row">
                <button class="btn tonal sm" id="ast-prev-btn">${icon('eye')} Preview Edit</button>
                ${selectedAssetPath ? `<button class="btn primary sm" id="ast-apply-btn">Backup &amp; Apply to Console</button>` : ''}
              </div>
            </div>
          </div>
        `}
      </section>
    </div>
  `;

  const getOpts = () => ({
    slot: selectedSlot,
    use_recommended: root.querySelector('#ed-rec')?.checked ?? true,
    fit_mode: 'cover',
    brightness: Number(root.querySelector('#ed-bri')?.value ?? 1),
    contrast: Number(root.querySelector('#ed-con')?.value ?? 1),
    saturation: Number(root.querySelector('#ed-sat')?.value ?? 1),
    rotate_deg: Number(root.querySelector('#ed-rot')?.value ?? 0),
    flip_h: root.querySelector('#ed-fh')?.checked ?? false,
  });

  root.querySelector('#ast-ref').onclick = () => renderAssets(root, ctx);
  root.querySelectorAll('[data-asset]').forEach((b) => {
    b.onclick = async () => {
      selectedAssetPath = b.dataset.asset;
      assetData = null;
      localPreviewUrl = '';
      renderAssets(root, ctx);
    };
  });
  root.querySelector('#ast-local').onchange = async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const fd = new FormData();
    fd.append('file', f);
    try {
      assetData = await api('/api/assets/inspect-local', { method: 'POST', body: fd });
      selectedAssetPath = '';
      renderAssets(root, ctx);
    } catch (err) { toast('Invalid .asset file', err.message, 'error'); }
  };
  root.querySelectorAll('[data-slot]').forEach((t) => {
    t.onclick = () => { selectedSlot = t.dataset.slot; renderAssets(root, ctx); };
  });
  const imgIn = root.querySelector('#ast-img-in');
  if (imgIn) {
    imgIn.onchange = (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      localPreviewFile = f;
      localPreviewUrl = URL.createObjectURL(f);
      renderAssets(root, ctx);
    };
  }
  const prevBtn = root.querySelector('#ast-prev-btn');
  if (prevBtn) {
    prevBtn.onclick = async () => {
      if (!localPreviewFile) return toast('Choose an image first', '', 'warning');
      const fd = new FormData();
      fd.append('file', localPreviewFile);
      fd.append('opts', JSON.stringify(getOpts()));
      const res = await api('/api/assets/preview-edit', { method: 'POST', body: fd });
      localPreviewUrl = res.preview_data_url;
      toast('Preview updated', `${res.width}×${res.height}`, 'info');
      renderAssets(root, ctx);
    };
  }
  const applyBtn = root.querySelector('#ast-apply-btn');
  if (applyBtn) {
    applyBtn.onclick = async () => {
      if (!localPreviewFile) return toast('Choose an image first', '', 'warning');
      const fd = new FormData();
      fd.append('remote_path', selectedAssetPath);
      fd.append('slot', selectedSlot);
      fd.append('opts', JSON.stringify(getOpts()));
      fd.append('file', localPreviewFile);
      try {
        const res = await api('/api/assets/replace', { method: 'POST', body: fd });
        toast('Asset updated safely', `Backup saved · ${res.width}×${res.height}`, 'success');
        assetData = await api(`/api/assets/inspect?remote_path=${encodeURIComponent(selectedAssetPath)}`);
        renderAssets(root, ctx);
      } catch (err) { toast('Apply failed', err.message, 'error'); }
    };
  }
  const clrBtn = root.querySelector('#ast-clear');
  if (clrBtn) {
    clrBtn.onclick = async () => {
      if (!(await confirmDialog('Clear Slot', `Clear '${selectedSlot}' from ${selectedAssetPath}? (Automatic backup is created.)`, 'Clear'))) return;
      await api('/api/assets/clear-slot', { json: { remote_path: selectedAssetPath, slot: selectedSlot } });
      assetData = await api(`/api/assets/inspect?remote_path=${encodeURIComponent(selectedAssetPath)}`);
      renderAssets(root, ctx);
    };
  }
  root.querySelectorAll('[data-restore]').forEach((b) => {
    b.onclick = async () => {
      await api('/api/assets/restore-backup', { json: { backup_filename: b.dataset.restore, remote_path: selectedAssetPath } });
      toast('Backup restored', b.dataset.restore, 'success');
      assetData = await api(`/api/assets/inspect?remote_path=${encodeURIComponent(selectedAssetPath)}`);
      renderAssets(root, ctx);
    };
  });
}
