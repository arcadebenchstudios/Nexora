export function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function fmtBytes(bytes) {
  if (bytes === null || bytes === undefined || Number.isNaN(Number(bytes))) return '—';
  const n = Number(bytes);
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let val = n / 1024;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${val.toFixed(val >= 100 ? 0 : 1)} ${units[i]}`;
}

export function fmtSpeed(bps) {
  if (!bps || bps <= 0) return '0 B/s';
  return `${fmtBytes(bps)}/s`;
}

export function fmtDuration(sec) {
  if (sec === null || sec === undefined || sec < 0 || !Number.isFinite(sec)) return '—';
  const s = Math.round(sec);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

export function fmtTime(ts) {
  if (!ts) return 'Never';
  const d = new Date(ts * 1000);
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export function fmtRelative(ts) {
  if (!ts) return 'Never';
  const diff = Math.max(0, Date.now() / 1000 - ts);
  if (diff < 60) return `${Math.floor(diff)}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

export async function api(url, opts = {}) {
  const fetchOpts = { credentials: 'include', ...opts };
  if (opts.json !== undefined) {
    fetchOpts.method = opts.method || 'POST';
    fetchOpts.headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
    fetchOpts.body = JSON.stringify(opts.json);
    delete fetchOpts.json;
  }
  const resp = await fetch(url, fetchOpts);
  if (resp.status === 401) {
    window.dispatchEvent(new CustomEvent('nexora:auth-required'));
    throw new Error('Device pairing required.');
  }
  const ctype = resp.headers.get('content-type') || '';
  const data = ctype.includes('application/json') ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const msg = typeof data === 'object' ? (data.detail || data.error || JSON.stringify(data)) : data;
    throw new Error(msg || `HTTP ${resp.status}`);
  }
  return data;
}

export function toast(title, message = '', level = 'info', onClick = null) {
  const root = document.getElementById('toast-root');
  if (!root) return;
  const el = document.createElement('div');
  el.className = `toast ${level}`;
  el.innerHTML = `<div style="font-weight:700;font-size:13px">${esc(title)}</div>${message ? `<div class="xs muted" style="margin-top:2px">${esc(message)}</div>` : ''}`;
  el.addEventListener('click', () => {
    if (onClick) onClick();
    el.remove();
  });
  root.appendChild(el);
  setTimeout(() => el.remove(), 5000);
}

export function closeModal() {
  const root = document.getElementById('modal-root');
  if (root) root.innerHTML = '';
}

export function openModal(title, bodyHtml, { wide = false, onMount = null } = {}) {
  const root = document.getElementById('modal-root');
  if (!root) return;
  root.innerHTML = `
    <div class="modal-backdrop" id="nx-modal-bg">
      <div class="modal-card ${wide ? 'wide' : ''}">
        <div class="row" style="margin-bottom:14px">
          <div style="font-size:18px;font-weight:700;margin-right:auto">${esc(title)}</div>
          <button class="btn icon-only" id="nx-modal-close" title="Close">✕</button>
        </div>
        <div id="nx-modal-body">${bodyHtml}</div>
      </div>
    </div>
  `;
  root.querySelector('#nx-modal-close').onclick = closeModal;
  root.querySelector('#nx-modal-bg').addEventListener('click', (e) => {
    if (e.target.id === 'nx-modal-bg') closeModal();
  });
  if (onMount) onMount(root.querySelector('#nx-modal-body'));
}

export function confirmDialog(title, message, confirmLabel = 'Confirm', danger = true) {
  return new Promise((resolve) => {
    openModal(
      title,
      `<p class="muted" style="margin-top:0">${esc(message)}</p>
       <div class="row" style="justify-content:flex-end;margin-top:18px">
         <button class="btn tonal" id="cfm-no">Cancel</button>
         <button class="btn ${danger ? 'danger' : 'primary'}" id="cfm-yes">${esc(confirmLabel)}</button>
       </div>`,
      {
        onMount: (el) => {
          el.querySelector('#cfm-no').onclick = () => { closeModal(); resolve(false); };
          el.querySelector('#cfm-yes').onclick = () => { closeModal(); resolve(true); };
        },
      }
    );
  });
}

export function applyTheme(theme, palette) {
  const root = document.documentElement;
  if (palette && palette.tokens) {
    const t = palette.tokens;
    const map = {
      primary: '--md-primary',
      on_primary: '--md-on-primary',
      primary_container: '--md-primary-container',
      on_primary_container: '--md-on-primary-container',
      secondary: '--md-secondary',
      on_secondary: '--md-on-secondary',
      secondary_container: '--md-secondary-container',
      on_secondary_container: '--md-on-secondary-container',
      tertiary: '--md-tertiary',
      on_tertiary: '--md-on-tertiary',
      tertiary_container: '--md-tertiary-container',
      on_tertiary_container: '--md-on-tertiary-container',
      surface: '--md-surface',
      surface_dim: '--md-surface-dim',
      surface_container_lowest: '--md-surface-container-lowest',
      surface_container_low: '--md-surface-container-low',
      surface_container: '--md-surface-container',
      surface_container_high: '--md-surface-container-high',
      surface_container_highest: '--md-surface-container-highest',
      on_surface: '--md-on-surface',
      on_surface_variant: '--md-on-surface-variant',
      outline: '--md-outline',
      outline_variant: '--md-outline-variant',
    };
    for (const [k, cssVar] of Object.entries(map)) {
      if (t[k]) root.style.setProperty(cssVar, t[k]);
    }
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme && t.primary_container) metaTheme.setAttribute('content', t.primary_container);
  }
  if (theme) {
    if (theme.custom_primary) root.style.setProperty('--md-primary', theme.custom_primary);
    if (theme.custom_secondary) root.style.setProperty('--md-secondary', theme.custom_secondary);
    if (theme.custom_tertiary) root.style.setProperty('--md-tertiary', theme.custom_tertiary);
    root.dataset.density = theme.density || 'comfortable';
    root.dataset.surface = theme.surface_style || 'elevated';
    root.dataset.motion = theme.reduced_motion ? 'reduced' : 'normal';
    root.style.colorScheme = theme.mode === 'light' ? 'light' : 'dark';
    const r = Number(theme.corner_radius ?? 18);
    root.style.setProperty('--nx-radius', `${r}px`);
    root.style.setProperty('--nx-radius-sm', `${Math.max(6, Math.round(r * 0.66))}px`);
    if (theme.mode === 'light') {
      root.style.setProperty('--md-success', '#15803d');
      root.style.setProperty('--md-success-container', '#dcfce7');
      root.style.setProperty('--md-warning', '#a16207');
      root.style.setProperty('--md-warning-container', '#fef9c3');
      root.style.setProperty('--md-error', '#b91c1c');
      root.style.setProperty('--md-error-container', '#fee2e2');
      root.style.setProperty('--md-info', '#1d4ed8');
      root.style.setProperty('--md-info-container', '#dbeafe');
    } else {
      root.style.setProperty('--md-success', '#86efac');
      root.style.setProperty('--md-success-container', '#143a24');
      root.style.setProperty('--md-warning', '#fde047');
      root.style.setProperty('--md-warning-container', '#3f310d');
      root.style.setProperty('--md-error', '#f2b8b5');
      root.style.setProperty('--md-error-container', '#8c1d18');
      root.style.setProperty('--md-info', '#93c5fd');
      root.style.setProperty('--md-info-container', '#173054');
    }
  }
}

export function isNativeLinux() {
  return Boolean(window.nexoraNative && window.nexoraNative.isNative);
}

export function pickLocalFolder(title = 'Select Folder') {
  return new Promise((resolve) => {
    if (!isNativeLinux()) return resolve(null);
    window._nxNativePickCb = (res) => resolve(res || null);
    window.nexoraNative.pickFolder(title);
  });
}

export function sendDesktopNotify(title, body, view = 'dashboard') {
  if (isNativeLinux()) {
    window.nexoraNative.notify(title, body, view);
    return;
  }
  if ('Notification' in window && Notification.permission === 'granted') {
    const n = new Notification(title, { body, icon: '/assets/nexora-icon.svg', data: { view } });
    n.onclick = () => {
      window.focus();
      window.location.hash = view;
      n.close();
    };
  }
}
