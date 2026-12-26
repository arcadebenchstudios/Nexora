import { api, applyTheme, esc, sendDesktopNotify, toast } from './utils.js';
import { icon } from './icons.js';
import { renderDashboard } from './views/dashboard.js';
import { renderGames } from './views/games.js';
import { renderQuickinstall } from './views/quickinstall.js';
import { renderFiles } from './views/files.js';
import { renderTransfers } from './views/transfers.js';
import { renderSpeedtest } from './views/speedtest.js';
import { renderStorage } from './views/storage.js';
import { renderAssets } from './views/assets.js';
import { renderSkins } from './views/skins.js';
import { renderDashLaunch } from './views/dashlaunch.js';
import { renderRepos } from './views/repos.js';
import { renderOrganizer } from './views/organizer.js';
import { renderFtpdll } from './views/ftpdll.js';
import { renderLogs, setLogsTab } from './views/logs.js';
import { renderSettings } from './views/settings.js';

const NAV_GROUPS = [
  { label: 'Core', items: [
    { id: 'dashboard', title: 'Dashboard', icon: 'dashboard', render: renderDashboard },
    { id: 'games', title: 'Game Manager', icon: 'games', render: renderGames },
    { id: 'quickinstall', title: 'Quickinstall', icon: 'quickinstall', render: renderQuickinstall },
  ]},
  { label: 'Transfers & Files', items: [
    { id: 'files', title: 'FTP File Manager', icon: 'files', render: renderFiles },
    { id: 'transfers', title: 'Transfer Queue', icon: 'transfers', render: renderTransfers },
    { id: 'speedtest', title: 'FTP Speed Test', icon: 'speedtest', render: renderSpeedtest },
    { id: 'storage', title: 'Storage Manager', icon: 'storage', render: renderStorage },
    { id: 'organizer', title: 'Folder Organizer', icon: 'organizer', render: renderOrganizer },
  ]},
  { label: 'Aurora & DashLaunch', items: [
    { id: 'assets', title: 'Asset Editor', icon: 'assets', render: renderAssets },
    { id: 'skins', title: 'Skin Manager', icon: 'skins', render: renderSkins },
    { id: 'dashlaunch', title: 'DashLaunch', icon: 'dashlaunch', render: renderDashLaunch },
    { id: 'repos', title: 'Homebrew & Repos', icon: 'repos', render: renderRepos },
    { id: 'ftpdll', title: 'FTPDLL Manager', icon: 'ftpdll', render: renderFtpdll },
  ]},
  { label: 'System', items: [
    { id: 'logs', title: 'Logs & Troubleshoot', icon: 'logs', render: renderLogs },
    { id: 'settings', title: 'Settings & Theme', icon: 'settings', render: renderSettings },
  ]},
];

const FLAT_NAV = NAV_GROUPS.flatMap((g) => g.items);
const eventListeners = {};

const ctx = {
  currentView: 'dashboard',
  session: {},
  theme: null,
  unread: 0,
  simMode: false,
  navigate(viewId) {
    const found = FLAT_NAV.find((n) => n.id === viewId) || FLAT_NAV[0];
    this.currentView = found.id;
    window.location.hash = found.id;
    document.getElementById('sidebar').classList.remove('open');
    renderShell();
    renderCurrentView();
  },
  onEvent(type, fn) {
    eventListeners[type] = fn;
  },
  async refreshChrome() {
    try {
      const h = await api('/api/health');
      this.simMode = Boolean(h.simulation_mode);
      const n = await api('/api/notifications?limit=1');
      this.unread = n.unread_count || 0;
      renderShell();
    } catch { /* ignore */ }
  },
};

window.nexoraNavigate = (view) => ctx.navigate(view);

function renderShell() {
  const sidebar = document.getElementById('sidebar');
  sidebar.innerHTML = `
    <div class="brand">
      <img src="/assets/nexora-icon.svg" alt="Nexora" />
      <div>
        <span class="brand-name">Nexora</span>
        <span class="brand-sub">Xbox 360 Suite</span>
      </div>
    </div>
    ${NAV_GROUPS.map((g) => `
      <div class="nav-group-label">${esc(g.label)}</div>
      ${g.items.map((it) => `
        <button class="nav-item ${ctx.currentView === it.id ? 'active' : ''}" data-nav="${it.id}">
          ${icon(it.icon)} <span>${esc(it.title)}</span>
          ${it.id === 'logs' && ctx.unread > 0 ? `<span class="nav-badge">${ctx.unread}</span>` : ''}
        </button>`).join('')}
    `).join('')}
    <div class="sidebar-footer">
      <div>v${esc(ctx.session.app_version || '0.9.0')} · Local-First</div>
      <div class="xs muted">${ctx.session.is_host_desktop ? 'Native Linux Desktop' : `${esc(ctx.session.device_type || 'Browser')} Client`}</div>
    </div>
  `;
  sidebar.querySelectorAll('[data-nav]').forEach((b) => { b.onclick = () => ctx.navigate(b.dataset.nav); });

  const cur = FLAT_NAV.find((n) => n.id === ctx.currentView) || FLAT_NAV[0];
  const topbar = document.getElementById('topbar');
  topbar.innerHTML = `
    <button class="btn icon-only menu-btn" id="btn-menu">${icon('menu')}</button>
    <div class="topbar-title">${esc(cur.title)}</div>
    ${ctx.wsOffline ? '<span class="pill err">Offline · Reconnecting</span>' : ''}
    ${ctx.simMode ? '<span class="pill warn">SIMULATION</span>' : ''}
    <button class="btn icon-only" id="btn-ntf" title="Notifications">${icon('bell')}${ctx.unread ? `<span class="nav-badge" style="position:relative;top:-8px;left:-6px;margin:0">${ctx.unread}</span>` : ''}</button>
    <button class="btn icon-only" id="btn-theme-toggle" title="Toggle Light/Dark">${icon('skins')}</button>
  `;
  topbar.querySelector('#btn-menu').onclick = () => sidebar.classList.toggle('open');
  topbar.querySelector('#btn-ntf').onclick = () => { setLogsTab('notifications'); ctx.navigate('logs'); };
  topbar.querySelector('#btn-theme-toggle').onclick = async () => {
    const nextMode = ctx.theme?.mode === 'light' ? 'dark' : 'light';
    const res = await api('/api/theme', { method: 'PUT', json: { mode: nextMode } });
    ctx.theme = res.theme;
    applyTheme(res.theme, res.palette);
  };

  const simBanner = document.getElementById('sim-banner');
  if (ctx.simMode) {
    simBanner.classList.remove('hidden');
    simBanner.innerHTML = `${icon('warn')} SIMULATION MODE ACTIVE — Connected to a local virtual Xbox 360. Simulated data is NOT proof of real console hardware compatibility.`;
  } else {
    simBanner.classList.add('hidden');
  }

  const mnav = document.getElementById('mobile-nav');
  mnav.innerHTML = ['dashboard', 'games', 'quickinstall', 'files', 'settings'].map((id) => {
    const it = FLAT_NAV.find((x) => x.id === id);
    return `<button class="${ctx.currentView === id ? 'active' : ''}" data-mnav="${id}">${icon(it.icon)}<span>${esc(it.title.split(' ')[0])}</span></button>`;
  }).join('');
  mnav.querySelectorAll('[data-mnav]').forEach((b) => { b.onclick = () => ctx.navigate(b.dataset.mnav); });
}

async function renderCurrentView() {
  const root = document.getElementById('view-root');
  const found = FLAT_NAV.find((n) => n.id === ctx.currentView) || FLAT_NAV[0];
  try {
    await found.render(root, ctx);
  } catch (err) {
    root.innerHTML = `<div class="card"><div class="card-title" style="color:var(--md-error)">Failed to load ${esc(found.title)}</div><p class="small muted">${esc(err.message)}</p><button class="btn primary sm" id="retry-view">Retry</button></div>`;
    root.querySelector('#retry-view').onclick = renderCurrentView;
  }
}

async function showPairingOverlay() {
  const ov = document.getElementById('pairing-overlay');
  const st = await api('/api/auth/pair-status');
  if (st.status === 'pending' && st.device) {
    ov.innerHTML = `
      <div class="pairing-screen"><div class="pairing-card">
        <img src="/assets/nexora-icon.svg" style="width:52px;height:52px;margin-bottom:8px" />
        <h2 style="margin:4px 0">Waiting for Approval</h2>
        <p class="small muted">Approve this device on the Linux host desktop (under Settings → Paired Devices or the approval banner).</p>
        <div class="pairing-code">${esc(st.device.pairing_code)}</div>
        <div class="xs muted">${esc(st.device.name)} · ${esc(st.device.ip_address)}</div>
      </div></div>`;
    setTimeout(async () => {
      const next = await api('/api/auth/pair-status');
      if (next.status === 'approved') {
        ov.innerHTML = '';
        await bootAuthenticated();
      } else if (next.status === 'pending') {
        showPairingOverlay();
      } else {
        showPairingOverlay();
      }
    }, 2000);
    return;
  }
  ov.innerHTML = `
    <div class="pairing-screen"><div class="pairing-card">
      <img src="/assets/nexora-icon.svg" style="width:56px;height:56px;margin-bottom:10px" />
      <h2 style="margin:4px 0">Pair This Device with Nexora</h2>
      <p class="small muted">This Nexora host requires one-time approval from the Linux desktop for LAN browsers. Once approved, this device stays trusted persistently.</p>
      <div class="field" style="text-align:left;margin:16px 0"><label>Device Name</label><input class="input" id="pr-name" placeholder="My Android Phone / Laptop" /></div>
      <button class="btn primary" style="width:100%" id="pr-submit">Request Pairing</button>
    </div></div>`;
  ov.querySelector('#pr-submit').onclick = async () => {
    await api('/api/auth/pair-request', { json: { device_name: ov.querySelector('#pr-name').value.trim() } });
    showPairingOverlay();
  };
}

function showPairingBanner(device) {
  const banner = document.getElementById('pair-banner');
  banner.classList.remove('hidden');
  banner.innerHTML = `
    <strong>Pairing Request:</strong> ${esc(device.name)} (${esc(device.ip_address)}) · Code <span class="mono" style="font-weight:800">${esc(device.pairing_code)}</span>
    <span class="spacer"></span>
    <button class="btn sm primary" id="pb-yes">Approve</button>
    <button class="btn sm danger" id="pb-no">Deny</button>
  `;
  banner.querySelector('#pb-yes').onclick = async () => {
    await api(`/api/devices/${device.id}/approve`, { method: 'POST' });
    banner.classList.add('hidden');
    toast('Device approved', device.name, 'success');
  };
  banner.querySelector('#pb-no').onclick = async () => {
    await api(`/api/devices/${device.id}/deny`, { method: 'POST' });
    banner.classList.add('hidden');
  };
}

let wsRetryMs = 1500;
let wsInstance = null;
let wsReconnectTimer = null;

function connectWebSocket() {
  if (wsReconnectTimer) { clearTimeout(wsReconnectTimer); wsReconnectTimer = null; }
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  wsInstance = ws;
  ws.onopen = () => {
    wsRetryMs = 1500;
    if (ctx.wsOffline) { ctx.wsOffline = false; renderShell(); }
  };
  ws.onerror = () => {
    try { ws.close(); } catch { /* ignore */ }
  };
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    const { type, payload } = msg;
    if (type === 'theme_updated') {
      ctx.theme = payload.theme;
      applyTheme(payload.theme, payload.palette);
    } else if (type === 'simulation_changed') {
      ctx.simMode = Boolean(payload.enabled);
      renderShell();
    } else if (type === 'pairing_requested' && payload?.device) {
      showPairingBanner(payload.device);
      sendDesktopNotify('Nexora Pairing Request', `${payload.device.name} (code ${payload.device.pairing_code})`, 'settings');
    } else if (type === 'notification' && payload) {
      ctx.unread++;
      renderShell();
      toast(payload.title, payload.message, payload.level, () => ctx.navigate(payload.target_view || 'dashboard'));
      sendDesktopNotify(payload.title, payload.message, payload.target_view || 'dashboard');
    } else {
      const refreshMap = {
        transfer_updated: ['transfers', 'dashboard'],
        quickinstall_updated: ['quickinstall', 'dashboard'],
        connection_status: ['dashboard', 'ftpdll'],
        library_updated: ['games', 'dashboard'],
        storage_updated: ['storage', 'dashboard'],
        dashlaunch_updated: ['dashlaunch', 'dashboard'],
        skins_updated: ['skins'],
        dashboard_layout_updated: ['dashboard'],
        settings_updated: ['settings', 'quickinstall'],
      };
      if (refreshMap[type]?.includes(ctx.currentView)) {
        // Avoid interrupting active typing in inputs/textareas
        const tag = (document.activeElement?.tagName || '').toLowerCase();
        if (!['input', 'textarea', 'select'].includes(tag)) renderCurrentView();
      }
    }
    if (eventListeners[type]) eventListeners[type](payload);
  };
  ws.onclose = () => {
    if (!ctx.wsOffline) { ctx.wsOffline = true; renderShell(); }
    wsReconnectTimer = setTimeout(connectWebSocket, wsRetryMs);
    wsRetryMs = Math.min(10000, Math.round(wsRetryMs * 1.6));
  };
}

window.addEventListener('online', () => { wsRetryMs = 1500; connectWebSocket(); });
window.addEventListener('offline', () => { ctx.wsOffline = true; renderShell(); });

async function bootAuthenticated() {
  const [thRes, h, n] = await Promise.all([
    api('/api/theme'),
    api('/api/health'),
    api('/api/notifications?limit=1'),
  ]);
  ctx.theme = thRes.theme;
  ctx.simMode = Boolean(h.simulation_mode);
  ctx.unread = n.unread_count || 0;
  applyTheme(thRes.theme, thRes.palette);

  const hash = window.location.hash.replace('#', '').trim();
  if (hash && FLAT_NAV.some((x) => x.id === hash)) ctx.currentView = hash;
  renderShell();
  await renderCurrentView();
  connectWebSocket();

  // Check if host desktop has pending pairing requests
  if (ctx.session.is_loopback) {
    try {
      const devs = await api('/api/devices');
      const pend = (devs.devices || []).find((d) => d.status === 'pending');
      if (pend) showPairingBanner(pend);
    } catch { /* ignore */ }
  }
}

async function init() {
  if ('serviceWorker' in navigator && !location.hostname.startsWith('file')) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
    navigator.serviceWorker.addEventListener('message', (e) => {
      if (e.data?.type === 'navigate' && e.data.view) ctx.navigate(e.data.view);
    });
  }
  window.addEventListener('nexora:auth-required', showPairingOverlay);
  window.addEventListener('hashchange', () => {
    const h = window.location.hash.replace('#', '').trim();
    if (h && h !== ctx.currentView && FLAT_NAV.some((x) => x.id === h)) {
      ctx.currentView = h;
      renderShell();
      renderCurrentView();
    }
  });
  ctx.session = await api('/api/auth/session');
  if (!ctx.session.authenticated) {
    await showPairingOverlay();
    return;
  }
  await bootAuthenticated();
}

init();
