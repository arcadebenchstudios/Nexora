import { api, esc, fmtBytes, fmtDuration, fmtSpeed, fmtTime, toast } from '../utils.js';
import { icon } from '../icons.js';

let activeTab = 'upload'; // upload | download | history

export async function renderTransfers(root, ctx) {
  const [trfRes, setRes] = await Promise.all([
    api(`/api/transfers?status=${activeTab === 'history' ? 'history' : 'active_queue'}&direction=${activeTab === 'history' ? '' : activeTab}`),
    api('/api/settings'),
  ]);
  const s = trfRes.summary;
  const items = trfRes.items || [];
  const tcfg = setRes.settings.transfers || {};

  root.innerHTML = `
    <div class="grid-4" style="margin-bottom:16px">
      <div class="card"><div class="kpi-val">${s.active_count}</div><div class="kpi-label">Active Transfers</div></div>
      <div class="card"><div class="kpi-val">${s.queued_count} / ${s.paused_count}</div><div class="kpi-label">Queued / Paused</div></div>
      <div class="card"><div class="kpi-val">${fmtSpeed(s.total_speed_bps)}</div><div class="kpi-label">Total Speed</div></div>
      <div class="card"><div class="kpi-val">${s.overall_pct}%</div><div class="kpi-label">Overall Progress · ETA ${fmtDuration(s.eta_sec)}</div><div class="progress" style="margin-top:6px"><div style="width:${s.overall_pct}%"></div></div></div>
    </div>

    <div class="row" style="margin-bottom:12px">
      <div class="tabs" style="margin-bottom:0">
        <button class="tab ${activeTab === 'upload' ? 'active' : ''}" data-t="upload">Uploads (${s.upload_count})</button>
        <button class="tab ${activeTab === 'download' ? 'active' : ''}" data-t="download">Downloads (${s.download_count})</button>
        <button class="tab ${activeTab === 'history' ? 'active' : ''}" data-t="history">History</button>
      </div>
      <span class="spacer"></span>
      <label class="row small muted">Max Concurrent
        <select id="trf-conc" style="width:72px">
          ${[1, 2, 3, 4, 5, 6].map((n) => `<option value="${n}" ${Number(tcfg.max_concurrent) === n ? 'selected' : ''}>${n}</option>`).join('')}
        </select>
      </label>
      ${activeTab === 'history' ? `<button class="btn sm danger" id="trf-clear">${icon('trash')} Clear History</button>` : ''}
      <button class="btn sm tonal" id="trf-refresh">${icon('refresh')}</button>
    </div>

    <section class="card table-wrap">
      ${!items.length ? `<div class="empty-state small">No transfers in ${esc(activeTab)}.</div>` : `
        <table class="nx-table">
          <thead><tr><th>File</th><th>Direction / Source</th><th>Method</th><th>Progress</th><th>Speed / ETA</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            ${items.map((t) => `
              <tr>
                <td>
                  <strong>${esc(t.filename)}</strong>
                  <div class="xs mono muted" style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t.dest_path)}</div>
                  ${t.error_message ? `<div class="xs" style="color:var(--md-error)">${esc(t.error_message)}</div>` : ''}
                </td>
                <td class="xs">${esc(t.direction)}<div class="muted">${esc(t.source_module)}</div></td>
                <td><span class="pill ${t.method === 'aurora_ftp' ? 'primary' : 'info'}">${esc(t.method.toUpperCase())}</span>${t.verified ? ' <span class="pill ok">✓</span>' : ''}</td>
                <td style="min-width:140px">
                  <div class="progress ${t.status === 'failed' ? 'err' : (t.status === 'completed' ? 'ok' : '')}"><div style="width:${t.progress_pct}%"></div></div>
                  <div class="xs muted">${fmtBytes(t.transferred_bytes)} / ${fmtBytes(t.total_bytes)} (${t.progress_pct}%)</div>
                </td>
                <td class="xs">${t.status === 'active' ? `${fmtSpeed(t.speed_bps)} · ${fmtDuration(t.eta_sec)}` : fmtTime(t.completed_at || t.updated_at)}</td>
                <td><span class="pill ${t.status === 'completed' ? 'ok' : (t.status === 'failed' ? 'err' : (t.status === 'active' ? 'primary' : 'warn'))}">${esc(t.status)}</span></td>
                <td>
                  <div class="row" style="gap:4px">
                    ${['active', 'queued'].includes(t.status) ? `<button class="btn sm tonal" data-pause="${t.id}">${icon('pause')}</button>` : ''}
                    ${['paused', 'failed'].includes(t.status) ? `<button class="btn sm primary" data-resume="${t.id}">${icon('play')}</button>` : ''}
                    ${['active', 'queued', 'paused'].includes(t.status) ? `<button class="btn sm danger" data-cancel="${t.id}">${icon('x')}</button>` : ''}
                  </div>
                </td>
              </tr>`).join('')}
          </tbody>
        </table>`}
    </section>
  `;

  root.querySelectorAll('[data-t]').forEach((b) => { b.onclick = () => { activeTab = b.dataset.t; renderTransfers(root, ctx); }; });
  root.querySelector('#trf-refresh').onclick = () => renderTransfers(root, ctx);
  root.querySelector('#trf-conc').onchange = async (e) => {
    await api('/api/settings', { method: 'PUT', json: { transfers: { max_concurrent: Number(e.target.value) } } });
    toast('Concurrency updated', `Max simultaneous transfers: ${e.target.value}`, 'success');
  };
  const clr = root.querySelector('#trf-clear');
  if (clr) {
    clr.onclick = async () => {
      await api('/api/transfers/clear-history', { method: 'POST' });
      renderTransfers(root, ctx);
    };
  }
  root.querySelectorAll('[data-pause]').forEach((b) => { b.onclick = async () => { await api(`/api/transfers/${b.dataset.pause}/pause`, { method: 'POST' }); renderTransfers(root, ctx); }; });
  root.querySelectorAll('[data-resume]').forEach((b) => { b.onclick = async () => { await api(`/api/transfers/${b.dataset.resume}/resume`, { method: 'POST' }); renderTransfers(root, ctx); }; });
  root.querySelectorAll('[data-cancel]').forEach((b) => { b.onclick = async () => { await api(`/api/transfers/${b.dataset.cancel}/cancel`, { method: 'POST' }); renderTransfers(root, ctx); }; });
}
