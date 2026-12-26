import { api, confirmDialog, esc, toast } from '../utils.js';
import { icon } from '../icons.js';

let rawOutput = '';

export async function renderFtpdll(root, ctx) {
  const data = await api('/api/console/config');
  const cfg = data.config;
  const st = data.status;

  root.innerHTML = `
    <div class="grid-2" style="margin-bottom:16px">
      <section class="card">
        <div class="card-header">
          <div class="card-title">Connection Configuration</div>
          <span class="pill ${st.connected ? 'ok' : 'err'}">${st.connected ? 'Connected' : 'Disconnected'}</span>
        </div>
        <div class="stack">
          <div class="grid-2">
            <div class="field"><label>Console Name</label><input class="input" id="fc-name" value="${esc(cfg.name)}" /></div>
            <div class="field"><label>Xbox 360 LAN IP</label><input class="input mono" id="fc-host" placeholder="192.168.0.100" value="${esc(cfg.host)}" /></div>
          </div>
          <div class="nav-group-label" style="padding-left:0">FTPDLL (Primary Persistent Plugin — Default Port 7564)</div>
          <div class="grid-3">
            <div class="field"><label>Port</label><input class="input" type="number" id="fc-fp" value="${cfg.ftpdll_port}" /></div>
            <div class="field"><label>User</label><input class="input" id="fc-fu" value="${esc(cfg.ftpdll_user)}" /></div>
            <div class="field"><label>Password</label><input class="input" type="password" id="fc-fpw" placeholder="${cfg.ftpdll_pass_set ? '•••• (unchanged)' : ''}" /></div>
          </div>
          <label class="switch small"><input type="checkbox" id="fc-fpasv" ${cfg.ftpdll_passive ? 'checked' : ''} /> Use Passive mode (leave OFF for standard Active-mode FTPDLL)</label>
          <div class="nav-group-label" style="padding-left:0">Aurora FTP (Optional Fast Transfers — Default Port 21)</div>
          <div class="grid-3">
            <div class="field"><label>Port</label><input class="input" type="number" id="fc-ap" value="${cfg.aurora_ftp_port}" /></div>
            <div class="field"><label>User</label><input class="input" id="fc-au" value="${esc(cfg.aurora_ftp_user)}" /></div>
            <div class="field"><label>Password</label><input class="input" type="password" id="fc-apw" placeholder="${cfg.aurora_ftp_pass_set ? '•••• (unchanged)' : ''}" /></div>
          </div>
          <div class="nav-group-label" style="padding-left:0">Aurora NOVA REST API (Game Launching &amp; Temps — Port 9999)</div>
          <div class="grid-3">
            <div class="field"><label>Port</label><input class="input" type="number" id="fc-np" value="${cfg.nova_port}" /></div>
            <div class="field"><label>User</label><input class="input" id="fc-nu" value="${esc(cfg.nova_user)}" /></div>
            <div class="field"><label>Password</label><input class="input" type="password" id="fc-npw" placeholder="${cfg.nova_pass_set ? '•••• (unchanged)' : ''}" /></div>
          </div>
          <div class="row">
            <button class="btn primary sm" id="fc-save">Save Config</button>
            <button class="btn tonal sm" id="fc-probe">${icon('refresh')} Test Connectivity</button>
            <button class="btn tonal sm" id="fc-browse">${icon('files')} File Manager</button>
          </div>
        </div>
      </section>

      <div class="stack" style="gap:16px">
        <section class="card">
          <div class="card-header">
            <div class="card-title">Live Server Capabilities</div>
            <label class="switch small"><input type="checkbox" id="fc-sim" ${cfg.simulation_mode ? 'checked' : ''} /> Simulation Mode</label>
          </div>
          <p class="xs muted" style="margin-top:0">Simulation Mode launches an opt-in local mock Xbox 360 so you can test Nexora without console hardware. It is always clearly badged and never presented as real console verification.</p>
          <div class="stack small">
            <div class="row"><strong>FTPDLL</strong><span class="spacer"></span><span class="pill ${st.ftpdll.available ? 'ok' : 'err'}">${st.ftpdll.available ? `${st.ftpdll.latency_ms} ms` : esc(st.ftpdll.error || 'Offline')}</span></div>
            ${st.ftpdll.available ? `<div class="xs mono muted">${esc(st.ftpdll.capabilities.banner || '')}<br/>SYST: ${esc(st.ftpdll.capabilities.syst || '—')} · Drives: ${esc((st.ftpdll.capabilities.drives || []).join(', ') || '—')}</div>` : ''}
            <div class="row"><strong>Aurora FTP</strong><span class="spacer"></span><span class="pill ${st.aurora_ftp.available ? 'ok' : 'warn'}">${st.aurora_ftp.available ? `${st.aurora_ftp.latency_ms} ms` : esc(st.aurora_ftp.error || 'Offline')}</span></div>
            <div class="row"><strong>Aurora NOVA</strong><span class="spacer"></span><span class="pill ${st.nova.available ? 'ok' : 'warn'}">${st.nova.available ? `Running: ${esc(st.nova.running_title?.name || 'Aurora')}` : esc(st.nova.error || 'Offline')}</span></div>
          </div>
          <div class="row" style="margin-top:14px">
            <button class="btn tonal sm" id="fc-ret-aurora">Return to Aurora</button>
            <button class="btn danger sm" data-pwr="reboot">${icon('power')} Reboot</button>
            <button class="btn danger sm" data-pwr="shutdown">Shutdown</button>
          </div>
        </section>

        <section class="card">
          <div class="card-title" style="margin-bottom:8px">Safe Raw FTP Command Console</div>
          <div class="row" style="margin-bottom:8px">
            <select id="fc-raw-m" style="width:120px"><option value="ftpdll">FTPDLL</option><option value="aurora_ftp">Aurora FTP</option></select>
            <input class="input mono xs" id="fc-raw-cmd" placeholder="SYST, FEAT, PWD, NOOP…" style="flex:1" />
            <button class="btn primary sm" id="fc-raw-send">Send</button>
          </div>
          <pre class="diff-box" style="min-height:90px">${esc(rawOutput || 'Responses appear here. Destructive commands require explicit confirmation.')}</pre>
        </section>
      </div>
    </div>
  `;

  root.querySelector('#fc-save').onclick = async () => {
    await api('/api/console/config', {
      method: 'PUT',
      json: {
        name: root.querySelector('#fc-name').value.trim(),
        host: root.querySelector('#fc-host').value.trim(),
        ftpdll_port: Number(root.querySelector('#fc-fp').value) || 7564,
        ftpdll_user: root.querySelector('#fc-fu').value.trim(),
        ftpdll_pass: root.querySelector('#fc-fpw').value || '__KEEP__',
        ftpdll_passive: root.querySelector('#fc-fpasv').checked,
        aurora_ftp_port: Number(root.querySelector('#fc-ap').value) || 21,
        aurora_ftp_user: root.querySelector('#fc-au').value.trim(),
        aurora_ftp_pass: root.querySelector('#fc-apw').value || '__KEEP__',
        nova_port: Number(root.querySelector('#fc-np').value) || 9999,
        nova_user: root.querySelector('#fc-nu').value.trim(),
        nova_pass: root.querySelector('#fc-npw').value || '__KEEP__',
      },
    });
    toast('Saved connection config', '', 'success');
    await api('/api/console/probe', { method: 'POST' });
    renderFtpdll(root, ctx);
  };
  root.querySelector('#fc-probe').onclick = async () => {
    toast('Probing Xbox 360…', 'Testing FTPDLL, Aurora FTP, and NOVA', 'info');
    await api('/api/console/probe', { method: 'POST' });
    renderFtpdll(root, ctx);
  };
  root.querySelector('#fc-browse').onclick = () => ctx.navigate('files');
  root.querySelector('#fc-sim').onchange = async (e) => {
    await api('/api/console/simulation', { json: { enabled: e.target.checked } });
    toast(e.target.checked ? 'Simulation Mode ON' : 'Simulation Mode OFF', e.target.checked ? 'Virtual Xbox 360 started locally' : '', e.target.checked ? 'warning' : 'info');
    ctx.refreshChrome();
    setTimeout(() => renderFtpdll(root, ctx), 700);
  };
  root.querySelector('#fc-ret-aurora').onclick = async () => {
    if (!(await confirmDialog('Close Running Game & Return to Aurora?', 'Nexora will never terminate a running game without your approval. Proceed to launch Aurora so Aurora FTP becomes available?', 'Approve & Return', false))) return;
    try {
      await api('/api/console/return-to-aurora', { json: { approved: true } });
      toast('Returned to Aurora', '', 'success');
      renderFtpdll(root, ctx);
    } catch (err) { toast('Failed', err.message, 'error'); }
  };
  root.querySelectorAll('[data-pwr]').forEach((b) => {
    b.onclick = async () => {
      const act = b.dataset.pwr;
      if (!(await confirmDialog(`Confirm Console ${act.toUpperCase()}`, `Send ${act} command to your Xbox 360?`, act.toUpperCase()))) return;
      try {
        const res = await api('/api/console/power', { json: { action: act, confirmed: true } });
        toast('Command sent', res.response, 'success');
      } catch (err) { toast('Power action failed', err.message, 'error'); }
    };
  });
  root.querySelector('#fc-raw-send').onclick = async () => {
    const cmd = root.querySelector('#fc-raw-cmd').value.trim();
    if (!cmd) return;
    try {
      const res = await api('/api/ftpdll/raw', { json: { command: cmd, method: root.querySelector('#fc-raw-m').value } });
      rawOutput = `> ${cmd}\n${res.response}\n\n${rawOutput}`.slice(0, 4000);
      renderFtpdll(root, ctx);
    } catch (err) {
      rawOutput = `> ${cmd}\nERROR: ${err.message}\n\n${rawOutput}`.slice(0, 4000);
      renderFtpdll(root, ctx);
    }
  };
}
