import { api, applyTheme, confirmDialog, esc, fmtBytes, fmtTime, openModal, toast } from '../utils.js';
import { icon } from '../icons.js';

export async function renderSkins(root, ctx) {
  const data = await api('/api/skins');
  const installed = data.installed || [];
  const backups = data.backups || [];

  root.innerHTML = `
    <div class="row" style="margin-bottom:14px">
      <div class="small muted">Manage Aurora skins, backups, and extract dynamic Material You color palettes directly from installed skin assets.</div>
      <span class="spacer"></span>
      <label class="btn tonal sm" style="cursor:pointer">${icon('eye')} Inspect Local .xzp<input type="file" accept=".xzp" id="sk-xzp-local" hidden /></label>
      <label class="btn primary sm" style="cursor:pointer">${icon('upload')} Install Skin (.zip / .xzp)<input type="file" accept=".zip,.xzp" id="sk-install" hidden /></label>
      <label class="btn tonal sm" style="cursor:pointer">${icon('refresh')} Update (.zip / .xzp)<input type="file" accept=".zip,.xzp" id="sk-update" hidden /></label>
      <button class="btn tonal sm" id="sk-ref">${icon('refresh')}</button>
    </div>

    ${data.error ? `<div class="pill warn" style="margin-bottom:12px">${esc(data.error)}</div>` : ''}

    <div class="grid-3" style="margin-bottom:18px">
      ${installed.map((s) => `
        <section class="card">
          ${s.preview_data_url ? `<img class="skin-preview-img" src="${s.preview_data_url}" />` : `<div class="skin-preview-img" style="display:flex;align-items:center;justify-content:center;color:var(--md-on-surface-variant)">No preview</div>`}
          <div style="margin-top:10px">
            <div class="row"><strong>${esc(s.name)}</strong><span class="spacer"></span><span class="xs muted">${esc(s.version || (s.is_xzp ? 'XUIZ v1' : '—'))}</span></div>
            <div class="xs muted">${esc(s.author || (s.is_xzp ? `${s.entry_count ?? '?'} archive entries` : 'Unknown author'))} · ${s.is_archive ? fmtBytes(s.size_bytes) : 'Folder'}</div>
            ${s.xzp_error ? `<div class="xs" style="color:var(--md-error)">${esc(s.xzp_error)}</div>` : ''}
          </div>
          <div class="row" style="margin-top:12px;gap:6px">
            ${(!s.is_archive || s.is_xzp) ? `<button class="btn primary sm" data-extract="${esc(s.folder_name)}">${icon('skins')} Extract Palette</button>` : ''}
            ${s.is_xzp ? `<button class="btn tonal sm" data-xzp-info="${esc(s.folder_name)}">Inspect</button><button class="btn tonal sm" data-xzp-unpack="${esc(s.folder_name)}">Extract</button>` : ''}
            <button class="btn tonal sm" data-backup="${esc(s.folder_name)}">Backup</button>
            <button class="btn danger sm" data-rm="${esc(s.folder_name)}">${icon('trash')}</button>
          </div>
        </section>`).join('') || '<div class="card empty-state small">No Aurora skins found on console. Connect Xbox 360 or import a skin ZIP.</div>'}
    </div>

    <section class="card">
      <div class="card-title" style="margin-bottom:10px">Local Skin Backups &amp; Versions (${backups.length})</div>
      ${!backups.length ? '<div class="empty-state small">Backups created before updates or manually appear here.</div>' : `
        <div class="table-wrap">
          <table class="nx-table">
            <thead><tr><th>Backup Archive</th><th>Size</th><th>Created</th><th>Actions</th></tr></thead>
            <tbody>
              ${backups.map((b) => `
                <tr>
                  <td class="mono xs">${esc(b.filename)}</td>
                  <td class="xs">${fmtBytes(b.size_bytes)}</td>
                  <td class="xs">${fmtTime(b.created_at)}</td>
                  <td>
                    <div class="row" style="gap:6px">
                      <button class="btn sm primary" data-restore="${esc(b.filename)}">Restore</button>
                      <a class="btn sm tonal" href="/api/skins/backups/${encodeURIComponent(b.filename)}">Export</a>
                    </div>
                  </td>
                </tr>`).join('')}
            </tbody>
          </table>
        </div>`}
    </section>
  `;

  root.querySelector('#sk-ref').onclick = () => renderSkins(root, ctx);
  const handleZip = (isUpdate) => async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const fd = new FormData();
    fd.append('is_update', isUpdate ? 'true' : 'false');
    fd.append('file', f);
    const ep = f.name.toLowerCase().endsWith('.xzp') ? '/api/skins/install-xzp' : '/api/skins/install-zip';
    try {
      const res = await api(ep, { method: 'POST', body: fd });
      toast(isUpdate ? 'Skin updated safely' : 'Skin installed', `${res.name} -> ${res.remote_path}`, 'success');
      renderSkins(root, ctx);
    } catch (err) { toast('Skin install failed', err.message, 'error'); }
  };
  root.querySelector('#sk-install').onchange = handleZip(false);
  root.querySelector('#sk-update').onchange = handleZip(true);
  root.querySelector('#sk-xzp-local').onchange = async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const fd = new FormData();
    fd.append('file', f);
    try {
      const res = await api('/api/skins/xzp/inspect-local', { method: 'POST', body: fd });
      openModal(`XZP Archive — ${f.name}`, `
        <div class="small" style="margin-bottom:8px">Format: <strong>${esc(res.format)} v${res.version}</strong> · ${res.entry_count} entries · ${fmtBytes(res.total_bytes)} · Size match: ${res.size_matches ? 'Yes' : 'No'}</div>
        <div class="row" style="margin-bottom:10px;gap:6px">${Object.entries(res.extensions || {}).map(([ext, c]) => `<span class="pill">${esc(ext)}: ${c}</span>`).join('')}</div>
        ${res.palette ? `<div class="swatch-row" style="margin-bottom:10px">${res.palette.extracted_colors.map((hx) => `<span class="swatch" style="background:${hx}" title="${hx}"></span>`).join('')}</div>` : ''}
        <pre class="diff-box">${esc((res.entries || []).map((en) => `${en.name} (${fmtBytes(en.size)})`).join('\n'))}</pre>`, { wide: true });
    } catch (err) { toast('Invalid XZP archive', err.message, 'error'); }
  };
  root.querySelectorAll('[data-xzp-info]').forEach((b) => {
    b.onclick = async () => {
      try {
        const res = await api(`/api/skins/xzp/inspect?skin=${encodeURIComponent(b.dataset.xzpInfo)}`);
        openModal(`XZP Archive — ${b.dataset.xzpInfo}`, `
          <div class="small" style="margin-bottom:8px">Format: <strong>${esc(res.format)} v${res.version}</strong> · ${res.entry_count} entries · ${fmtBytes(res.total_bytes)}</div>
          <div class="row" style="margin-bottom:10px;gap:6px">${Object.entries(res.extensions || {}).map(([ext, c]) => `<span class="pill">${esc(ext)}: ${c}</span>`).join('')}</div>
          <pre class="diff-box">${esc((res.entries || []).map((en) => `${en.name} (${fmtBytes(en.size)})`).join('\n'))}</pre>`, { wide: true });
      } catch (err) { toast('Inspect failed', err.message, 'error'); }
    };
  });
  root.querySelectorAll('[data-xzp-unpack]').forEach((b) => {
    b.onclick = async () => {
      try {
        toast('Extracting XZP locally…', 'Original console archive stays untouched.', 'info');
        const res = await api('/api/skins/xzp/extract', { json: { skin: b.dataset.xzpUnpack } });
        toast('Extracted locally', `${res.extracted_count} files -> ${res.extracted_dir}`, 'success');
      } catch (err) { toast('Extract failed', err.message, 'error'); }
    };
  });

  root.querySelectorAll('[data-backup]').forEach((b) => {
    b.onclick = async () => {
      try {
        const res = await api(`/api/skins/${encodeURIComponent(b.dataset.backup)}/backup`, { method: 'POST' });
        toast('Skin backed up', `${res.filename} (${res.file_count} files)`, 'success');
        renderSkins(root, ctx);
      } catch (err) { toast('Backup failed', err.message, 'error'); }
    };
  });
  root.querySelectorAll('[data-restore]').forEach((b) => {
    b.onclick = async () => {
      await api('/api/skins/restore', { json: { filename: b.dataset.restore } });
      toast('Skin restored', b.dataset.restore, 'success');
      renderSkins(root, ctx);
    };
  });
  root.querySelectorAll('[data-rm]').forEach((b) => {
    b.onclick = async () => {
      if (!(await confirmDialog('Uninstall Skin', `Remove '${b.dataset.rm}' from Aurora\\Skins?`, 'Uninstall'))) return;
      await api(`/api/skins/${encodeURIComponent(b.dataset.rm)}?confirmed=true`, { method: 'DELETE' });
      toast('Skin removed', b.dataset.rm, 'success');
      renderSkins(root, ctx);
    };
  });
  root.querySelectorAll('[data-extract]').forEach((b) => {
    b.onclick = async () => {
      try {
        toast('Extracting Aurora skin colors…', b.dataset.extract, 'info');
        const res = await api('/api/skins/extract-palette', {
          json: { skin: b.dataset.extract, mode: ctx.theme?.mode || 'dark', variant: ctx.theme?.variant || 'tonal_spot' },
        });
        let chosen = res.seed_color;
        openModal(`Material You Palette — ${res.skin_name}`, `
          <p class="xs muted" style="margin-top:0">Sampled ${res.images_sampled} image texture(s) from this Aurora skin. Pick a representative swatch to preview and apply to Nexora.</p>
          <div class="swatch-row" style="margin-bottom:16px">
            ${res.extracted_colors.map((hx) => `<button class="swatch" data-hx="${hx}" style="background:${hx}" title="${hx}"></button>`).join('')}
          </div>
          <div class="card" style="background:var(--md-surface-container-low);margin-bottom:14px">
            <div class="row">
              <span class="pill primary" id="pk-badge" style="background:${chosen};color:#fff">Seed: ${chosen}</span>
              <span class="spacer"></span>
              <select id="pk-var" style="width:150px">
                <option value="tonal_spot">Tonal Spot</option>
                <option value="vibrant">Vibrant</option>
                <option value="expressive">Expressive</option>
                <option value="neutral">Neutral</option>
                <option value="monochrome">Monochrome</option>
              </select>
            </div>
          </div>
          <div class="row" style="justify-content:flex-end">
            <button class="btn tonal" id="pk-cancel">Cancel</button>
            <button class="btn primary" id="pk-apply">Apply Theme Across Devices</button>
          </div>`, {
          onMount: (m) => {
            m.querySelectorAll('[data-hx]').forEach((sw) => {
              sw.onclick = () => {
                chosen = sw.dataset.hx;
                const badge = m.querySelector('#pk-badge');
                badge.textContent = `Seed: ${chosen}`;
                badge.style.background = chosen;
              };
            });
            m.querySelector('#pk-cancel').onclick = () => document.getElementById('nx-modal-close').click();
            m.querySelector('#pk-apply').onclick = async () => {
              const saved = await api('/api/theme', {
                method: 'PUT',
                json: {
                  seed_color: chosen,
                  variant: m.querySelector('#pk-var').value,
                  active_source: 'aurora_skin',
                  source_skin_name: res.skin_name,
                  custom_primary: null,
                  custom_secondary: null,
                  custom_tertiary: null,
                },
              });
              ctx.theme = saved.theme;
              applyTheme(saved.theme, saved.palette);
              toast('Theme applied from Aurora skin', res.skin_name, 'success');
              document.getElementById('nx-modal-close').click();
            };
          },
        });
      } catch (err) { toast('Extraction failed', err.message, 'error'); }
    };
  });
}
