import { api, confirmDialog, esc, fmtTime, openModal, toast } from '../utils.js';
import { icon } from '../icons.js';

let dlTab = 'settings'; // settings | plugins | quicklaunch | raw | backups
let pendingUpdates = { Settings: {}, Plugins: {}, QuickLaunchButtons: {} };

export async function renderDashLaunch(root, ctx) {
  const data = await api('/api/dashlaunch');
  const catalog = data.catalog || {};
  const settings = data.settings || {};
  const ql = data.quick_launch || {};
  const plugins = data.plugins || [];
  const backups = data.backups || [];
  const validation = data.validation || { valid: true, errors: [], warnings: [] };

  // Group Settings catalog entries
  const groups = {};
  for (const [key, meta] of Object.entries(catalog)) {
    if (meta.section !== 'Settings') continue;
    const g = meta.group || 'General';
    (groups[g] = groups[g] || []).push([key, meta]);
  }

  const pathsSec = data.paths_section_name || 'Paths';
  const curVal = (sec, key) => {
    const effSec = sec === 'QuickLaunchButtons' ? pathsSec : sec;
    if (pendingUpdates[effSec] && key in pendingUpdates[effSec]) return pendingUpdates[effSec][key];
    const src = sec === 'Settings' ? settings : ((sec === 'QuickLaunchButtons' || sec === 'Paths') ? ql : (sec === 'Externals' ? (data.externals || {}) : {}));
    for (const [k, v] of Object.entries(src)) {
      if (k.toLowerCase() === key.toLowerCase()) return v;
    }
    return '';
  };

  root.innerHTML = `
    ${data.error ? `<div class="card" style="margin-bottom:14px;border-color:var(--md-warning)"><span class="pill warn">Could not read console launch.ini</span><p class="small muted">${esc(data.error)}</p></div>` : ''}
    <div class="row" style="margin-bottom:12px">
      <div class="tabs" style="margin-bottom:0">
        <button class="tab ${dlTab === 'settings' ? 'active' : ''}" data-dlt="settings">Graphical Settings</button>
        <button class="tab ${dlTab === 'plugins' ? 'active' : ''}" data-dlt="plugins">Plugins (1–5)</button>
        <button class="tab ${dlTab === 'quicklaunch' ? 'active' : ''}" data-dlt="quicklaunch">Paths &amp; Buttons</button>
        <button class="tab ${dlTab === 'raw' ? 'active' : ''}" data-dlt="raw">Raw launch.ini</button>
        <button class="tab ${dlTab === 'backups' ? 'active' : ''}" data-dlt="backups">Backups (${backups.length})</button>
      </div>
      <span class="spacer"></span>
      ${!data.error ? `
        <button class="btn tonal sm" id="dl-diff">Preview Diff</button>
        <button class="btn primary sm" id="dl-save">Backup, Validate &amp; Save</button>
      ` : ''}
      <button class="btn icon-only" id="dl-ref">${icon('refresh')}</button>
    </div>

    ${validation.errors?.length || validation.warnings?.length ? `
      <div class="card" style="margin-bottom:14px;padding:12px">
        <div class="row" style="gap:6px">
          ${validation.errors.map((e) => `<span class="pill err">Error: ${esc(e.message)}</span>`).join('')}
          ${validation.warnings.map((w) => `<span class="pill warn">Note: ${esc(w.message)}</span>`).join('')}
        </div>
      </div>` : ''}

    ${dlTab === 'settings' ? `
      <div class="grid-2">
        ${Object.entries(groups).map(([gname, entries]) => `
          <section class="card">
            <div class="card-title" style="margin-bottom:10px">${esc(gname)}</div>
            <div class="stack">
              ${entries.map(([key, meta]) => {
                const v = curVal('Settings', key);
                if (meta.type === 'bool') {
                  const checked = String(v).toLowerCase() === 'true' || String(v) === '1';
                  return `<label class="row" style="justify-content:space-between;cursor:pointer">
                    <div><div class="small" style="font-weight:600">${esc(meta.label)} <span class="xs mono muted">(${esc(key)})</span></div><div class="xs muted">${esc(meta.description)}</div></div>
                    <input type="checkbox" data-sec="Settings" data-key="${esc(key)}" data-type="bool" ${checked ? 'checked' : ''} style="width:18px;height:18px;accent-color:var(--md-primary);flex-shrink:0" />
                  </label>`;
                }
                return `<div class="field"><label>${esc(meta.label)} (${esc(key)})</label><input class="input mono xs" data-sec="Settings" data-key="${esc(key)}" data-type="${meta.type}" value="${esc(v)}" placeholder="${esc(meta.default)}" /><span class="xs muted">${esc(meta.description)}</span></div>`;
              }).join('')}
            </div>
          </section>`).join('')}
      </div>
    ` : dlTab === 'plugins' ? `
      <section class="card">
        <div class="row" style="margin-bottom:12px">
          <div><div class="card-title">DashLaunch Background Plugins</div><div class="xs muted">Upload .xex plugins directly to <code>Hdd1:\Plugins</code> or map existing files to slots 1–5.</div></div>
          <span class="spacer"></span>
          <label class="btn primary sm" style="cursor:pointer">${icon('upload')} Upload Plugin .xex<input type="file" accept=".xex" id="dl-pl-file" hidden /></label>
        </div>
        <div class="stack">
          ${plugins.map((p) => {
            const val = p.key in pendingUpdates.Plugins ? pendingUpdates.Plugins[p.key] : p.path;
            return `
              <div class="row" style="background:var(--md-surface-container-low);padding:10px 12px;border-radius:12px">
                <span class="pill ${p.missing ? 'err' : (p.path ? 'ok' : '')}" style="min-width:74px;justify-content:center">${esc(p.key)}</span>
                <input class="input mono xs" style="flex:1" data-sec="Plugins" data-key="${esc(p.key)}" value="${esc(val)}" placeholder="Hdd:\\Plugins\\example.xex" />
                ${p.missing ? '<span class="pill err">Missing on console</span>' : (!p.valid_path && p.path ? '<span class="pill err">Invalid path</span>' : '')}
                <button class="btn sm danger" data-clear-pl="${esc(p.key)}">Clear</button>
              </div>`;
          }).join('')}
        </div>
        ${(data.available_plugins || []).length ? `
          <div class="nav-group-label" style="margin-top:16px">Detected Plugins in Hdd1:\\Plugins</div>
          <div class="row">${data.available_plugins.map((ap) => `<span class="pill mono xs">${esc(ap)}</span>`).join('')}</div>` : ''}
      </section>
    ` : dlTab === 'quicklaunch' ? `
      <section class="card">
        <div class="card-title" style="margin-bottom:10px">Boot &amp; QuickLaunch Paths ([${esc(pathsSec)}])</div>
        <div class="grid-2">
          ${Object.entries(catalog).filter(([, m]) => m.section === 'Paths' || m.section === 'QuickLaunchButtons').map(([key, meta]) => `
            <div class="field"><label>${esc(meta.label)} (${esc(key)})</label><input class="input mono xs" data-sec="${esc(pathsSec)}" data-key="${esc(key)}" value="${esc(curVal('Paths', key))}" placeholder="Hdd:\\Aurora 0.7b.2 - Release Package\\Aurora.xex" /></div>`).join('')}
        </div>
      </section>
    ` : dlTab === 'raw' ? `
      <section class="card">
        <div class="row" style="margin-bottom:8px">
          <div class="small muted">Editing <code>${esc(data.remote_path)}</code> · Unknown sections &amp; comments are preserved automatically in graphical mode.</div>
          <span class="spacer"></span>
          <button class="btn primary sm" id="dl-save-raw">Validate &amp; Save Raw INI</button>
        </div>
        <textarea id="dl-raw-text" class="mono" rows="24">${esc(data.raw || '')}</textarea>
      </section>
    ` : `
      <section class="card table-wrap">
        <div class="card-title" style="margin-bottom:10px">Automatic Backups &amp; Versions</div>
        ${!backups.length ? '<div class="empty-state small">Every save automatically snapshots the previous launch.ini here.</div>' : `
          <table class="nx-table">
            <thead><tr><th>Created</th><th>Label / Reason</th><th>SHA-256</th><th>Action</th></tr></thead>
            <tbody>
              ${backups.map((b) => `
                <tr>
                  <td class="xs">${fmtTime(b.created_at)}</td>
                  <td>${esc(b.label || b.reason)}</td>
                  <td class="mono xs muted">${esc(b.sha256.slice(0, 14))}…</td>
                  <td><button class="btn sm primary" data-dl-restore="${b.id}">Restore</button></td>
                </tr>`).join('')}
            </tbody>
          </table>`}
      </section>
    `}
  `;

  root.querySelectorAll('[data-dlt]').forEach((b) => { b.onclick = () => { dlTab = b.dataset.dlt; renderDashLaunch(root, ctx); }; });
  root.querySelector('#dl-ref').onclick = () => { pendingUpdates = { Settings: {}, Plugins: {}, QuickLaunchButtons: {} }; renderDashLaunch(root, ctx); };

  root.querySelectorAll('[data-sec]').forEach((el) => {
    el.onchange = () => {
      const sec = el.dataset.sec;
      const key = el.dataset.key;
      const val = el.dataset.type === 'bool' ? (el.checked ? 'true' : 'false') : el.value;
      pendingUpdates[sec] = pendingUpdates[sec] || {};
      pendingUpdates[sec][key] = val;
    };
  });
  root.querySelectorAll('[data-clear-pl]').forEach((b) => {
    b.onclick = () => {
      pendingUpdates.Plugins[b.dataset.clearPl] = '';
      renderDashLaunch(root, ctx);
    };
  });
  const plFile = root.querySelector('#dl-pl-file');
  if (plFile) {
    plFile.onchange = async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      const fd = new FormData();
      fd.append('file', f);
      fd.append('slot', '0');
      try {
        const res = await api('/api/dashlaunch/plugins/upload', { method: 'POST', body: fd });
        toast('Plugin uploaded', res.remote_path, 'success');
        renderDashLaunch(root, ctx);
      } catch (err) { toast('Plugin upload failed', err.message, 'error'); }
    };
  }
  const diffBtn = root.querySelector('#dl-diff');
  if (diffBtn) {
    diffBtn.onclick = async () => {
      try {
        const res = await api('/api/dashlaunch/preview', { json: { updates: pendingUpdates } });
        openModal('launch.ini Diff Preview', `<pre class="diff-box">${esc(res.diff || 'No changes pending.')}</pre>`, { wide: true });
      } catch (err) { toast('Preview failed', err.message, 'error'); }
    };
  }
  const saveBtn = root.querySelector('#dl-save');
  if (saveBtn) {
    saveBtn.onclick = async () => {
      try {
        const res = await api('/api/dashlaunch', { method: 'PUT', json: { updates: pendingUpdates } });
        if (!res.ok) {
          toast('Validation failed', res.validation.errors.map((e) => e.message).join('; '), 'error');
          return;
        }
        pendingUpdates = { Settings: {}, Plugins: {}, QuickLaunchButtons: {} };
        toast('Saved & verified launch.ini', `Backup ${res.backup.id} created`, 'success');
        renderDashLaunch(root, ctx);
      } catch (err) { toast('Save failed', err.message, 'error'); }
    };
  }
  const rawSave = root.querySelector('#dl-save-raw');
  if (rawSave) {
    rawSave.onclick = async () => {
      const res = await api('/api/dashlaunch', { method: 'PUT', json: { raw_text: root.querySelector('#dl-raw-text').value } });
      if (!res.ok) return toast('Validation failed', res.validation.errors.map((e) => e.message).join('; '), 'error');
      toast('Saved & verified raw launch.ini', '', 'success');
      renderDashLaunch(root, ctx);
    };
  }
  root.querySelectorAll('[data-dl-restore]').forEach((b) => {
    b.onclick = async () => {
      if (!(await confirmDialog('Restore launch.ini', 'Restore this backup to the console? (Current launch.ini will also be backed up first.)', 'Restore', false))) return;
      await api(`/api/dashlaunch/restore/${b.dataset.dlRestore}`, { method: 'POST' });
      toast('Restored launch.ini backup', b.dataset.dlRestore, 'success');
      renderDashLaunch(root, ctx);
    };
  });
}
