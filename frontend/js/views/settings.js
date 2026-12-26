import { api, applyTheme, confirmDialog, esc, fmtBytes, fmtTime, toast } from '../utils.js';
import { icon } from '../icons.js';

let setTab = 'appearance'; // appearance | devices | system | sync

const SEED_PRESETS = ['#6750A4', '#006A6A', '#1E5EFF', '#C0392B', '#1B8A5A', '#D97706', '#C2185B', '#455A64'];

export async function renderSettings(root, ctx) {
  const [setRes, thRes, devRes] = await Promise.all([
    api('/api/settings'),
    api('/api/theme'),
    api('/api/devices'),
  ]);
  const s = setRes.settings;
  const th = thRes.theme;
  const devices = devRes.devices || [];

  root.innerHTML = `
    <div class="tabs">
      <button class="tab ${setTab === 'appearance' ? 'active' : ''}" data-st="appearance">Material You Theme</button>
      <button class="tab ${setTab === 'devices' ? 'active' : ''}" data-st="devices">Paired Devices &amp; LAN</button>
      <button class="tab ${setTab === 'sync' ? 'active' : ''}" data-st="sync">Sync, Storage &amp; Transfers</button>
      <button class="tab ${setTab === 'system' ? 'active' : ''}" data-st="system">Notifications, Backup &amp; Info</button>
    </div>

    ${setTab === 'appearance' ? `
      <div class="grid-2">
        <section class="card stack">
          <div class="card-title">Dynamic Palette &amp; Style</div>
          <div class="field"><label>Accent Seed Color ${th.source_skin_name ? `(from Aurora skin: ${esc(th.source_skin_name)})` : ''}</label>
            <div class="swatch-row">
              ${SEED_PRESETS.map((hx) => `<button class="swatch" data-seed="${hx}" style="background:${hx};border-color:${th.seed_color === hx ? '#fff' : 'rgba(255,255,255,0.2)'}"></button>`).join('')}
              <input type="color" id="th-seed" value="${esc(th.seed_color || '#6750A4')}" style="width:42px;height:34px;border:0;background:transparent;cursor:pointer" />
            </div>
          </div>
          <div class="grid-2">
            <div class="field"><label>Mode</label>
              <select id="th-mode"><option value="dark" ${th.mode === 'dark' ? 'selected' : ''}>Dark</option><option value="light" ${th.mode === 'light' ? 'selected' : ''}>Light</option></select>
            </div>
            <div class="field"><label>Palette Variant</label>
              <select id="th-var">
                ${['tonal_spot', 'vibrant', 'expressive', 'neutral', 'monochrome'].map((v) => `<option value="${v}" ${th.variant === v ? 'selected' : ''}>${v.replace('_', ' ')}</option>`).join('')}
              </select>
            </div>
            <div class="field"><label>Interface Density</label>
              <select id="th-den"><option value="compact" ${th.density === 'compact' ? 'selected' : ''}>Compact</option><option value="comfortable" ${th.density === 'comfortable' ? 'selected' : ''}>Comfortable</option><option value="spacious" ${th.density === 'spacious' ? 'selected' : ''}>Spacious</option></select>
            </div>
            <div class="field"><label>Surface Style</label>
              <select id="th-surf"><option value="elevated" ${th.surface_style === 'elevated' ? 'selected' : ''}>Elevated</option><option value="tonal" ${th.surface_style === 'tonal' ? 'selected' : ''}>Tonal Flat</option><option value="outlined" ${th.surface_style === 'outlined' ? 'selected' : ''}>Outlined</option></select>
            </div>
          </div>
          <div class="field"><label>Corner Roundness (${th.corner_radius}px)</label><input type="range" id="th-rad" min="6" max="28" value="${th.corner_radius}" /></div>
          <label class="switch small"><input type="checkbox" id="th-motion" ${th.reduced_motion ? 'checked' : ''} /> Reduced motion</label>
          <div class="row">
            <button class="btn primary sm" id="th-save">Save &amp; Broadcast Theme</button>
            <button class="btn tonal sm" id="th-skin-jump">${icon('skins')} Match Aurora Skin</button>
          </div>
        </section>

        <section class="card stack">
          <div class="card-title">Live Preview</div>
          <div style="background:var(--md-surface-container-lowest);padding:16px;border-radius:var(--nx-radius);border:1px solid var(--md-outline-variant)">
            <div class="row" style="margin-bottom:12px">
              <span class="pill primary">Primary Container</span>
              <span class="pill ok">Connected</span>
              <span class="pill warn">Queueing</span>
            </div>
            <div class="kpi-val" style="color:var(--md-primary)">Nexora 360</div>
            <div class="small muted" style="margin:4px 0 12px">Previewing live Material You tokens synced across your Linux desktop and paired LAN devices.</div>
            <div class="row"><button class="btn primary sm">Primary Action</button><button class="btn tonal sm">Secondary</button><button class="btn outlined sm">Outlined</button></div>
            <div class="progress" style="margin-top:14px"><div style="width:68%"></div></div>
          </div>
        </section>
      </div>
    ` : setTab === 'devices' ? `
      <section class="card" style="margin-bottom:16px">
        <div class="card-title" style="margin-bottom:8px">LAN Web &amp; Android PWA Access</div>
        <p class="xs muted" style="margin-top:0">Open any of these URLs from your phone or Windows PC on the same local network. New devices request pairing and must be approved from this Linux host desktop.</p>
        <div class="row">
          ${(setRes.lan_addresses || []).map((ip) => `<span class="pill primary mono">http://${esc(ip)}:${s.general?.host_port || 8420}</span>`).join('') || '<span class="pill warn">No LAN interface detected</span>'}
        </div>
        <div class="row" style="margin-top:12px">
          <label class="switch small"><input type="checkbox" id="gen-lan-only" ${s.general?.restrict_to_lan ? 'checked' : ''} /> Restrict connections to LAN/loopback only</label>
          <label class="switch small"><input type="checkbox" id="gen-pair" ${s.general?.require_pairing_for_lan ? 'checked' : ''} /> Require pairing for new LAN browsers</label>
          <button class="btn primary sm" id="gen-save">Save</button>
        </div>
      </section>
      <section class="card table-wrap">
        <div class="card-title" style="margin-bottom:10px">Paired &amp; Pending Devices (${devices.length})</div>
        <table class="nx-table">
          <thead><tr><th>Device</th><th>Type / IP</th><th>Status</th><th>Last Seen</th><th>Actions</th></tr></thead>
          <tbody>
            ${devices.map((d) => `
              <tr>
                <td><strong>${esc(d.name)}</strong> ${d.is_host_desktop ? '<span class="pill info">Host</span>' : ''}${d.pairing_code ? `<div class="mono" style="color:var(--md-primary);font-weight:700">Code: ${esc(d.pairing_code)}</div>` : ''}</td>
                <td class="xs">${esc(d.device_type)}<div class="mono muted">${esc(d.ip_address)}</div></td>
                <td><span class="pill ${d.status === 'approved' ? 'ok' : (d.status === 'pending' ? 'warn' : 'err')}">${esc(d.status)}</span></td>
                <td class="xs muted">${fmtTime(d.last_seen_at)}</td>
                <td>
                  <div class="row" style="gap:6px">
                    ${d.status === 'pending' ? `<button class="btn sm primary" data-approve="${d.id}">Approve</button><button class="btn sm danger" data-deny="${d.id}">Deny</button>` : ''}
                    ${d.status === 'approved' && !d.is_host_desktop ? `<button class="btn sm danger" data-revoke="${d.id}">Revoke</button>` : ''}
                  </div>
                </td>
              </tr>`).join('')}
          </tbody>
        </table>
      </section>
    ` : setTab === 'sync' ? `
      <div class="grid-2">
        <section class="card stack">
          <div class="card-title">Automatic Synchronization</div>
          <label class="switch small"><input type="checkbox" id="sy-en" ${s.sync?.enabled ? 'checked' : ''} /> Enable periodic sync</label>
          <label class="switch small"><input type="checkbox" id="sy-start" ${s.sync?.on_startup ? 'checked' : ''} /> Sync on startup</label>
          <label class="switch small"><input type="checkbox" id="sy-cov" ${s.sync?.sync_covers ? 'checked' : ''} /> Cache game covers during sync</label>
          <label class="switch small"><input type="checkbox" id="sy-sto" ${s.sync?.sync_storage ? 'checked' : ''} /> Analyze storage during sync</label>
          <div class="field"><label>Sync Interval (seconds)</label><input class="input" type="number" id="sy-int" min="30" value="${s.sync?.interval_sec ?? 180}" /></div>
          <div class="field"><label>Game Scan Locations (one per line)</label><textarea id="st-locs" class="mono xs" rows="4">${esc((s.storage?.scan_locations || []).join('\n'))}</textarea></div>
          <div class="field"><label>Aurora Folder on Console</label><input class="input mono xs" id="st-aur" value="${esc(s.storage?.aurora_dir || 'Hdd1:\\Aurora')}" /></div>
          <div class="field"><label>DashLaunch launch.ini Path</label><input class="input mono xs" id="st-dl" value="${esc(s.storage?.dashlaunch_ini_path || 'Hdd1:\\launch.ini')}" /></div>
          <button class="btn primary sm" id="sy-save">Save Sync &amp; Storage Paths</button>
        </section>
        <section class="card stack">
          <div class="card-title">Transfer Defaults</div>
          <div class="field"><label>Max Concurrent Transfers</label><input class="input" type="number" id="tr-max" min="1" max="6" value="${s.transfers?.max_concurrent ?? 2}" /></div>
          <div class="field"><label>Default Overwrite Policy</label>
            <select id="tr-ow">
              <option value="ask" ${s.transfers?.default_overwrite === 'ask' ? 'selected' : ''}>Ask / Overwrite carefully</option>
              <option value="overwrite" ${s.transfers?.default_overwrite === 'overwrite' ? 'selected' : ''}>Overwrite</option>
              <option value="skip" ${s.transfers?.default_overwrite === 'skip' ? 'selected' : ''}>Skip existing</option>
            </select>
          </div>
          <div class="field"><label>Offer Aurora FTP above (MB)</label><input class="input" type="number" id="tr-thr" value="${s.transfers?.prefer_aurora_for_mb ?? 128}" /></div>
          <label class="switch small"><input type="checkbox" id="tr-ver" ${s.transfers?.verify_size ? 'checked' : ''} /> Verify file sizes after transfer</label>
          <label class="switch small"><input type="checkbox" id="tr-res" ${s.transfers?.auto_resume ? 'checked' : ''} /> Resume interrupted transfers</label>
          <div class="field"><label>Low Storage Warning (GB)</label><input class="input" type="number" id="st-lowgb" value="${s.storage?.low_space_warning_gb ?? 10}" /></div>
          <button class="btn primary sm" id="tr-save">Save Transfer Defaults</button>
        </section>
      </div>
    ` : `
      <div class="grid-2">
        <section class="card stack">
          <div class="card-title">Notification Categories</div>
          <label class="switch small"><input type="checkbox" id="nf-en" ${s.notifications?.enabled ? 'checked' : ''} /> Enable notifications</label>
          <label class="switch small"><input type="checkbox" id="nf-desk" ${s.notifications?.desktop_enabled ? 'checked' : ''} /> Native Linux desktop notifications</label>
          <div class="grid-2 small">
            ${Object.entries(s.notifications?.categories || {}).map(([k, v]) => `<label class="switch"><input type="checkbox" data-nfcat="${k}" ${v ? 'checked' : ''} /> ${esc(k.replace(/_/g, ' '))}</label>`).join('')}
          </div>
          <button class="btn primary sm" id="nf-save">Save Notification Settings</button>
        </section>
        <section class="card stack">
          <div class="card-title">Cache, Backup &amp; Application Info</div>
          <div class="small"><strong>Nexora Version:</strong> <span class="mono">${esc(setRes.version)}</span></div>
          <div class="xs muted">Updates are manual during development. Nexora does not include an auto-updater or cloud update service.</div>
          <div class="small"><strong>Data Directory:</strong> <span class="mono xs">${esc(setRes.data_dir)}</span></div>
          <div class="small"><strong>Local Cache Size:</strong> ${fmtBytes(setRes.cache_size_bytes)}</div>
          <div class="row">
            <button class="btn danger sm" id="sys-clr-cache">Clear Local Cache</button>
            <button class="btn tonal sm" id="sys-export">${icon('download')} Export Config Backup</button>
            <label class="btn tonal sm" style="cursor:pointer">${icon('upload')} Import Config<input type="file" accept=".json" id="sys-import" hidden /></label>
          </div>
          <div class="field"><label>Log Retention (days)</label><input class="input" type="number" id="lg-ret" value="${s.logging?.retention_days ?? 30}" /></div>
          <button class="btn primary sm" id="lg-ret-save">Save Log Retention</button>
        </section>
      </div>
    `}
  `;

  root.querySelectorAll('[data-st]').forEach((b) => { b.onclick = () => { setTab = b.dataset.st; renderSettings(root, ctx); }; });

  if (setTab === 'appearance') {
    const seedIn = root.querySelector('#th-seed');
    const previewSave = async (extra = {}) => {
      const payload = {
        seed_color: seedIn.value,
        mode: root.querySelector('#th-mode').value,
        variant: root.querySelector('#th-var').value,
        density: root.querySelector('#th-den').value,
        surface_style: root.querySelector('#th-surf').value,
        corner_radius: Number(root.querySelector('#th-rad').value),
        reduced_motion: root.querySelector('#th-motion').checked,
        custom_primary: null,
        custom_secondary: null,
        custom_tertiary: null,
        ...extra,
      };
      const res = await api('/api/theme', { method: 'PUT', json: payload });
      ctx.theme = res.theme;
      applyTheme(res.theme, res.palette);
    };
    root.querySelectorAll('[data-seed]').forEach((sw) => {
      sw.onclick = () => { seedIn.value = sw.dataset.seed; previewSave({ active_source: 'custom', source_skin_name: null }); };
    });
    ['#th-seed', '#th-mode', '#th-var', '#th-den', '#th-surf', '#th-rad', '#th-motion'].forEach((sel) => {
      root.querySelector(sel).onchange = () => previewSave();
    });
    root.querySelector('#th-save').onclick = async () => { await previewSave(); toast('Theme saved & synced', '', 'success'); };
    root.querySelector('#th-skin-jump').onclick = () => ctx.navigate('skins');
  } else if (setTab === 'devices') {
    root.querySelector('#gen-save').onclick = async () => {
      await api('/api/settings', {
        method: 'PUT',
        json: {
          general: {
            restrict_to_lan: root.querySelector('#gen-lan-only').checked,
            require_pairing_for_lan: root.querySelector('#gen-pair').checked,
          },
        },
      });
      toast('Access settings saved', '', 'success');
    };
    root.querySelectorAll('[data-approve]').forEach((b) => { b.onclick = async () => { await api(`/api/devices/${b.dataset.approve}/approve`, { method: 'POST' }); toast('Device approved', '', 'success'); renderSettings(root, ctx); }; });
    root.querySelectorAll('[data-deny]').forEach((b) => { b.onclick = async () => { await api(`/api/devices/${b.dataset.deny}/deny`, { method: 'POST' }); renderSettings(root, ctx); }; });
    root.querySelectorAll('[data-revoke]').forEach((b) => {
      b.onclick = async () => {
        if (!(await confirmDialog('Revoke Device', 'This browser will be logged out and must pair again.', 'Revoke'))) return;
        await api(`/api/devices/${b.dataset.revoke}/revoke`, { method: 'POST' });
        toast('Device revoked', '', 'info');
        renderSettings(root, ctx);
      };
    });
  } else if (setTab === 'sync') {
    root.querySelector('#sy-save').onclick = async () => {
      await api('/api/settings', {
        method: 'PUT',
        json: {
          sync: {
            enabled: root.querySelector('#sy-en').checked,
            on_startup: root.querySelector('#sy-start').checked,
            sync_covers: root.querySelector('#sy-cov').checked,
            sync_storage: root.querySelector('#sy-sto').checked,
            interval_sec: Math.max(30, Number(root.querySelector('#sy-int').value) || 180),
          },
          storage: {
            scan_locations: root.querySelector('#st-locs').value.split('\n').map((x) => x.trim()).filter(Boolean),
            aurora_dir: root.querySelector('#st-aur').value.trim(),
            dashlaunch_ini_path: root.querySelector('#st-dl').value.trim(),
          },
        },
      });
      toast('Saved sync & storage settings', '', 'success');
    };
    root.querySelector('#tr-save').onclick = async () => {
      await api('/api/settings', {
        method: 'PUT',
        json: {
          transfers: {
            max_concurrent: Number(root.querySelector('#tr-max').value) || 2,
            default_overwrite: root.querySelector('#tr-ow').value,
            prefer_aurora_for_mb: Number(root.querySelector('#tr-thr').value) || 128,
            verify_size: root.querySelector('#tr-ver').checked,
            auto_resume: root.querySelector('#tr-res').checked,
          },
          storage: { low_space_warning_gb: Number(root.querySelector('#st-lowgb').value) || 10 },
        },
      });
      toast('Saved transfer defaults', '', 'success');
    };
  } else {
    root.querySelector('#nf-save').onclick = async () => {
      const categories = {};
      root.querySelectorAll('[data-nfcat]').forEach((cb) => { categories[cb.dataset.nfcat] = cb.checked; });
      await api('/api/settings', {
        method: 'PUT',
        json: { notifications: { enabled: root.querySelector('#nf-en').checked, desktop_enabled: root.querySelector('#nf-desk').checked, categories } },
      });
      toast('Notification settings saved', '', 'success');
    };
    root.querySelector('#sys-clr-cache').onclick = async () => {
      const r = await api('/api/settings/cache/clear', { method: 'POST' });
      toast('Cache cleared', fmtBytes(r.freed_bytes), 'success');
      renderSettings(root, ctx);
    };
    root.querySelector('#sys-export').onclick = async () => {
      const data = await api('/api/settings/export');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
      a.download = 'nexora_config_backup.json';
      a.click();
      toast('Exported config backup', 'Credentials redacted.', 'success');
    };
    root.querySelector('#sys-import').onchange = async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      const obj = JSON.parse(await f.text());
      await api('/api/settings/import', { json: obj });
      toast('Imported config backup', '', 'success');
      renderSettings(root, ctx);
    };
    root.querySelector('#lg-ret-save').onclick = async () => {
      await api('/api/settings', { method: 'PUT', json: { logging: { retention_days: Number(root.querySelector('#lg-ret').value) || 30 } } });
      toast('Log retention updated', '', 'success');
    };
  }
}
