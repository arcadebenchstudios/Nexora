import { api, esc, fmtTime, toast } from '../utils.js';
import { icon } from '../icons.js';

let activeTab = 'troubleshoot'; // troubleshoot | logs | notifications
let logCat = 'all';
let logLvl = 'all';
let logSearch = '';

export async function renderLogs(root, ctx) {
  let contentHtml = '';
  if (activeTab === 'troubleshoot') {
    const tr = await api('/api/troubleshoot');
    contentHtml = `
      <div class="row" style="margin-bottom:12px">
        <span class="pill ${tr.healthy ? 'ok' : 'err'}">${tr.healthy ? 'No critical errors detected' : `${tr.error_count} error(s), ${tr.warning_count} warning(s)`}</span>
        <span class="spacer"></span>
        <button class="btn primary sm" id="tb-run">${icon('refresh')} Re-run Diagnostics</button>
      </div>
      <div class="stack">
        ${(tr.findings || []).map((f) => `
          <section class="card" style="border-left:4px solid var(--md-${f.severity === 'error' ? 'error' : (f.severity === 'warning' ? 'warning' : 'info')})">
            <div class="row" style="margin-bottom:6px">
              <span class="pill ${f.severity === 'error' ? 'err' : (f.severity === 'warning' ? 'warn' : 'info')}">${esc(f.severity)}</span>
              <span class="pill">${esc(f.certainty)}</span>
              <strong>${esc(f.title)}</strong>
              <span class="spacer"></span>
              <button class="btn sm tonal" data-jump="${esc(f.target_view)}">Open Workspace</button>
            </div>
            <div class="small muted">${esc(f.detail)}</div>
            <ul class="xs" style="margin:8px 0 0 18px;padding:0">
              ${f.actions.map((a) => `<li>${esc(a)}</li>`).join('')}
            </ul>
          </section>`).join('') || '<div class="card empty-state">All diagnostic checks passed cleanly.</div>'}
      </div>`;
  } else if (activeTab === 'logs') {
    const res = await api(`/api/logs?category=${logCat}&level=${logLvl}&search=${encodeURIComponent(logSearch)}&limit=250`);
    const items = res.items || [];
    contentHtml = `
      <div class="card" style="margin-bottom:12px;padding:12px">
        <div class="row">
          <select id="lg-cat" style="width:140px">
            ${['all', 'activity', 'transfer', 'connection', 'sync', 'quickinstall', 'repository', 'dashlaunch', 'system'].map((c) => `<option value="${c}" ${logCat === c ? 'selected' : ''}>${c}</option>`).join('')}
          </select>
          <select id="lg-lvl" style="width:110px">
            ${['all', 'INFO', 'WARNING', 'ERROR', 'DEBUG'].map((l) => `<option value="${l}" ${logLvl === l ? 'selected' : ''}>${l}</option>`).join('')}
          </select>
          <input class="input" id="lg-q" placeholder="Search logs…" value="${esc(logSearch)}" style="max-width:240px" />
          <span class="spacer"></span>
          <button class="btn tonal sm" id="lg-prune">Prune Old</button>
          <button class="btn primary sm" id="lg-export">${icon('download')} Export Redacted Report</button>
        </div>
      </div>
      <section class="card table-wrap">
        <table class="nx-table">
          <thead><tr><th>Time</th><th>Category</th><th>Level</th><th>Message</th></tr></thead>
          <tbody>
            ${items.map((l) => `
              <tr>
                <td class="xs muted" style="white-space:nowrap">${fmtTime(l.created_at)}</td>
                <td><span class="pill">${esc(l.category)}</span></td>
                <td><span class="pill ${l.level === 'ERROR' ? 'err' : (l.level === 'WARNING' ? 'warn' : 'info')}">${esc(l.level)}</span></td>
                <td class="xs mono" style="word-break:break-word">${esc(l.message)}</td>
              </tr>`).join('') || '<tr><td colspan="4" class="empty-state small">No logs match filters.</td></tr>'}
          </tbody>
        </table>
      </section>`;
  } else {
    const res = await api('/api/notifications?limit=100');
    const items = res.items || [];
    contentHtml = `
      <div class="row" style="margin-bottom:12px">
        <span class="pill primary">${res.unread_count} unread</span>
        <span class="spacer"></span>
        ${'Notification' in window ? `<button class="btn tonal sm" id="ntf-perm">Browser Notification Permission (${Notification.permission})</button>` : ''}
        <button class="btn primary sm" id="ntf-read-all">Mark All Read</button>
      </div>
      <div class="stack">
        ${items.map((n) => `
          <section class="card" style="cursor:pointer;border-left:4px solid var(--md-${n.level === 'error' ? 'error' : (n.level === 'success' ? 'success' : (n.level === 'warning' ? 'warning' : 'primary'))});opacity:${n.is_read ? 0.72 : 1}" data-ntf-go="${esc(n.target_view)}">
            <div class="row"><strong>${esc(n.title)}</strong><span class="pill">${esc(n.category)}</span><span class="spacer"></span><span class="xs muted">${fmtTime(n.created_at)}</span></div>
            <div class="small muted" style="margin-top:4px">${esc(n.message)}</div>
          </section>`).join('') || '<div class="card empty-state small">No notifications yet.</div>'}
      </div>`;
  }

  root.innerHTML = `
    <div class="tabs">
      <button class="tab ${activeTab === 'troubleshoot' ? 'active' : ''}" data-lt="troubleshoot">Troubleshooting Assistant</button>
      <button class="tab ${activeTab === 'logs' ? 'active' : ''}" data-lt="logs">Logs &amp; Diagnostics</button>
      <button class="tab ${activeTab === 'notifications' ? 'active' : ''}" data-lt="notifications">Notifications</button>
    </div>
    ${contentHtml}
  `;

  root.querySelectorAll('[data-lt]').forEach((b) => { b.onclick = () => { activeTab = b.dataset.lt; renderLogs(root, ctx); }; });
  root.querySelectorAll('[data-jump]').forEach((b) => { b.onclick = () => ctx.navigate(b.dataset.jump); });
  root.querySelectorAll('[data-ntf-go]').forEach((b) => { b.onclick = () => ctx.navigate(b.dataset.ntfGo); });
  const tbRun = root.querySelector('#tb-run');
  if (tbRun) tbRun.onclick = () => renderLogs(root, ctx);
  const lgCat = root.querySelector('#lg-cat');
  if (lgCat) {
    lgCat.onchange = (e) => { logCat = e.target.value; renderLogs(root, ctx); };
    root.querySelector('#lg-lvl').onchange = (e) => { logLvl = e.target.value; renderLogs(root, ctx); };
    root.querySelector('#lg-q').onchange = (e) => { logSearch = e.target.value; renderLogs(root, ctx); };
    root.querySelector('#lg-prune').onclick = async () => {
      const r = await api('/api/logs/prune', { method: 'POST' });
      toast('Logs pruned', `${r.deleted} old entries removed`, 'success');
      renderLogs(root, ctx);
    };
    root.querySelector('#lg-export').onclick = async () => {
      const resp = await fetch('/api/diagnostics/export', { method: 'POST', credentials: 'include' });
      const blob = await resp.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'nexora_diagnostics_redacted.json';
      a.click();
      toast('Exported diagnostic report', 'Passwords and tokens redacted.', 'success');
    };
  }
  const ntfRead = root.querySelector('#ntf-read-all');
  if (ntfRead) {
    ntfRead.onclick = async () => {
      await api('/api/notifications/read', { json: {} });
      ctx.refreshChrome();
      renderLogs(root, ctx);
    };
  }
  const ntfPerm = root.querySelector('#ntf-perm');
  if (ntfPerm) {
    ntfPerm.onclick = async () => {
      await Notification.requestPermission();
      renderLogs(root, ctx);
    };
  }
}

export function setLogsTab(tab) {
  activeTab = tab;
}
