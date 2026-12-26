import { api, esc, fmtBytes, fmtRelative, fmtSpeed, openModal, toast } from '../utils.js';
import { icon } from '../icons.js';

let customizing = false;

export async function renderDashboard(root, ctx) {
  const data = await api('/api/dashboard');
  const widgets = [...(data.widgets || [])].sort((a, b) => a.order - b.order);
  const conn = data.connection;
  const lib = data.library;
  const qi = data.quickinstall;
  const trf = data.transfers;
  const sys = data.system_info || {};
  const net = data.network;

  function renderWidgetBody(id) {
    switch (id) {
      case 'connection': {
        const up = conn.connected;
        return `
          <div class="row" style="margin-bottom:8px">
            <span class="pill ${up ? 'ok' : 'err'}"><span class="dot"></span>${up ? 'Connected' : 'Disconnected'}</span>
            ${conn.simulation_mode ? '<span class="pill warn">SIMULATION</span>' : ''}
            <span class="spacer"></span>
            <span class="xs muted">${esc(data.console.host || 'Not configured')}</span>
          </div>
          <div class="stack small">
            <div class="row"><span>FTPDLL (${data.console.ftpdll_port})</span><span class="spacer"></span><span class="pill ${conn.ftpdll.available ? 'ok' : 'err'}">${conn.ftpdll.available ? `${conn.ftpdll.latency_ms} ms` : 'Offline'}</span></div>
            <div class="row"><span>Aurora FTP (${data.console.aurora_ftp_port})</span><span class="spacer"></span><span class="pill ${conn.aurora_ftp.available ? 'ok' : 'warn'}">${conn.aurora_ftp.available ? `${conn.aurora_ftp.latency_ms} ms` : 'Offline'}</span></div>
            <div class="row"><span>Aurora NOVA (${data.console.nova_port})</span><span class="spacer"></span><span class="pill ${conn.nova.available ? 'ok' : 'warn'}">${conn.nova.available ? 'Online' : 'Offline'}</span></div>
          </div>
          <div class="row" style="margin-top:10px">
            <button class="btn sm tonal" data-nav="ftpdll">Manage</button>
            <button class="btn sm primary" id="dash-probe">Test</button>
          </div>`;
      }
      case 'storage': {
        const devs = data.storage.devices || [];
        if (!devs.length) {
          return `<div class="empty-state small">No storage scan yet.<br/><button class="btn sm tonal" style="margin-top:8px" data-nav="storage">Analyze Storage</button></div>`;
        }
        return `<div class="stack">${devs.slice(0, 3).map((d) => `
          <div>
            <div class="row small"><strong>${esc(d.device_name)}</strong>${d.is_low ? '<span class="pill warn">Low</span>' : ''}<span class="spacer"></span><span class="muted">${d.free_bytes != null ? `${fmtBytes(d.free_bytes)} free` : `${fmtBytes(d.used_bytes)} scanned`}</span></div>
            <div class="progress ${d.is_low ? 'warn' : ''}" style="margin-top:5px"><div style="width:${d.pct_used ?? 0}%"></div></div>
            <div class="xs muted" style="margin-top:2px">Source: ${esc(d.size_source)}${d.total_bytes ? ` · ${fmtBytes(d.used_bytes)} / ${fmtBytes(d.total_bytes)}` : ''}</div>
          </div>`).join('')}</div>`;
      }
      case 'library':
        return `
          <div class="row" style="gap:18px;margin-bottom:10px">
            <div><div class="kpi-val">${lib.total_games}</div><div class="kpi-label">Titles</div></div>
            <div><div class="kpi-val">${lib.favorites}</div><div class="kpi-label">Favorites</div></div>
            <div><div class="kpi-val">${fmtBytes(lib.total_size_bytes)}</div><div class="kpi-label">Total Size</div></div>
          </div>
          <div class="row xs">
            <span class="pill info">${esc(lib.source_of_truth)}</span>
            ${lib.broken_count ? `<span class="pill err">${lib.broken_count} broken</span>` : ''}
            ${lib.duplicate_count ? `<span class="pill warn">${lib.duplicate_count} dupes</span>` : ''}
            <span class="spacer"></span>
            <button class="btn sm tonal" data-nav="games">Open Library</button>
          </div>`;
      case 'activity': {
        const s = trf.summary;
        const recent = trf.recent.slice(0, 3);
        return `
          <div class="row small" style="margin-bottom:8px">
            <span class="pill ${s.active_count ? 'primary' : ''}">${s.active_count} active</span>
            <span class="pill">${s.queued_count} queued</span>
            <span class="spacer"></span>
            <span class="xs muted">${fmtSpeed(s.total_speed_bps)}</span>
          </div>
          ${recent.length ? `<div class="stack">${recent.map((t) => `
            <div>
              <div class="row xs"><span style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:170px">${esc(t.filename)}</span><span class="spacer"></span><span class="muted">${t.status} (${t.progress_pct}%)</span></div>
              <div class="progress ${t.status === 'failed' ? 'err' : (t.status === 'completed' ? 'ok' : '')}" style="margin-top:3px;height:5px"><div style="width:${t.progress_pct}%"></div></div>
            </div>`).join('')}</div>` : '<div class="xs muted">No recent transfers.</div>'}
          <div class="row" style="margin-top:10px"><button class="btn sm tonal" data-nav="transfers">Queue</button></div>`;
      }
      case 'quickinstall':
        return `
          <div class="row" style="margin-bottom:8px">
            <span class="pill ${qi.enabled ? 'ok' : 'warn'}">${qi.enabled ? 'Watching' : 'Paused'}</span>
            <span class="pill">${qi.completed_count} done</span>
            ${qi.failed_count ? `<span class="pill err">${qi.failed_count} failed</span>` : ''}
          </div>
          <div class="xs muted mono" style="word-break:break-all;margin-bottom:6px">${esc(qi.watch_dir)}</div>
          <div class="xs muted">Free host disk: ${qi.free_disk_mb} MB</div>
          <div class="row" style="margin-top:10px"><button class="btn sm tonal" data-nav="quickinstall">Open Quickinstall</button></div>`;
      case 'system': {
        const sObj = sys.system || {};
        const temps = sys.temperature || {};
        const mem = sys.memory || {};
        const running = conn.nova.running_title;
        if (!sys.available) {
          return `<div class="empty-state small">Aurora NOVA (port 9999) offline.<br/>Hardware temperatures &amp; RAM telemetry appear when NOVA is reachable.</div>`;
        }
        const model = typeof sObj.console === 'object' ? `${sObj.console.motherboard || ''} ${sObj.console.type || ''}`.trim() : (sObj.motherboard || sObj.console || 'Xbox 360');
        const kernel = typeof sObj.version === 'object' ? `${sObj.version.major}.${sObj.version.minor}.${sObj.version.build}.${sObj.version.qfe}` : (sObj.kernel || '—');
        return `
          <div class="stack small">
            <div class="row"><span class="muted">Model</span><span class="spacer"></span><strong>${esc(model || 'Xbox 360')}</strong></div>
            <div class="row"><span class="muted">Kernel</span><span class="spacer"></span><span class="mono">${esc(kernel)}</span></div>
            <div class="row"><span class="muted">Temps (C/G/M)</span><span class="spacer"></span><span>${temps.cpu != null ? temps.cpu.toFixed(1) : '—'}° / ${temps.gpu != null ? temps.gpu.toFixed(1) : '—'}° / ${temps.memory != null ? temps.memory.toFixed(1) : '—'}°</span></div>
            <div class="row"><span class="muted">RAM Used</span><span class="spacer"></span><span>${mem.used ? `${fmtBytes(mem.used)} / ${fmtBytes(mem.total)}` : '—'}</span></div>
            <div class="row"><span class="muted">Running</span><span class="spacer"></span><span class="pill info">${esc(running?.name || 'Dashboard')}</span></div>
          </div>`;
      }
      case 'plugins': {
        const pls = data.dashlaunch_plugins || [];
        if (!pls.length) {
          return `<div class="empty-state small">${conn.connected ? 'No plugins configured.' : 'Connect console to inspect launch.ini.'}<br/><button class="btn sm tonal" style="margin-top:8px" data-nav="dashlaunch">DashLaunch</button></div>`;
        }
        return `<div class="stack small">${pls.map((p) => `
          <div class="row">
            <span class="pill ${p.missing ? 'err' : 'ok'}">${esc(p.key)}</span>
            <span class="mono xs" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(p.path)}</span>
          </div>`).join('')}</div>`;
      }
      case 'network': {
        const last = net.latest_speedtest;
        return `
          <div class="stack small">
            <div class="row"><span class="muted">FTPDLL RTT</span><span class="spacer"></span><strong>${net.ftpdll_latency_ms != null ? `${net.ftpdll_latency_ms} ms` : '—'}</strong></div>
            <div class="row"><span class="muted">Aurora RTT</span><span class="spacer"></span><strong>${net.aurora_latency_ms != null ? `${net.aurora_latency_ms} ms` : '—'}</strong></div>
            ${last ? `
              <div class="row"><span class="muted">Last Upload (${esc(last.method.toUpperCase())})</span><span class="spacer"></span><strong>${fmtSpeed(last.upload_avg_bps)}</strong></div>
              <div class="row"><span class="muted">Last Download</span><span class="spacer"></span><strong>${fmtSpeed(last.download_avg_bps)}</strong></div>
              ${last.is_simulation ? '<span class="pill warn">Simulated Benchmark</span>' : ''}
            ` : '<div class="xs muted">No FTP speed test recorded yet.</div>'}
          </div>
          <div class="row" style="margin-top:10px"><button class="btn sm tonal" data-nav="speedtest">Run Speed Test</button></div>`;
      }
      case 'recent_games': {
        const rg = data.recent_games || [];
        if (!rg.length) {
          return `<div class="empty-state small">No games synced yet.<br/><button class="btn sm tonal" style="margin-top:8px" id="dash-sync">Sync Library</button></div>`;
        }
        return `<div class="stack">${rg.slice(0, 4).map((g) => `
          <div class="row" style="cursor:pointer" data-nav="games">
            <div style="width:28px;height:38px;border-radius:6px;overflow:hidden;background:var(--md-primary-container);flex-shrink:0">
              ${g.cover_url ? `<img src="${g.cover_url}" style="width:100%;height:100%;object-fit:cover" />` : ''}
            </div>
            <div style="min-width:0;flex:1">
              <div class="small" style="font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(g.name)}</div>
              <div class="xs muted">${esc(g.storage_device)} · ${fmtBytes(g.size_bytes)}</div>
            </div>
          </div>`).join('')}</div>`;
      }
      default:
        return '';
    }
  }

  root.innerHTML = `
    <div class="row" style="margin-bottom:14px">
      <div>
        <div class="small muted">Last synced: ${fmtRelative(data.sync.last_success_at)} · Source: <strong>${esc(data.sync.source_of_truth)}</strong> · ${data.online_clients} device(s) online</div>
      </div>
      <span class="spacer"></span>
      <button class="btn tonal sm" id="btn-dash-customize">${icon('settings')} ${customizing ? 'Done' : 'Customize Widgets'}</button>
      <button class="btn primary sm" id="btn-dash-sync">${icon('refresh')} ${data.sync.syncing ? 'Syncing…' : 'Sync Now'}</button>
    </div>
    ${customizing ? `
      <div class="card" style="margin-bottom:16px">
        <div class="card-title" style="margin-bottom:10px">Widget Visibility &amp; Order</div>
        <div class="stack">
          ${widgets.map((w, idx) => `
            <div class="row">
              <label class="switch"><input type="checkbox" data-vis="${w.id}" ${w.visible ? 'checked' : ''} /> <span>${esc(w.title)}</span></label>
              <span class="spacer"></span>
              <button class="btn icon-only" data-move="${w.id}" data-dir="-1" ${idx === 0 ? 'disabled' : ''}>${icon('arrowUp')}</button>
              <button class="btn icon-only" data-move="${w.id}" data-dir="1" ${idx === widgets.length - 1 ? 'disabled' : ''}>${icon('arrowDown')}</button>
            </div>`).join('')}
        </div>
      </div>` : ''}
    <div class="grid-dash">
      ${widgets.filter((w) => w.visible).map((w) => `
        <section class="card">
          <div class="card-header">
            <div class="card-title">${esc(w.title)}</div>
            <button class="btn icon-only" data-refresh-widget="${w.id}" title="Refresh widget">${icon('refresh')}</button>
          </div>
          ${renderWidgetBody(w.id)}
        </section>`).join('')}
    </div>
  `;

  root.querySelectorAll('[data-nav]').forEach((el) => {
    el.addEventListener('click', () => ctx.navigate(el.dataset.nav));
  });
  root.querySelectorAll('[data-refresh-widget]').forEach((btn) => {
    btn.addEventListener('click', () => renderDashboard(root, ctx));
  });
  root.querySelector('#btn-dash-customize').onclick = () => {
    customizing = !customizing;
    renderDashboard(root, ctx);
  };
  root.querySelector('#btn-dash-sync').onclick = async () => {
    try {
      toast('Synchronizing console…', 'Refreshing library, storage, and telemetry', 'info');
      await api('/api/sync', { method: 'POST' });
      toast('Sync complete', '', 'success');
      renderDashboard(root, ctx);
    } catch (e) {
      toast('Sync failed', e.message, 'error');
    }
  };
  const probeBtn = root.querySelector('#dash-probe');
  if (probeBtn) {
    probeBtn.onclick = async () => {
      await api('/api/console/probe', { method: 'POST' });
      renderDashboard(root, ctx);
    };
  }
  const dsBtn = root.querySelector('#dash-sync');
  if (dsBtn) dsBtn.onclick = () => root.querySelector('#btn-dash-sync').click();

  if (customizing) {
    const save = async (nextWidgets) => {
      nextWidgets.forEach((w, i) => { w.order = i; });
      await api('/api/dashboard/layout', { method: 'PUT', json: { widgets: nextWidgets } });
      renderDashboard(root, ctx);
    };
    root.querySelectorAll('[data-vis]').forEach((cb) => {
      cb.onchange = () => {
        const w = widgets.find((x) => x.id === cb.dataset.vis);
        if (w) w.visible = cb.checked;
        save(widgets);
      };
    });
    root.querySelectorAll('[data-move]').forEach((btn) => {
      btn.onclick = () => {
        const idx = widgets.findIndex((x) => x.id === btn.dataset.move);
        const target = idx + Number(btn.dataset.dir);
        if (target < 0 || target >= widgets.length) return;
        const [moved] = widgets.splice(idx, 1);
        widgets.splice(target, 0, moved);
        save(widgets);
      };
    });
  }
}
