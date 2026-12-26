import { api, confirmDialog, esc, fmtBytes, openModal, toast } from '../utils.js';
import { icon } from '../icons.js';

let leftState = { mode: 'console', path: '/', entries: [], selected: new Set(), method: 'ftpdll', flash: false, error: '' };
let rightState = { mode: 'local', path: '', entries: [], selected: new Set(), method: 'ftpdll', flash: false, error: '' };

function parentPath(p, mode) {
  if (mode === 'local') {
    const clean = p.replace(/\/+$/, '');
    const idx = clean.lastIndexOf('/');
    return idx <= 0 ? '/' : clean.slice(0, idx);
  }
  const clean = p.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
  if (!clean) return '/';
  const parts = clean.split('/');
  parts.pop();
  return parts.length ? `${parts[0]}:\\${parts.slice(1).join('\\')}` : '/';
}

async function loadPane(state) {
  state.selected.clear();
  state.error = '';
  try {
    if (state.mode === 'console') {
      const res = await api(`/api/files/remote/list?path=${encodeURIComponent(state.path)}&method=${state.method}`);
      state.path = res.path;
      state.entries = res.entries || [];
      state.flash = Boolean(res.is_flash_protected);
    } else {
      const res = await api(`/api/files/local/list?path=${encodeURIComponent(state.path)}`);
      state.path = res.path;
      state.entries = res.entries || [];
      state.flash = false;
    }
  } catch (e) {
    state.entries = [];
    state.error = e.message;
  }
}

export async function renderFiles(root, ctx) {
  const bms = (await api('/api/files/bookmarks')).bookmarks || [];
  if (!leftState.entries.length && !leftState.error) await loadPane(leftState);
  if (!rightState.entries.length && !rightState.error) await loadPane(rightState);

  function paneHtml(side, st, other) {
    const paneBms = bms.filter((b) => b.pane === st.mode);
    return `
      <section class="card" data-pane="${side}">
        <div class="row" style="margin-bottom:8px">
          <select data-mode="${side}" style="width:152px">
            <option value="console" ${st.mode === 'console' ? 'selected' : ''}>Console FTP</option>
            <option value="local" ${st.mode === 'local' ? 'selected' : ''}>Linux Host FS</option>
          </select>
          ${st.mode === 'console' ? `<select data-method="${side}" style="width:136px">
            <option value="ftpdll" ${st.method === 'ftpdll' ? 'selected' : ''}>FTPDLL</option>
            <option value="aurora_ftp" ${st.method === 'aurora_ftp' ? 'selected' : ''}>Aurora FTP</option>
          </select>` : ''}
          <span class="spacer"></span>
          <button class="btn sm tonal" data-up="${side}">↑ Up</button>
          <button class="btn sm icon-only" data-ref="${side}" title="Refresh">${icon('refresh')}</button>
        </div>
        <div class="row" style="margin-bottom:8px">
          <input class="input mono xs" data-path="${side}" value="${esc(st.path)}" />
          <button class="btn sm primary" data-go="${side}">Go</button>
        </div>
        ${paneBms.length ? `<div class="row" style="margin-bottom:8px;gap:4px">
          ${paneBms.map((b) => `<button class="btn sm" style="padding:3px 9px;font-size:11px" data-bm="${side}" data-bm-path="${esc(b.path)}">${esc(b.label)}</button>`).join('')}
          <button class="btn sm icon-only" data-add-bm="${side}" title="Bookmark current folder">${icon('star')}</button>
        </div>` : ''}
        ${st.flash ? `<div class="pill err" style="margin-bottom:8px;white-space:normal">⚠ Protected Flash/SysExt partition — Nexora blocks write/delete operations here for console safety.</div>` : ''}
        <div class="row" style="margin-bottom:8px;gap:6px">
          ${st.mode === 'console' ? `
            <button class="btn sm tonal" data-mkdir="${side}">${icon('plus')} Folder</button>
            <button class="btn sm tonal" data-mkfile="${side}">${icon('file')} File</button>
            <button class="btn sm tonal" data-search="${side}">${icon('search')}</button>
            <label class="btn sm primary" style="cursor:pointer">${icon('upload')} Upload<input type="file" data-upload="${side}" hidden /></label>
          ` : ''}
          <button class="btn sm primary" data-send="${side}">${side === 'left' ? 'Copy →' : '← Copy'}</button>
          ${st.mode === 'console' && st.selected.size ? `<button class="btn sm danger" data-del="${side}">${icon('trash')} (${st.selected.size})</button>` : ''}
        </div>
        ${st.error ? `<div class="empty-state small">${esc(st.error)}</div>` : `
        <div class="pane-list">
          <table class="nx-table">
            <thead><tr><th style="width:28px"></th><th>Name</th><th style="width:82px">Size</th><th style="width:90px"></th></tr></thead>
            <tbody>
              ${st.entries.map((e, i) => `
                <tr class="${st.selected.has(e.path) ? 'selected' : ''}">
                  <td><input type="checkbox" data-chk="${side}" data-idx="${i}" ${st.selected.has(e.path) ? 'checked' : ''} /></td>
                  <td style="cursor:pointer" data-open="${side}" data-idx="${i}">
                    <span style="display:inline-flex;align-items:center;gap:6px">${icon(e.is_dir ? 'folder' : 'file')} ${esc(e.name)}</span>
                  </td>
                  <td class="xs muted">${e.is_dir ? 'DIR' : fmtBytes(e.size)}</td>
                  <td class="xs">
                    ${st.mode === 'console' ? `
                      <button class="btn icon-only" style="width:26px;height:26px" data-ren="${side}" data-idx="${i}" title="Rename">✎</button>
                      <button class="btn icon-only" style="width:26px;height:26px" data-prop="${side}" data-idx="${i}" title="Properties">ⓘ</button>
                      ${!e.is_dir ? `<a class="btn icon-only" style="width:26px;height:26px" href="/api/files/remote/download?path=${encodeURIComponent(e.path)}" title="Download">${icon('download')}</a>` : ''}
                    ` : ''}
                  </td>
                </tr>`).join('') || '<tr><td colspan="4" class="empty-state small">Empty directory</td></tr>'}
            </tbody>
          </table>
        </div>`}
        <div class="xs muted" style="margin-top:6px">${st.entries.length} item(s) · ${st.selected.size} selected</div>
      </section>`;
  }

  root.innerHTML = `<div class="dual-pane">${paneHtml('left', leftState, rightState)}${paneHtml('right', rightState, leftState)}</div>`;

  const getSt = (side) => (side === 'left' ? leftState : rightState);
  const getOther = (side) => (side === 'left' ? rightState : leftState);

  for (const side of ['left', 'right']) {
    const st = getSt(side);
    const other = getOther(side);
    root.querySelector(`[data-mode="${side}"]`).onchange = async (e) => {
      st.mode = e.target.value;
      st.path = st.mode === 'console' ? '/' : '';
      await loadPane(st);
      renderFiles(root, ctx);
    };
    const methSel = root.querySelector(`[data-method="${side}"]`);
    if (methSel) {
      methSel.onchange = async (e) => { st.method = e.target.value; await loadPane(st); renderFiles(root, ctx); };
    }
    root.querySelector(`[data-up="${side}"]`).onclick = async () => {
      st.path = parentPath(st.path, st.mode);
      await loadPane(st);
      renderFiles(root, ctx);
    };
    root.querySelector(`[data-ref="${side}"]`).onclick = async () => {
      await loadPane(st);
      renderFiles(root, ctx);
    };
    root.querySelector(`[data-go="${side}"]`).onclick = async () => {
      st.path = root.querySelector(`[data-path="${side}"]`).value.trim();
      await loadPane(st);
      renderFiles(root, ctx);
    };
    root.querySelectorAll(`[data-bm="${side}"]`).forEach((b) => {
      b.onclick = async () => { st.path = b.dataset.bmPath; await loadPane(st); renderFiles(root, ctx); };
    });
    const addBm = root.querySelector(`[data-add-bm="${side}"]`);
    if (addBm) {
      addBm.onclick = async () => {
        const label = st.path.split(/[\\/]/).filter(Boolean).pop() || st.path;
        await api('/api/files/bookmarks', { json: { pane: st.mode, label, path: st.path } });
        toast('Bookmark saved', st.path, 'success');
        renderFiles(root, ctx);
      };
    }
    root.querySelectorAll(`[data-chk="${side}"]`).forEach((cb) => {
      cb.onchange = () => {
        const entry = st.entries[Number(cb.dataset.idx)];
        if (cb.checked) st.selected.add(entry.path);
        else st.selected.delete(entry.path);
        renderFiles(root, ctx);
      };
    });
    root.querySelectorAll(`[data-open="${side}"]`).forEach((cell) => {
      cell.ondblclick = async () => {
        const entry = st.entries[Number(cell.dataset.idx)];
        if (entry.is_dir) {
          st.path = entry.path;
          await loadPane(st);
          renderFiles(root, ctx);
        }
      };
    });
    const upIn = root.querySelector(`[data-upload="${side}"]`);
    if (upIn) {
      upIn.onchange = async (e) => {
        const f = e.target.files?.[0];
        if (!f) return;
        const fd = new FormData();
        fd.append('remote_dir', st.path);
        fd.append('file', f);
        try {
          await api('/api/files/remote/upload', { method: 'POST', body: fd });
          toast('Queued upload', `${f.name} → ${st.path}`, 'success');
        } catch (err) {
          toast('Upload failed', err.message, 'error');
        }
      };
    }
    const mkBtn = root.querySelector(`[data-mkdir="${side}"]`);
    if (mkBtn) {
      mkBtn.onclick = () => openModal('Create Folder', `
        <div class="field"><label>Folder Name</label><input class="input" id="mk-name" /></div>
        <div class="row" style="justify-content:flex-end;margin-top:14px"><button class="btn primary" id="mk-ok">Create</button></div>`, {
        onMount: (m) => {
          m.querySelector('#mk-ok').onclick = async () => {
            const name = m.querySelector('#mk-name').value.trim();
            if (!name) return;
            try {
              await api('/api/files/remote/mkdir', { json: { path: `${st.path.replace(/[\\/]+$/, '')}\\${name}` } });
              await loadPane(st);
              renderFiles(root, ctx);
              document.getElementById('nx-modal-close').click();
            } catch (err) { toast('Create failed', err.message, 'error'); }
          };
        },
      });
    }
    const mfBtn = root.querySelector(`[data-mkfile="${side}"]`);
    if (mfBtn) {
      mfBtn.onclick = () => openModal('Create Text File', `
        <div class="stack">
          <div class="field"><label>Filename</label><input class="input" id="mf-name" placeholder="notes.txt" /></div>
          <div class="field"><label>Content</label><textarea id="mf-body" rows="5"></textarea></div>
          <div class="row" style="justify-content:flex-end"><button class="btn primary" id="mf-ok">Save</button></div>
        </div>`, {
        onMount: (m) => {
          m.querySelector('#mf-ok').onclick = async () => {
            const name = m.querySelector('#mf-name').value.trim();
            if (!name) return;
            try {
              await api('/api/files/remote/create-file', { json: { path: `${st.path.replace(/[\\/]+$/, '')}\\${name}`, content: m.querySelector('#mf-body').value } });
              await loadPane(st);
              renderFiles(root, ctx);
              document.getElementById('nx-modal-close').click();
            } catch (err) { toast('Create file failed', err.message, 'error'); }
          };
        },
      });
    }
    const srchBtn = root.querySelector(`[data-search="${side}"]`);
    if (srchBtn) {
      srchBtn.onclick = () => openModal(`Search in ${st.path}`, `
        <div class="row"><input class="input" id="fs-q" placeholder="Filename query…" /><button class="btn primary sm" id="fs-go">Search</button></div>
        <div id="fs-res" class="stack small" style="margin-top:12px"></div>`, {
        wide: true,
        onMount: (m) => {
          m.querySelector('#fs-go').onclick = async () => {
            const q = m.querySelector('#fs-q').value.trim();
            const res = await api(`/api/files/remote/search?path=${encodeURIComponent(st.path)}&query=${encodeURIComponent(q)}`);
            m.querySelector('#fs-res').innerHTML = (res.results || []).map((r) => `
              <div class="row"><span class="mono xs">${esc(r.path)}</span><span class="spacer"></span><span class="muted">${r.is_dir ? 'DIR' : fmtBytes(r.size)}</span></div>`).join('') || '<span class="muted">No matches.</span>';
          };
        },
      });
    }
    const delBtn = root.querySelector(`[data-del="${side}"]`);
    if (delBtn) {
      delBtn.onclick = async () => {
        const list = [...st.selected];
        if (!(await confirmDialog('Delete Console Files', `Permanently delete ${list.length} selected item(s) from Xbox 360?`, 'Delete'))) return;
        const res = await api('/api/files/remote/delete', { json: { paths: list, confirmed: true } });
        toast('Deleted', `${res.deleted} entry/entries removed`, res.ok ? 'success' : 'warning');
        await loadPane(st);
        renderFiles(root, ctx);
      };
    }
    root.querySelector(`[data-send="${side}"]`).onclick = async () => {
      if (!st.selected.size) return toast('Select items first', '', 'warning');
      let queued = 0;
      for (const srcPath of st.selected) {
        const entry = st.entries.find((e) => e.path === srcPath);
        if (!entry || entry.is_dir) continue;
        try {
          if (st.mode === 'local' && other.mode === 'console') {
            await api('/api/transfers/enqueue', {
              json: { direction: 'upload', source_path: srcPath, dest_path: `${other.path.replace(/[\\/]+$/, '')}\\${entry.name}`, filename: entry.name, total_bytes: entry.size },
            });
            queued++;
          } else if (st.mode === 'console' && other.mode === 'local') {
            await api('/api/transfers/enqueue', {
              json: { direction: 'download', source_path: srcPath, dest_path: `${other.path.replace(/\/+$/, '')}/${entry.name}`, filename: entry.name, total_bytes: entry.size },
            });
            queued++;
          } else if (st.mode === 'console' && other.mode === 'console') {
            await api('/api/files/remote/copy', {
              json: { source_path: srcPath, dest_path: `${other.path.replace(/[\\/]+$/, '')}\\${entry.name}` },
            });
            queued++;
          }
        } catch (err) {
          toast('Operation failed', err.message, 'error');
        }
      }
      if (queued) {
        toast('Queued', `${queued} file(s) sent to Transfer Engine / destination`, 'success');
        if (st.mode === 'console' && other.mode === 'console') { await loadPane(other); renderFiles(root, ctx); }
      }
    };
    root.querySelectorAll(`[data-ren="${side}"]`).forEach((b) => {
      b.onclick = () => {
        const entry = st.entries[Number(b.dataset.idx)];
        openModal('Rename', `
          <div class="field"><label>New Name</label><input class="input" id="rn-val" value="${esc(entry.name)}" /></div>
          <div class="row" style="justify-content:flex-end;margin-top:14px"><button class="btn primary" id="rn-ok">Rename</button></div>`, {
          onMount: (m) => {
            m.querySelector('#rn-ok').onclick = async () => {
              const nm = m.querySelector('#rn-val').value.trim();
              if (!nm) return;
              const base = entry.path.replace(/\\[^\\]+$/, '');
              try {
                await api('/api/files/remote/rename', { json: { old_path: entry.path, new_path: `${base}\\${nm}` } });
                await loadPane(st);
                renderFiles(root, ctx);
                document.getElementById('nx-modal-close').click();
              } catch (err) { toast('Rename failed', err.message, 'error'); }
            };
          },
        });
      };
    });
    root.querySelectorAll(`[data-prop="${side}"]`).forEach((b) => {
      b.onclick = async () => {
        const entry = st.entries[Number(b.dataset.idx)];
        const info = await api(`/api/files/remote/properties?path=${encodeURIComponent(entry.path)}`);
        openModal('Properties', `
          <div class="stack small">
            <div><strong>Name:</strong> ${esc(entry.name)}</div>
            <div class="mono xs" style="word-break:break-all"><strong>Path:</strong> ${esc(info.path)}</div>
            <div><strong>Type:</strong> ${info.is_dir ? 'Directory' : 'File'}</div>
            ${info.size_bytes != null ? `<div><strong>Size:</strong> ${fmtBytes(info.size_bytes)} (${info.size_bytes} bytes)</div>` : `<div><strong>Items:</strong> ${info.item_count} · Shallow bytes: ${fmtBytes(info.shallow_bytes)}</div>`}
            <div><strong>Permissions:</strong> <span class="mono">${esc(entry.permissions || 'Not reported by server')}</span></div>
            <div><strong>Flash Protected:</strong> ${info.flash_protected ? 'YES (writes blocked)' : 'No'}</div>
          </div>`);
      };
    });
  }
}
