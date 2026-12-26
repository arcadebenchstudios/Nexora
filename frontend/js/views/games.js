import { api, confirmDialog, esc, fmtBytes, fmtTime, openModal, toast } from '../utils.js';
import { icon } from '../icons.js';

let viewMode = 'grid';
let tabMode = 'all'; // all | favorites | duplicates | broken
let filters = { search: '', category: '', drive: '', sort: 'name', order: 'asc' };
let selectedIds = new Set();

export async function renderGames(root, ctx) {
  const qs = new URLSearchParams({
    search: filters.search,
    category: filters.category,
    favorite_only: tabMode === 'favorites' ? 'true' : 'false',
    drive: filters.drive,
    health: tabMode === 'broken' ? 'issues' : '',
    sort: filters.sort,
    order: filters.order,
  });
  const data = await api(`/api/games?${qs}`);
  let games = data.games || [];
  if (tabMode === 'duplicates') {
    const dupIds = new Set(data.duplicates.flatMap((d) => d.games.map((g) => g.id)));
    games = games.filter((g) => dupIds.has(g.id));
  }
  const cats = data.categories || [];
  const sum = data.summary;

  root.innerHTML = `
    <div class="row" style="margin-bottom:12px">
      <div class="tabs" style="margin-bottom:0">
        <button class="tab ${tabMode === 'all' ? 'active' : ''}" data-tab="all">All (${sum.total_games})</button>
        <button class="tab ${tabMode === 'favorites' ? 'active' : ''}" data-tab="favorites">Favorites (${sum.favorites})</button>
        <button class="tab ${tabMode === 'duplicates' ? 'active' : ''}" data-tab="duplicates">Duplicates (${data.duplicates.length})</button>
        <button class="tab ${tabMode === 'broken' ? 'active' : ''}" data-tab="broken">Issues (${sum.broken_count})</button>
      </div>
      <span class="spacer"></span>
      <button class="btn tonal sm" id="gm-export-txt">${icon('download')} Export TXT</button>
      <button class="btn tonal sm" id="gm-cats">${icon('plus')} Categories</button>
      <button class="btn primary sm" id="gm-sync">${icon('refresh')} Sync Library</button>
    </div>

    <div class="card" style="margin-bottom:14px;padding:12px 14px">
      <div class="row">
        <input class="input" id="gm-search" placeholder="Search title, Title ID, notes…" value="${esc(filters.search)}" style="max-width:260px" />
        <select id="gm-cat" style="width:162px">
          <option value="">All categories</option>
          ${cats.map((c) => `<option value="${esc(c.name)}" ${filters.category === c.name ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
        </select>
        <select id="gm-drive" style="width:130px">
          <option value="">All drives</option>
          ${Object.keys(sum.by_drive || {}).map((d) => `<option value="${esc(d)}" ${filters.drive === d ? 'selected' : ''}>${esc(d)}</option>`).join('')}
        </select>
        <select id="gm-sort" style="width:164px">
          <option value="name" ${filters.sort === 'name' ? 'selected' : ''}>Sort: Name</option>
          <option value="size" ${filters.sort === 'size' ? 'selected' : ''}>Sort: Size</option>
          <option value="last_played" ${filters.sort === 'last_played' ? 'selected' : ''}>Sort: Last Played</option>
          <option value="installed" ${filters.sort === 'installed' ? 'selected' : ''}>Sort: Installed</option>
          <option value="playtime" ${filters.sort === 'playtime' ? 'selected' : ''}>Sort: Playtime</option>
        </select>
        <button class="btn sm tonal" id="gm-order">${filters.order === 'asc' ? '↑ Asc' : '↓ Desc'}</button>
        <span class="spacer"></span>
        <button class="btn sm ${viewMode === 'grid' ? 'primary' : 'tonal'}" id="gm-v-grid">Grid</button>
        <button class="btn sm ${viewMode === 'list' ? 'primary' : 'tonal'}" id="gm-v-list">List</button>
      </div>
    </div>

    ${selectedIds.size ? `
      <div class="card" style="margin-bottom:14px;padding:10px 14px;background:var(--md-primary-container);color:var(--md-on-primary-container)">
        <div class="row">
          <strong>${selectedIds.size} selected</strong>
          <button class="btn sm tonal" id="bulk-fav">${icon('star')} Favorite</button>
          <button class="btn sm tonal" id="bulk-prot">${icon('shield')} Protect</button>
          <button class="btn sm danger" id="bulk-del">${icon('trash')} Uninstall</button>
          <span class="spacer"></span>
          <button class="btn sm" id="bulk-clear">Clear</button>
        </div>
      </div>` : ''}

    ${!games.length ? `
      <div class="card empty-state">
        <p>No games match the current view.</p>
        <button class="btn primary" id="gm-empty-sync">${icon('refresh')} Scan Console Library</button>
      </div>
    ` : viewMode === 'grid' ? `
      <div class="grid-games">
        ${games.map((g) => `
          <article class="game-card" data-gid="${g.id}">
            <div class="game-cover">
              ${g.cover_url ? `<img src="${g.cover_url}" alt="${esc(g.name)}" loading="lazy" />` : `<div class="game-cover-fallback">${esc(g.name)}</div>`}
              <div class="game-cover-badges">
                ${g.is_favorite ? '<span class="pill primary">★</span>' : ''}
                ${g.is_protected ? '<span class="pill info">🛡</span>' : ''}
                ${g.health_status !== 'ok' ? `<span class="pill ${g.health_status === 'duplicate' ? 'warn' : 'err'}">!</span>` : ''}
              </div>
            </div>
            <div class="game-meta">
              <div class="row" style="gap:4px">
                <input type="checkbox" data-sel="${g.id}" ${selectedIds.has(g.id) ? 'checked' : ''} style="width:15px;height:15px;flex-shrink:0" />
                <div class="game-title" style="flex:1">${esc(g.name)}</div>
              </div>
              <div class="xs muted">${esc(g.storage_device)} · ${fmtBytes(g.size_bytes)} · <span class="mono">${esc(g.title_id || 'NO TID')}</span></div>
            </div>
          </article>`).join('')}
      </div>
    ` : `
      <div class="card table-wrap">
        <table class="nx-table">
          <thead><tr><th></th><th>Title</th><th>Title ID</th><th>Drive</th><th>Size</th><th>Playtime</th><th>Status</th><th></th></tr></thead>
          <tbody>
            ${games.map((g) => `
              <tr data-gid="${g.id}" class="${selectedIds.has(g.id) ? 'selected' : ''}" style="cursor:pointer">
                <td><input type="checkbox" data-sel="${g.id}" ${selectedIds.has(g.id) ? 'checked' : ''} /></td>
                <td><strong>${esc(g.name)}</strong> ${g.is_favorite ? '★' : ''} ${g.is_protected ? '🛡' : ''}</td>
                <td class="mono xs">${esc(g.title_id || '—')}</td>
                <td>${esc(g.storage_device)}</td>
                <td>${fmtBytes(g.size_bytes)}</td>
                <td class="xs">${g.playtime_minutes != null ? `${g.playtime_minutes} min` : '—'} <span class="muted">(${esc(g.playtime_source)})</span></td>
                <td><span class="pill ${g.health_status === 'ok' ? 'ok' : (g.health_status === 'duplicate' ? 'warn' : 'err')}">${esc(g.health_status)}</span></td>
                <td><button class="btn sm primary" data-launch="${g.id}">${icon('play')}</button></td>
              </tr>`).join('')}
          </tbody>
        </table>
      </div>
    `}
  `;

  root.querySelectorAll('[data-tab]').forEach((b) => {
    b.onclick = () => { tabMode = b.dataset.tab; renderGames(root, ctx); };
  });
  root.querySelector('#gm-search').addEventListener('change', (e) => { filters.search = e.target.value; renderGames(root, ctx); });
  root.querySelector('#gm-cat').onchange = (e) => { filters.category = e.target.value; renderGames(root, ctx); };
  root.querySelector('#gm-drive').onchange = (e) => { filters.drive = e.target.value; renderGames(root, ctx); };
  root.querySelector('#gm-sort').onchange = (e) => { filters.sort = e.target.value; renderGames(root, ctx); };
  root.querySelector('#gm-order').onclick = () => { filters.order = filters.order === 'asc' ? 'desc' : 'asc'; renderGames(root, ctx); };
  root.querySelector('#gm-v-grid').onclick = () => { viewMode = 'grid'; renderGames(root, ctx); };
  root.querySelector('#gm-v-list').onclick = () => { viewMode = 'list'; renderGames(root, ctx); };

  const doSync = async () => {
    try {
      toast('Scanning console library…', '', 'info');
      const res = await api('/api/games/sync', { method: 'POST' });
      toast('Library synced', `${res.total} game(s) (${res.added} new, ${res.updated} updated)`, 'success');
      renderGames(root, ctx);
    } catch (e) {
      toast('Sync failed', e.message, 'error');
    }
  };
  root.querySelector('#gm-sync').onclick = doSync;
  root.querySelector('#gm-export-txt').onclick = async () => {
    try {
      const full = await api('/api/games?sort=name&order=asc');
      const list = full.games || [];
      if (!list.length) {
        toast('Nothing to export', 'Your game library is empty.', 'warning');
        return;
      }
      const dateStr = new Date().toISOString().slice(0, 10);
      const header = [
        `Nexora Game Library Export (${dateStr})`,
        `Total games: ${list.length}`,
        '='.repeat(50),
        '',
      ];
      const lines = list.map((g, i) => {
        const tid = g.title_id || 'NO TID';
        const size = fmtBytes(g.size_bytes || 0);
        const type = (g.game_type || '').toUpperCase();
        const extra = [tid, type, size, g.path || ''].filter(Boolean).join(' | ');
        return `${i + 1}. ${g.name}\n   ${extra}`;
      });
      const blob = new Blob([header.concat(lines).join('\n') + '\n'], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `nexora-game-library-${dateStr}.txt`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast('Library exported', `${list.length} games saved as TXT`, 'success');
    } catch (e) {
      toast('Export failed', e.message, 'error');
    }
  };
  const emptySync = root.querySelector('#gm-empty-sync');
  if (emptySync) emptySync.onclick = doSync;

  root.querySelector('#gm-cats').onclick = () => {
    openModal('Manage Categories', `
      <div class="stack">
        ${cats.map((c) => `<div class="row"><span class="pill" style="border-left:4px solid ${esc(c.color)}">${esc(c.name)}</span><span class="spacer"></span><button class="btn sm danger" data-del-cat="${c.id}">Remove</button></div>`).join('')}
        <div class="row" style="margin-top:8px">
          <input class="input" id="new-cat-name" placeholder="New category name" />
          <input type="color" id="new-cat-color" value="#6750A4" style="width:48px;height:36px;border:0;background:transparent" />
          <button class="btn primary sm" id="new-cat-add">Add</button>
        </div>
      </div>`, {
      onMount: (m) => {
        m.querySelector('#new-cat-add').onclick = async () => {
          const name = m.querySelector('#new-cat-name').value.trim();
          if (!name) return;
          await api('/api/games/categories', { json: { name, color: m.querySelector('#new-cat-color').value } });
          toast('Category added', name, 'success');
          renderGames(root, ctx);
          document.getElementById('nx-modal-close').click();
        };
        m.querySelectorAll('[data-del-cat]').forEach((btn) => {
          btn.onclick = async () => {
            await api(`/api/games/categories/${btn.dataset.delCat}`, { method: 'DELETE' });
            renderGames(root, ctx);
            document.getElementById('nx-modal-close').click();
          };
        });
      },
    });
  };

  root.querySelectorAll('[data-sel]').forEach((cb) => {
    cb.onclick = (e) => e.stopPropagation();
    cb.onchange = () => {
      if (cb.checked) selectedIds.add(cb.dataset.sel);
      else selectedIds.delete(cb.dataset.sel);
      renderGames(root, ctx);
    };
  });

  if (selectedIds.size) {
    root.querySelector('#bulk-clear').onclick = () => { selectedIds.clear(); renderGames(root, ctx); };
    root.querySelector('#bulk-fav').onclick = async () => {
      await api('/api/games/bulk', { json: { game_ids: [...selectedIds], action: 'favorite' } });
      selectedIds.clear();
      renderGames(root, ctx);
    };
    root.querySelector('#bulk-prot').onclick = async () => {
      await api('/api/games/bulk', { json: { game_ids: [...selectedIds], action: 'protect' } });
      selectedIds.clear();
      renderGames(root, ctx);
    };
    root.querySelector('#bulk-del').onclick = async () => {
      if (!(await confirmDialog('Bulk Uninstall', `Permanently delete ${selectedIds.size} game(s) from the Xbox 360?`, 'Uninstall Selected'))) return;
      await api('/api/games/bulk', { json: { game_ids: [...selectedIds], action: 'uninstall', confirmed: true } });
      selectedIds.clear();
      toast('Bulk uninstall finished', '', 'success');
      renderGames(root, ctx);
    };
  }

  const doLaunch = async (gid) => {
    try {
      const res = await api(`/api/games/${gid}/launch`, { json: { allow_ftpdll_fallback: false } });
      toast('Launched via Aurora', `${res.game} (${res.launched_via})`, 'success');
    } catch (e) {
      const okFallback = await confirmDialog(
        'Aurora NOVA Launch Unavailable',
        `${e.message}\n\nDo you want to launch directly via FTPDLL 'quo exec' instead?`,
        'Launch via FTPDLL',
        false
      );
      if (okFallback) {
        try {
          const res = await api(`/api/games/${gid}/launch`, { json: { allow_ftpdll_fallback: true } });
          toast('Launched via FTPDLL', `${res.game}`, 'success');
        } catch (err2) {
          toast('Launch failed', err2.message, 'error');
        }
      }
    }
  };

  root.querySelectorAll('[data-launch]').forEach((btn) => {
    btn.onclick = (e) => { e.stopPropagation(); doLaunch(btn.dataset.launch); };
  });

  root.querySelectorAll('[data-gid]').forEach((card) => {
    card.onclick = async () => {
      const { game } = await api(`/api/games/${card.dataset.gid}`);
      openModal(game.name, `
        ${game.background_url ? `<div style="margin:-6px 0 14px;border-radius:14px;overflow:hidden;max-height:170px;background:var(--md-surface-container-low)"><img src="${game.background_url}" style="width:100%;height:170px;object-fit:cover;display:block" onerror="this.parentElement.style.display='none'" /></div>` : ''}
        <div class="grid-2" style="gap:16px">
          <div class="stack">
            <div class="game-cover" style="border-radius:14px">
              ${game.cover_url ? `<img src="${game.cover_url}" />` : `<div class="game-cover-fallback">${esc(game.name)}</div>`}
            </div>
            <button class="btn primary" id="gd-launch">${icon('play')} Launch via Aurora</button>
            <label class="btn tonal sm" style="cursor:pointer">${icon('upload')} Upload Cover<input type="file" accept="image/*" id="gd-cov-file" hidden /></label>
            <label class="btn tonal sm" style="cursor:pointer">${icon('upload')} Upload Background<input type="file" accept="image/*" id="gd-bg-file" hidden /></label>
            <button class="btn danger sm" id="gd-uninstall">${icon('trash')} Uninstall Game</button>
          </div>
          <div class="stack">
            <div class="row"><span class="pill info">${esc(game.source_of_truth)}</span><span class="pill ${game.health_status === 'ok' ? 'ok' : 'warn'}">${esc(game.health_status)}</span></div>
            <div class="xs mono muted" style="word-break:break-all">${esc(game.path)}\\${esc(game.executable)}</div>
            <div class="row xs">
              <span><strong>Title ID:</strong> <span class="mono">${esc(game.title_id || '—')}</span></span>
              <span><strong>Media ID:</strong> <span class="mono">${esc(game.media_id || '—')}</span></span>
            </div>
            <div class="row xs">
              <span><strong>Size:</strong> ${fmtBytes(game.size_bytes)}</span>
              <span><strong>Files:</strong> ${game.file_count}</span>
              <span><strong>Ver:</strong> ${esc(game.version || '—')}</span>
            </div>
            <div class="row xs">
              <span><strong>Last Played:</strong> ${fmtTime(game.last_played_at)}</span>
            </div>
            <div class="row xs">
              <span><strong>Playtime:</strong> ${game.playtime_minutes != null ? `${game.playtime_minutes} min` : 'Unavailable'}</span>
              <span class="pill">${esc(game.playtime_source)}</span>
            </div>
            <div class="row">
              <label class="switch"><input type="checkbox" id="gd-fav" ${game.is_favorite ? 'checked' : ''} /> Favorite</label>
              <label class="switch"><input type="checkbox" id="gd-prot" ${game.is_protected ? 'checked' : ''} /> Protect from uninstall recs</label>
            </div>
            <div class="field"><label>Description</label><textarea id="gd-desc" rows="2">${esc(game.description)}</textarea></div>
            <div class="field"><label>Personal Notes</label><textarea id="gd-notes" rows="3">${esc(game.notes)}</textarea></div>
            <div class="field"><label>Categories (comma-separated)</label><input class="input" id="gd-cats" value="${esc((game.categories || []).join(', '))}" /></div>
            <button class="btn primary sm" id="gd-save">Save Metadata</button>
          </div>
        </div>`, {
        wide: true,
        onMount: (m) => {
          m.querySelector('#gd-launch').onclick = () => doLaunch(game.id);
          m.querySelector('#gd-save').onclick = async () => {
            await api(`/api/games/${game.id}`, {
              method: 'PUT',
              json: {
                is_favorite: m.querySelector('#gd-fav').checked,
                is_protected: m.querySelector('#gd-prot').checked,
                description: m.querySelector('#gd-desc').value,
                notes: m.querySelector('#gd-notes').value,
                categories: m.querySelector('#gd-cats').value.split(',').map((s) => s.trim()).filter(Boolean),
              },
            });
            toast('Saved game metadata', game.name, 'success');
            document.getElementById('nx-modal-close').click();
            renderGames(root, ctx);
          };
          const uploadArt = (slot) => async (ev) => {
            const f = ev.target.files?.[0];
            if (!f) return;
            const fd = new FormData();
            fd.append('file', f);
            try {
              await api(`/api/games/${game.id}/art/${slot}`, { method: 'POST', body: fd });
              toast('Artwork updated', `${slot} pushed to Aurora .asset`, 'success');
              renderGames(root, ctx);
            } catch (e) {
              toast('Artwork update failed', e.message, 'error');
            }
          };
          m.querySelector('#gd-cov-file').onchange = uploadArt('boxart');
          m.querySelector('#gd-bg-file').onchange = uploadArt('background');
          m.querySelector('#gd-uninstall').onclick = async () => {
            const ok = await confirmDialog('Uninstall Game', `Permanently delete '${game.name}' from ${game.path}?`, 'Uninstall');
            if (!ok) return;
            try {
              await api(`/api/games/${game.id}?confirmed=true&confirm_protected=${game.is_protected ? 'true' : 'false'}`, { method: 'DELETE' });
              toast('Uninstalled', game.name, 'success');
              document.getElementById('nx-modal-close').click();
              renderGames(root, ctx);
            } catch (e) {
              toast('Uninstall failed', e.message, 'error');
            }
          };
        },
      });
    };
  });
}
