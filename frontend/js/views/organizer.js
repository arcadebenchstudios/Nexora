import { api, confirmDialog, esc, fmtTime, toast } from '../utils.js';
import { icon } from '../icons.js';

let previewData = null;
let orgScope = 'local';
let orgDir = '';
let orgRule = 'by_extension';

export async function renderOrganizer(root, ctx) {
  const meta = await api('/api/organizer/presets');
  const presets = meta.presets || [];
  const history = meta.history || [];
  if (!orgDir) {
    const st = await api('/api/settings');
    orgDir = st.settings.quickinstall?.watch_dir || '';
  }

  root.innerHTML = `
    <section class="card" style="margin-bottom:16px">
      <div class="card-title" style="margin-bottom:10px">Folder Organizer (Preview First — Safe Moves)</div>
      <div class="row">
        <div class="field" style="width:150px"><label>Scope</label>
          <select id="org-scope">
            <option value="local" ${orgScope === 'local' ? 'selected' : ''}>Linux Local Folder</option>
            <option value="console" ${orgScope === 'console' ? 'selected' : ''}>Console FTP Folder</option>
          </select>
        </div>
        <div class="field" style="flex:1;min-width:220px"><label>Target Directory</label><input class="input mono xs" id="org-dir" value="${esc(orgDir)}" /></div>
        <div class="field" style="min-width:260px"><label>Organization Rule</label>
          <select id="org-rule">${presets.map((p) => `<option value="${p.id}" ${orgRule === p.id ? 'selected' : ''}>${esc(p.label)}</option>`).join('')}</select>
        </div>
        <button class="btn primary sm" id="org-preview" style="align-self:flex-end">${icon('eye')} Dry-Run Preview</button>
      </div>
    </section>

    ${previewData ? `
      <section class="card" style="margin-bottom:16px">
        <div class="row" style="margin-bottom:10px">
          <div class="card-title">Proposed Changes (${previewData.count})</div>
          <span class="spacer"></span>
          ${previewData.count ? `<button class="btn primary sm" id="org-exec">${icon('check')} Apply ${previewData.count} Move(s)</button>` : ''}
        </div>
        ${!previewData.count ? '<div class="empty-state small">No files or folders match this rule right now.</div>' : `
          <div class="table-wrap">
            <table class="nx-table">
              <thead><tr><th>Action</th><th>Source</th><th>Destination</th><th>Reason</th></tr></thead>
              <tbody>
                ${previewData.operations.map((o) => `
                  <tr><td><span class="pill info">${esc(o.action)}</span></td><td class="mono xs">${esc(o.source)}</td><td class="mono xs">${esc(o.dest)}</td><td class="xs muted">${esc(o.reason)}</td></tr>`).join('')}
              </tbody>
            </table>
          </div>`}
      </section>` : ''}

    <section class="card table-wrap">
      <div class="card-title" style="margin-bottom:10px">Recent Batches &amp; Undo History</div>
      ${!history.length ? '<div class="empty-state small">No organization batches run yet.</div>' : `
        <table class="nx-table">
          <thead><tr><th>Date</th><th>Scope</th><th>Rule</th><th>Moves</th><th>Action</th></tr></thead>
          <tbody>
            ${history.map((h) => `
              <tr>
                <td class="xs">${fmtTime(h.created_at)}</td>
                <td><span class="pill">${esc(h.scope)}</span></td>
                <td class="xs">${esc(h.rule_name)}</td>
                <td>${h.operations.length}</td>
                <td>${h.undone ? '<span class="muted xs">Undone</span>' : `<button class="btn sm tonal" data-undo="${h.id}">Undo</button>`}</td>
              </tr>`).join('')}
          </tbody>
        </table>`}
    </section>
  `;

  root.querySelector('#org-scope').onchange = (e) => {
    orgScope = e.target.value;
    orgDir = orgScope === 'console' ? 'Hdd1:\\Games' : '';
    previewData = null;
    renderOrganizer(root, ctx);
  };
  root.querySelector('#org-preview').onclick = async () => {
    orgDir = root.querySelector('#org-dir').value.trim();
    orgRule = root.querySelector('#org-rule').value;
    try {
      previewData = await api('/api/organizer/preview', { json: { scope: orgScope, target_dir: orgDir, rule: orgRule } });
      renderOrganizer(root, ctx);
    } catch (e) { toast('Preview failed', e.message, 'error'); }
  };
  const execBtn = root.querySelector('#org-exec');
  if (execBtn) {
    execBtn.onclick = async () => {
      if (!(await confirmDialog('Apply Organization Plan', `Move ${previewData.count} item(s) according to the preview?`, 'Apply', false))) return;
      const res = await api('/api/organizer/execute', { json: { ...previewData, confirmed: true } });
      toast('Organized', `${res.executed.length} move(s) completed, ${res.errors.length} error(s)`, res.errors.length ? 'warning' : 'success');
      previewData = null;
      renderOrganizer(root, ctx);
    };
  }
  root.querySelectorAll('[data-undo]').forEach((b) => {
    b.onclick = async () => {
      const res = await api(`/api/organizer/undo/${b.dataset.undo}`, { method: 'POST' });
      toast('Batch undone', `${res.reverted} item(s) restored`, 'success');
      renderOrganizer(root, ctx);
    };
  });
}
