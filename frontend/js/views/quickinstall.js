import { api, esc, fmtBytes, fmtTime, isNativeLinux, openModal, pickLocalFolder, toast } from '../utils.js';
import { icon } from '../icons.js';

export async function renderQuickinstall(root, ctx) {
  const data = await api('/api/quickinstall/status');
  const st = data.status;
  const cfg = data.settings;
  const jobs = data.jobs || [];
  const isMobile = ctx.session.device_type === 'android' || ctx.session.device_type === 'ios' || window.innerWidth < 760;

  root.innerHTML = `
    <div class="grid-2" style="margin-bottom:16px">
      <section class="card">
        <div class="card-header">
          <div class="card-title">Linux Quickinstall (Full Games &amp; ZIP Watcher)</div>
          <span class="pill ${st.enabled ? 'ok' : 'warn'}">${st.enabled ? 'Watching' : 'Paused'}</span>
        </div>
        <div class="stack small">
          <div class="row"><span class="muted">Watch folder</span><span class="spacer"></span><span class="mono xs" style="word-break:break-all">${esc(st.watch_dir)}</span></div>
          <div class="row"><span class="muted">Free host disk</span><span class="spacer"></span><strong>${st.free_disk_mb} MB</strong> (safety margin: ${cfg.min_free_disk_mb} MB)</div>
          <div class="row"><span class="muted">Target</span><span class="spacer"></span><span class="mono">${esc(cfg.target_storage)}\\${esc(cfg.target_games_dir)}</span></div>
          ${isMobile ? `<div class="pill warn" style="white-space:normal">Mobile browsers cannot monitor local Linux folders or extract huge game archives. Use the small-file uploader on the right for plugins and standalone .xex apps, or drop ZIPs into the Linux watch folder directly.</div>` : `
            <div class="row" style="margin-top:4px">
              ${isNativeLinux() ? `<button class="btn tonal sm" id="qi-pick-dir">${icon('folder')} Choose Watch Folder</button>` : ''}
              <label class="btn primary sm" style="cursor:pointer">${icon('upload')} Queue Game Archive<input type="file" accept=".zip,.rar,.7z" id="qi-zip-input" hidden /></label>
              <button class="btn tonal sm" id="qi-toggle">${st.enabled ? 'Pause Watcher' : 'Resume Watcher'}</button>
            </div>
          `}
        </div>
      </section>

      <section class="card">
        <div class="card-header">
          <div class="card-title">Android / Quick Small-File Install</div>
          <span class="pill info">Plugins &amp; .xex</span>
        </div>
        <p class="xs muted" style="margin-top:0">Install DashLaunch plugins (<code>Hdd1:\Plugins</code>) or small standalone <code>.xex</code> apps (<code>Hdd1:\Apps</code>) from any device (max 64 MB).</p>
        <div class="stack">
          <select id="qi-xex-kind">
            <option value="plugin">DashLaunch Plugin → Hdd1:\Plugins</option>
            <option value="standalone_xex">Standalone Homebrew App → Hdd1:\Apps</option>
          </select>
          <label class="btn primary" style="cursor:pointer">${icon('upload')} Select &amp; Install .xex<input type="file" accept=".xex" id="qi-xex-input" hidden /></label>
        </div>
      </section>
    </div>

    <section class="card" style="margin-bottom:16px">
      <div class="card-header">
        <div class="card-title">Automation Safeguards</div>
      </div>
      <div class="grid-4" style="gap:10px">
        <label class="switch small"><input type="checkbox" id="qi-overwrite" ${cfg.overwrite_existing ? 'checked' : ''} /> Overwrite existing games</label>
        <label class="switch small"><input type="checkbox" id="qi-del-zip" ${cfg.delete_zip_after_extract ? 'checked' : ''} /> Delete ZIP after verified extract</label>
        <label class="switch small"><input type="checkbox" id="qi-del-ext" ${cfg.delete_extracted_after_transfer ? 'checked' : ''} /> Delete extracted after verified transfer</label>
        <label class="switch small"><input type="checkbox" id="qi-cover" ${cfg.auto_apply_cover ? 'checked' : ''} /> Auto-apply cover/capa</label>
      </div>
      <div class="row" style="margin-top:12px">
        <div class="field" style="width:150px"><label>Target Drive</label><input class="input" id="qi-drive" value="${esc(cfg.target_storage)}" /></div>
        <div class="field" style="width:170px"><label>Games Folder</label><input class="input" id="qi-folder" value="${esc(cfg.target_games_dir)}" /></div>
        <div class="field" style="width:150px"><label>Min Free Disk (MB)</label><input class="input" type="number" id="qi-min-disk" value="${cfg.min_free_disk_mb}" /></div>
        <div class="field" style="width:140px"><label>FTP Method</label>
          <select id="qi-method">
            <option value="auto" ${cfg.preferred_method === 'auto' ? 'selected' : ''}>Auto</option>
            <option value="ftpdll" ${cfg.preferred_method === 'ftpdll' ? 'selected' : ''}>FTPDLL</option>
            <option value="aurora_ftp" ${cfg.preferred_method === 'aurora_ftp' ? 'selected' : ''}>Aurora FTP</option>
          </select>
        </div>
        <button class="btn primary sm" id="qi-save-cfg" style="align-self:flex-end">Save Safeguards</button>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <div class="card-title">Quickinstall Jobs (${jobs.length})</div>
        <button class="btn sm tonal" id="qi-refresh">${icon('refresh')} Refresh</button>
      </div>
      ${!jobs.length ? '<div class="empty-state small">Drop a valid Xbox 360 game <code>.zip</code>, <code>.rar</code>, or <code>.7z</code> into the watch folder or upload one above.</div>' : `
      <div class="table-wrap">
        <table class="nx-table">
          <thead><tr><th>Item</th><th>Type / Origin</th><th>Status</th><th>Progress</th><th>Cover</th><th>Method</th><th>Actions</th></tr></thead>
          <tbody>
            ${jobs.map((j) => `
              <tr>
                <td><strong>${esc(j.game_name || j.filename)}</strong><div class="xs muted">${esc(j.stage_message || j.error_message)}</div></td>
                <td class="xs">${esc(j.job_type)}<div class="muted">${esc(j.origin)}</div></td>
                <td><span class="pill ${j.status === 'completed' ? 'ok' : (j.status === 'failed' ? 'err' : (j.status === 'awaiting_password' ? 'warn' : 'primary'))}">${esc(j.status === 'awaiting_password' ? 'needs password' : j.status)}</span></td>
                <td style="min-width:110px"><div class="progress ${j.status === 'failed' ? 'err' : (j.status === 'completed' ? 'ok' : '')}"><div style="width:${j.progress_pct}%"></div></div><div class="xs muted">${j.progress_pct}%</div></td>
                <td class="xs">${j.cover_applied ? 'Applied' : (j.cover_found ? (j.cover_valid ? 'Valid' : 'Invalid') : 'None')}</td>
                <td class="xs">${esc(j.transfer_method || '—')}</td>
                <td>
                  <div class="row" style="gap:4px">
                    <button class="btn sm tonal" data-logs="${j.id}">Logs</button>
                    ${j.status === 'awaiting_password' ? `<button class="btn sm primary" data-password="${j.id}">Enter Password</button>` : ''}
                    ${j.title_id && (j.cover_found || j.cover_applied) ? `<button class="btn sm tonal" data-resend-cover="${j.id}" title="Re-upload saved cover to Aurora">Resend Cover</button>` : ''}
                    ${j.status === 'failed' ? `<button class="btn sm primary" data-retry="${j.id}">Retry</button>` : ''}
                    ${j.staging_dir && !j.extracted_deleted ? `<button class="btn sm danger" data-clean="${j.id}">Clean</button>` : ''}
                  </div>
                </td>
              </tr>`).join('')}
          </tbody>
        </table>
      </div>`}
    </section>
  `;

  root.querySelector('#qi-refresh').onclick = () => renderQuickinstall(root, ctx);
  const toggleBtn = root.querySelector('#qi-toggle');
  if (toggleBtn) {
    toggleBtn.onclick = async () => {
      await api('/api/settings', { method: 'PUT', json: { quickinstall: { enabled: !st.enabled } } });
      renderQuickinstall(root, ctx);
    };
  }
  const pickBtn = root.querySelector('#qi-pick-dir');
  if (pickBtn) {
    pickBtn.onclick = async () => {
      const folder = await pickLocalFolder('Select Quickinstall Watch Folder');
      if (folder) {
        await api('/api/settings', { method: 'PUT', json: { quickinstall: { watch_dir: folder } } });
        toast('Watch folder updated', folder, 'success');
        renderQuickinstall(root, ctx);
      }
    };
  }
  const zipIn = root.querySelector('#qi-zip-input');
  if (zipIn) {
    zipIn.onchange = async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      const fd = new FormData();
      fd.append('file', f);
      try {
        await api('/api/quickinstall/upload-zip', { method: 'POST', body: fd });
        toast('Archive queued', f.name, 'success');
        renderQuickinstall(root, ctx);
      } catch (err) {
        toast('Upload failed', err.message, 'error');
      }
    };
  }
  root.querySelector('#qi-xex-input').onchange = async (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const fd = new FormData();
    fd.append('kind', root.querySelector('#qi-xex-kind').value);
    fd.append('file', f);
    try {
      const res = await api('/api/quickinstall/upload-xex', { method: 'POST', body: fd });
      toast('XEX Installed', res.job.target_path, 'success');
      renderQuickinstall(root, ctx);
    } catch (err) {
      toast('XEX install failed', err.message, 'error');
    }
  };
  root.querySelector('#qi-save-cfg').onclick = async () => {
    await api('/api/settings', {
      method: 'PUT',
      json: {
        quickinstall: {
          overwrite_existing: root.querySelector('#qi-overwrite').checked,
          delete_zip_after_extract: root.querySelector('#qi-del-zip').checked,
          delete_extracted_after_transfer: root.querySelector('#qi-del-ext').checked,
          auto_apply_cover: root.querySelector('#qi-cover').checked,
          target_storage: root.querySelector('#qi-drive').value.trim(),
          target_games_dir: root.querySelector('#qi-folder').value.trim(),
          min_free_disk_mb: Number(root.querySelector('#qi-min-disk').value) || 2048,
          preferred_method: root.querySelector('#qi-method').value,
        },
      },
    });
    toast('Quickinstall safeguards saved', '', 'success');
    renderQuickinstall(root, ctx);
  };
  root.querySelectorAll('[data-password]').forEach((b) => {
    b.onclick = () => {
      const job = jobs.find((x) => x.id === b.dataset.password);
      if (!job) return;
      openModal(`Password Required — ${job.filename}`, `
        <p class="xs muted" style="margin-top:0">This archive is encrypted. The password is kept in memory only for extraction and is never saved to disk or logs.</p>
        <div class="field">
          <label>Archive Password</label>
          <input class="input" type="password" id="qi-pw-input" placeholder="Enter password…" autocomplete="off" />
        </div>
        <div class="row" style="justify-content:flex-end;margin-top:14px">
          <button class="btn tonal" id="qi-pw-cancel">Cancel</button>
          <button class="btn primary" id="qi-pw-submit">Unlock &amp; Continue</button>
        </div>
      `, {
        onMount: (m) => {
          const input = m.querySelector('#qi-pw-input');
          const submit = m.querySelector('#qi-pw-submit');
          input.focus();
          const send = async () => {
            const pw = input.value;
            if (!pw) { toast('Enter a password', '', 'warning'); return; }
            submit.disabled = true;
            try {
              await api(`/api/quickinstall/jobs/${job.id}/password`, { json: { password: pw } });
              document.getElementById('nx-modal-close').click();
              toast('Password submitted', 'Resuming extraction…', 'info');
              renderQuickinstall(root, ctx);
            } catch (err) {
              submit.disabled = false;
              toast('Failed to submit password', err.message, 'error');
            }
          };
          submit.onclick = send;
          input.onkeydown = (ev) => { if (ev.key === 'Enter') send(); };
          m.querySelector('#qi-pw-cancel').onclick = () => document.getElementById('nx-modal-close').click();
        },
      });
    };
  });
  root.querySelectorAll('[data-resend-cover]').forEach((b) => {
    b.onclick = async () => {
      try {
        b.disabled = true;
        const res = await api(`/api/quickinstall/jobs/${b.dataset.resendCover}/resend-cover`, { method: 'POST' });
        toast('Cover resent', res.remote_path, 'success');
        renderQuickinstall(root, ctx);
      } catch (err) {
        b.disabled = false;
        toast('Resend cover failed', err.message, 'error');
      }
    };
  });
  root.querySelectorAll('[data-retry]').forEach((b) => {
    b.onclick = async () => {
      await api(`/api/quickinstall/jobs/${b.dataset.retry}/retry`, { method: 'POST' });
      toast('Retry started', '', 'info');
      renderQuickinstall(root, ctx);
    };
  });
  root.querySelectorAll('[data-clean]').forEach((b) => {
    b.onclick = async () => {
      await api(`/api/quickinstall/jobs/${b.dataset.clean}/staging`, { method: 'DELETE' });
      toast('Staging folder cleaned', '', 'success');
      renderQuickinstall(root, ctx);
    };
  });
  root.querySelectorAll('[data-logs]').forEach((b) => {
    b.onclick = () => {
      const job = jobs.find((x) => x.id === b.dataset.logs);
      if (!job) return;
      openModal(`Job Logs — ${job.filename}`, `
        <div class="xs muted" style="margin-bottom:8px">Source: ${esc(job.source_path)} · Target: ${esc(job.target_path || '—')}</div>
        <pre class="diff-box">${esc((job.logs || []).map((l) => `[${fmtTime(l.ts)}] ${l.msg}`).join('\n') || 'No logs recorded.')}</pre>
      `, { wide: true });
    };
  });
}
