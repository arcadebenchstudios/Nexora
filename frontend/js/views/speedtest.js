import { api, esc, fmtBytes, fmtSpeed, fmtTime, toast } from '../utils.js';
import { icon } from '../icons.js';

let liveSamples = [];
let latestResult = null;

function renderChartSvg(samples) {
  if (!samples.length) return '<div class="empty-state small">Run a benchmark to visualize live FTP throughput.</div>';
  const w = 720, h = 190, pad = 28;
  const maxBps = Math.max(1024, ...samples.map((s) => s.bps || 0));
  const up = samples.filter((s) => s.phase === 'upload');
  const dl = samples.filter((s) => s.phase === 'download');

  const pathFor = (arr) => {
    if (!arr.length) return '';
    return arr.map((s, i) => {
      const x = pad + (arr.length === 1 ? 0 : (i / (arr.length - 1)) * (w - pad * 2));
      const y = h - pad - ((s.bps || 0) / maxBps) * (h - pad * 2);
      return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
  };

  return `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:190px;display:block">
      <line x1="${pad}" y1="${h - pad}" x2="${w - pad}" y2="${h - pad}" stroke="var(--md-outline-variant)" />
      <line x1="${pad}" y1="${pad}" x2="${pad}" y2="${h - pad}" stroke="var(--md-outline-variant)" />
      <text x="${pad + 4}" y="${pad + 10}" fill="var(--md-on-surface-variant)" font-size="11">${esc(fmtSpeed(maxBps))}</text>
      <text x="${pad + 4}" y="${h - pad - 4}" fill="var(--md-on-surface-variant)" font-size="10">0 B/s</text>
      ${up.length ? `<path d="${pathFor(up)}" fill="none" stroke="var(--md-primary)" stroke-width="3" stroke-linejoin="round" />` : ''}
      ${dl.length ? `<path d="${pathFor(dl)}" fill="none" stroke="var(--md-tertiary)" stroke-width="3" stroke-linejoin="round" />` : ''}
    </svg>
    <div class="row xs muted" style="justify-content:center;gap:16px">
      <span style="color:var(--md-primary)">● Upload Throughput</span>
      <span style="color:var(--md-tertiary)">● Download Throughput</span>
    </div>`;
}

export async function renderSpeedtest(root, ctx) {
  const data = await api('/api/speedtest/history');
  const hist = data.history || [];
  const last = latestResult || hist[0] || null;
  if (!liveSamples.length && last?.samples?.length) liveSamples = last.samples;

  root.innerHTML = `
    <section class="card" style="margin-bottom:16px">
      <div class="card-header">
        <div class="card-title">Xbox 360 FTP Transfer Throughput Benchmark</div>
        <span class="pill info">Console ↔ Linux LAN</span>
      </div>
      <p class="xs muted" style="margin-top:0">Measures real FTP file transfer performance using a random temporary file inside <code>_nexora_speedtest</code> (automatically cleaned up afterward, even if interrupted).</p>
      <div class="row">
        <div class="field" style="width:120px"><label>Test Size (MB)</label><input class="input" type="number" id="spd-size" min="1" max="64" value="4" /></div>
        <div class="field" style="width:120px"><label>Target Drive</label>
          <select id="spd-dev"><option value="Hdd1:">Hdd1:</option><option value="Usb0:">Usb0:</option></select>
        </div>
        <div class="field" style="width:150px"><label>FTP Method</label>
          <select id="spd-method"><option value="ftpdll">FTPDLL (7564)</option><option value="aurora_ftp">Aurora FTP (21)</option></select>
        </div>
        <label class="switch small" style="margin-top:16px"><input type="checkbox" id="spd-dl" checked /> Include download test</label>
        <span class="spacer"></span>
        <button class="btn primary" id="spd-run" ${data.running ? 'disabled' : ''}>${icon('play')} ${data.running ? 'Benchmarking…' : 'Start Speed Test'}</button>
        ${data.running ? `<button class="btn danger sm" id="spd-cancel">Cancel</button>` : ''}
      </div>
    </section>

    <div class="grid-4" style="margin-bottom:16px">
      <div class="card"><div class="kpi-val">${last ? fmtSpeed(last.upload_avg_bps) : '—'}</div><div class="kpi-label">Avg Upload (${last ? last.upload_elapsed_sec + 's' : '—'})</div></div>
      <div class="card"><div class="kpi-val">${last ? fmtSpeed(last.upload_peak_bps) : '—'}</div><div class="kpi-label">Peak Upload</div></div>
      <div class="card"><div class="kpi-val">${last?.download_avg_bps ? fmtSpeed(last.download_avg_bps) : '—'}</div><div class="kpi-label">Avg Download (${last?.download_elapsed_sec ? last.download_elapsed_sec + 's' : '—'})</div></div>
      <div class="card"><div class="kpi-val">${last ? (last.cleanup_ok ? 'Clean' : 'Warn') : '—'}</div><div class="kpi-label">Temp Cleanup ${last?.is_simulation ? '· SIMULATION' : ''}</div></div>
    </div>

    <section class="card" style="margin-bottom:16px">
      <div class="card-title" style="margin-bottom:8px">Throughput Curve</div>
      <div id="spd-chart">${renderChartSvg(liveSamples)}</div>
    </section>

    <section class="card table-wrap">
      <div class="card-title" style="margin-bottom:10px">Benchmark Comparison History</div>
      ${!hist.length ? '<div class="empty-state small">No benchmarks recorded yet.</div>' : `
        <table class="nx-table">
          <thead><tr><th>Date</th><th>Method</th><th>Drive / Size</th><th>Upload Avg</th><th>Upload Peak</th><th>Download Avg</th><th>Cleanup</th></tr></thead>
          <tbody>
            ${hist.map((h) => `
              <tr>
                <td class="xs">${fmtTime(h.created_at)} ${h.is_simulation ? '<span class="pill warn">SIM</span>' : ''}</td>
                <td><span class="pill ${h.method === 'aurora_ftp' ? 'primary' : 'info'}">${esc(h.method.toUpperCase())}</span></td>
                <td class="xs">${esc(h.device)} · ${fmtBytes(h.file_size_bytes)}</td>
                <td><strong>${fmtSpeed(h.upload_avg_bps)}</strong></td>
                <td class="muted">${fmtSpeed(h.upload_peak_bps)}</td>
                <td><strong>${h.download_avg_bps ? fmtSpeed(h.download_avg_bps) : '—'}</strong></td>
                <td><span class="pill ${h.cleanup_ok ? 'ok' : 'err'}">${h.cleanup_ok ? 'Removed' : 'Check'}</span></td>
              </tr>`).join('')}
          </tbody>
        </table>`}
    </section>
  `;

  root.querySelector('#spd-run').onclick = async () => {
    liveSamples = [];
    const btn = root.querySelector('#spd-run');
    btn.disabled = true;
    btn.textContent = 'Running benchmark…';
    try {
      const res = await api('/api/speedtest/run', {
        json: {
          size_mb: Number(root.querySelector('#spd-size').value) || 4,
          device: root.querySelector('#spd-dev').value,
          method: root.querySelector('#spd-method').value,
          include_download: root.querySelector('#spd-dl').checked,
        },
      });
      latestResult = res;
      liveSamples = res.samples || [];
      if (!res.cleanup_ok) toast('Cleanup warning', res.cleanup_error, 'warning');
      else toast('Speed test finished', `UP ${fmtSpeed(res.upload_avg_bps)}`, 'success');
      renderSpeedtest(root, ctx);
    } catch (e) {
      toast('Speed test failed', e.message, 'error');
      renderSpeedtest(root, ctx);
    }
  };
  const cancelBtn = root.querySelector('#spd-cancel');
  if (cancelBtn) cancelBtn.onclick = () => api('/api/speedtest/cancel', { method: 'POST' });

  ctx.onEvent('speedtest_sample', (p) => {
    if (ctx.currentView !== 'speedtest') return;
    liveSamples.push(p.sample);
    const chart = document.getElementById('spd-chart');
    if (chart) chart.innerHTML = renderChartSvg(liveSamples);
  });
}
