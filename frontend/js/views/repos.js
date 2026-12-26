import { api, confirmDialog, esc, fmtBytes, openModal, toast } from '../utils.js';
import { icon } from '../icons.js';

let categoryFilter = 'all';
let searchQ = '';

export async function renderRepos(root, ctx) {
  const [repoRes, itemRes] = await Promise.all([
    api('/api/repositories'),
    api(`/api/repositories/items?category=${categoryFilter}&search=${encodeURIComponent(searchQ)}`),
  ]);
  const repos = repoRes.repositories || [];
  const items = itemRes.items || [];

  root.innerHTML = `
    <div class="row" style="margin-bottom:14px">
      <input class="input" id="rp-search" placeholder="Search homebrew, plugins, apps, utilities…" value="${esc(searchQ)}" style="max-width:300px" />
      <select id="rp-cat" style="width:150px">
        <option value="all" ${categoryFilter === 'all' ? 'selected' : ''}>All categories</option>
        <option value="homebrew" ${categoryFilter === 'homebrew' ? 'selected' : ''}>Homebrew</option>
        <option value="app" ${categoryFilter === 'app' ? 'selected' : ''}>Apps</option>
        <option value="plugin" ${categoryFilter === 'plugin' ? 'selected' : ''}>Plugins</option>
        <option value="skin" ${categoryFilter === 'skin' ? 'selected' : ''}>Skins</option>
        <option value="utility" ${categoryFilter === 'utility' ? 'selected' : ''}>Utilities</option>
      </select>
      <span class="spacer"></span>
      <button class="btn primary sm" id="rp-add">${icon('plus')} Add Custom Repo</button>
    </div>

    <div class="grid-3" style="margin-bottom:18px">
      ${items.map((it) => `
        <section class="card" style="display:flex;flex-direction:column;gap:8px">
          <div class="row">
            <span class="pill primary">${esc(it.category)}</span>
            <span class="pill ${it.availability === 'direct' ? 'ok' : ''}">${it.availability === 'direct' ? 'Direct Download' : 'Reference / External'}</span>
          </div>
          <div style="font-weight:700;font-size:15px">${esc(it.name)}</div>
          <div class="xs muted">by ${esc(it.author || 'Community')} · v${esc(it.version || '—')} · ${esc(it.repo_name)}</div>
          <p class="xs muted" style="margin:0;flex:1">${esc(it.description)}</p>
          ${it.availability === 'direct' && it.security_warnings?.length ? `<div class="xs" style="color:var(--md-warning)">⚠ ${esc(it.security_warnings[0])}</div>` : ''}
          <div class="row" style="margin-top:4px">
            ${it.availability === 'direct' ? `<button class="btn primary sm" data-dl-item="${it.id}">${icon('download')} Download</button>` : ''}
            ${it.info_url ? `<a class="btn tonal sm" href="${esc(it.info_url)}" target="_blank" rel="noopener">Project Page</a>` : ''}
          </div>
        </section>`).join('') || '<div class="card empty-state small">No matching catalog entries.</div>'}
    </div>

    <section class="card">
      <div class="card-title" style="margin-bottom:10px">Configured Repositories (${repos.length})</div>
      <p class="xs muted" style="margin-top:0">Custom repositories should serve a JSON array (or <code>{"items": [...]}</code>) containing <code>name, category, version, author, description, download_url, sha256</code>. Built-in entries never fabricate fake binary URLs.</p>
      <div class="table-wrap">
        <table class="nx-table">
          <thead><tr><th>Name</th><th>Type</th><th>Items</th><th>Enabled</th><th>Actions</th></tr></thead>
          <tbody>
            ${repos.map((r) => `
              <tr>
                <td><strong>${esc(r.name)}</strong><div class="xs mono muted">${esc(r.url || 'Built-in curated reference catalog')}</div>${r.last_error ? `<div class="xs" style="color:var(--md-error)">${esc(r.last_error)}</div>` : ''}</td>
                <td><span class="pill ${r.trusted ? 'ok' : 'warn'}">${esc(r.repo_type)}${r.trusted ? ' · trusted' : ' · untrusted'}</span></td>
                <td>${r.item_count}</td>
                <td><input type="checkbox" data-tog-repo="${r.id}" ${r.enabled ? 'checked' : ''} /></td>
                <td>
                  <div class="row" style="gap:6px">
                    <button class="btn sm tonal" data-ref-repo="${r.id}">${icon('refresh')}</button>
                    ${r.repo_type !== 'builtin' ? `<button class="btn sm danger" data-del-repo="${r.id}">${icon('trash')}</button>` : ''}
                  </div>
                </td>
              </tr>`).join('')}
          </tbody>
        </table>
      </div>
    </section>
  `;

  root.querySelector('#rp-search').onchange = (e) => { searchQ = e.target.value; renderRepos(root, ctx); };
  root.querySelector('#rp-cat').onchange = (e) => { categoryFilter = e.target.value; renderRepos(root, ctx); };
  root.querySelector('#rp-add').onclick = () => openModal('Add Custom JSON Repository', `
    <div class="stack">
      <div class="field"><label>Repository Name</label><input class="input" id="nr-name" placeholder="My Xbox 360 Repo" /></div>
      <div class="field"><label>JSON Index URL</label><input class="input" id="nr-url" placeholder="https://example.com/nexora-repo.json" /></div>
      <div class="field"><label>Description</label><input class="input" id="nr-desc" /></div>
      <label class="switch small"><input type="checkbox" id="nr-trust" /> Mark this source as trusted</label>
      <div class="row" style="justify-content:flex-end"><button class="btn primary" id="nr-ok">Add Repository</button></div>
    </div>`, {
    onMount: (m) => {
      m.querySelector('#nr-ok').onclick = async () => {
        try {
          await api('/api/repositories', {
            json: {
              name: m.querySelector('#nr-name').value.trim(),
              url: m.querySelector('#nr-url').value.trim(),
              description: m.querySelector('#nr-desc').value.trim(),
              trusted: m.querySelector('#nr-trust').checked,
            },
          });
          toast('Repository added', '', 'success');
          document.getElementById('nx-modal-close').click();
          renderRepos(root, ctx);
        } catch (err) { toast('Add failed', err.message, 'error'); }
      };
    },
  });

  root.querySelectorAll('[data-tog-repo]').forEach((cb) => {
    cb.onchange = async () => {
      await api(`/api/repositories/${cb.dataset.togRepo}/toggle`, { method: 'PUT', json: { enabled: cb.checked } });
      renderRepos(root, ctx);
    };
  });
  root.querySelectorAll('[data-ref-repo]').forEach((b) => {
    b.onclick = async () => {
      try {
        const res = await api(`/api/repositories/${b.dataset.refRepo}/refresh`, { method: 'POST' });
        toast('Repository refreshed', `${res.item_count} item(s)`, 'success');
        renderRepos(root, ctx);
      } catch (err) { toast('Refresh failed', err.message, 'error'); }
    };
  });
  root.querySelectorAll('[data-del-repo]').forEach((b) => {
    b.onclick = async () => {
      if (!(await confirmDialog('Remove Repository', 'Delete this custom repository from Nexora?', 'Remove'))) return;
      await api(`/api/repositories/${b.dataset.delRepo}`, { method: 'DELETE' });
      renderRepos(root, ctx);
    };
  });
  root.querySelectorAll('[data-dl-item]').forEach((b) => {
    b.onclick = async () => {
      try {
        let res = await api(`/api/repositories/items/${b.dataset.dlItem}/download`, { json: { acknowledge_warnings: false } });
        if (res.requires_confirmation) {
          const ok = await confirmDialog(
            'Download Warning',
            `Source: ${res.source_url}\n\nWarnings:\n• ${res.warnings.join('\n• ')}\n\nContinue downloading? Nexora never auto-executes downloaded files.`,
            'Download Anyway',
            false
          );
          if (!ok) return;
          res = await api(`/api/repositories/items/${b.dataset.dlItem}/download`, { json: { acknowledge_warnings: true } });
        }
        toast('Downloaded', `${res.filename} (${fmtBytes(res.size_bytes)}, ${res.checksum_status})`, 'success');
      } catch (err) { toast('Download failed', err.message, 'error'); }
    };
  });
}
