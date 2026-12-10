"""Starsift Mission Control — FastAPI dashboard reading directly from the Archil disk."""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, Response

from starsift.sandbox import ObservatoryBackend

DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Starsift — TESS Exoplanet Hunter on Archil</title>
  <style>
    :root {
      --bg: #070b14;
      --panel: #0f172a;
      --panel-2: #162036;
      --border: #1e293b;
      --text: #e2e8f0;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --gold: #fbbf24;
      --mint: #34d399;
      --coral: #fb7185;
      --purple: #a78bfa;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: radial-gradient(circle at 20% 0%, #111c3a 0%, var(--bg) 55%);
      color: var(--text);
      min-height: 100vh;
    }
    header {
      padding: 20px 28px;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      background: rgba(7, 11, 20, 0.85);
      backdrop-filter: blur(8px);
      position: sticky;
      top: 0;
      z-index: 10;
    }
    .brand { display: flex; align-items: center; gap: 12px; }
    .brand h1 { margin: 0; font-size: 20px; letter-spacing: 0.04em; }
    .brand span { color: var(--accent); font-size: 12px; text-transform: uppercase; letter-spacing: 0.12em; }
    .badges { display: flex; gap: 8px; flex-wrap: wrap; }
    .badge {
      font-size: 12px; padding: 5px 10px; border-radius: 999px;
      background: var(--panel-2); border: 1px solid var(--border); color: var(--muted);
    }
    .badge strong { color: var(--text); }
    main { max-width: 1380px; margin: 0 auto; padding: 24px 28px 60px; display: grid; gap: 20px; }
    .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; }
    .card {
      background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px;
    }
    .stat-label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); }
    .stat-value { font-size: 28px; font-weight: 700; margin-top: 4px; color: var(--text); }
    .stat-value.mint { color: var(--mint); }
    .stat-value.gold { color: var(--gold); }
    .stat-value.accent { color: var(--accent); }
    h2 { margin: 0 0 12px; font-size: 15px; letter-spacing: 0.04em; text-transform: uppercase; color: var(--muted); }
    table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
    th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-size: 11.5px; text-transform: uppercase; letter-spacing: 0.06em; }
    tr.clickable { cursor: pointer; transition: background 0.12s; }
    tr.clickable:hover, tr.selected { background: rgba(56, 189, 248, 0.09); }
    .pill {
      display: inline-block; padding: 3px 8px; border-radius: 6px; font-size: 11.5px; font-weight: 600;
    }
    .pill.planet { background: rgba(52, 211, 153, 0.16); color: var(--mint); border: 1px solid rgba(52, 211, 153, 0.35); }
    .pill.eb { background: rgba(251, 113, 133, 0.16); color: var(--coral); border: 1px solid rgba(251, 113, 133, 0.35); }
    .pill.flare { background: rgba(251, 191, 36, 0.16); color: var(--gold); border: 1px solid rgba(251, 191, 36, 0.35); }
    .pill.var { background: rgba(167, 139, 250, 0.16); color: var(--purple); border: 1px solid rgba(167, 139, 250, 0.35); }
    .pill.quiet { background: rgba(148, 163, 184, 0.14); color: var(--muted); border: 1px solid rgba(148, 163, 184, 0.25); }
    .grid-2 { display: grid; grid-template-columns: 1.35fr 1fr; gap: 20px; }
    @media (max-width: 980px) { .grid-2 { grid-template-columns: 1fr; } }
    .plot-img { width: 100%; border-radius: 10px; border: 1px solid var(--border); background: #0b1020; }
    .summary-box {
      margin-top: 12px; padding: 14px; border-radius: 8px; background: var(--panel-2);
      border: 1px solid var(--border); line-height: 1.55; font-size: 14px;
    }
    .sandbox-list { display: grid; gap: 8px; max-height: 290px; overflow-y: auto; }
    .sb-item {
      padding: 10px 12px; border-radius: 8px; background: var(--panel-2);
      border: 1px solid var(--border); font-size: 12.5px; display: flex; justify-content: space-between; gap: 10px;
    }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
    .search-row { display: flex; gap: 8px; margin-bottom: 10px; }
    input[type="text"] {
      flex: 1; background: #0b1222; border: 1px solid var(--border); color: var(--text);
      padding: 8px 12px; border-radius: 8px; font-size: 13.5px;
    }
    button {
      background: var(--accent); color: #04101f; border: none; padding: 8px 14px;
      border-radius: 8px; font-weight: 700; cursor: pointer;
    }
    .log-list { max-height: 240px; overflow-y: auto; font-size: 12.5px; display: grid; gap: 6px; }
    .log-item { padding: 6px 10px; border-radius: 6px; background: #0b1222; border: 1px solid #172033; }
    .log-phase { color: var(--accent); font-weight: 700; text-transform: uppercase; margin-right: 8px; font-size: 11px; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <div>
        <h1>STARSIFT MISSION CONTROL</h1>
        <span>Autonomous TESS Exoplanet &amp; Star Hunter on Archil</span>
      </div>
    </div>
    <div class="badges" id="header-badges"></div>
  </header>

  <main>
    <section class="stats" id="stats-grid"></section>

    <section class="card">
      <h2>Discovered Stars &amp; Exoplanet Candidates (Click a Star for Diagnostic Plot)</h2>
      <div style="overflow-x:auto;">
        <table>
          <thead>
            <tr>
              <th>Star</th>
              <th>TIC ID</th>
              <th>Disposition</th>
              <th>Period (d)</th>
              <th>Depth (ppm)</th>
              <th>Est. Radius</th>
              <th>SDE</th>
              <th>Vetting</th>
              <th>Archil Fork</th>
            </tr>
          </thead>
          <tbody id="results-body"></tbody>
        </table>
      </div>
    </section>

    <section class="grid-2">
      <div class="card">
        <h2 id="detail-title">Diagnostic Light Curve &amp; BLS Transit Fit</h2>
        <div id="detail-panel">Select a star above to inspect its TESS photometry, BLS periodogram, and odd/even vetting.</div>
      </div>

      <div style="display:grid; gap:20px; align-content:start;">
        <div class="card">
          <h2>Archil Firecracker Sandbox Fleet &amp; Forks</h2>
          <div class="sandbox-list" id="sandbox-list"></div>
        </div>

        <div class="card">
          <h2>Archil Disk Parallel Grep</h2>
          <div class="search-row">
            <input id="grep-input" type="text" placeholder="Search dossiers (e.g. EXOPLANET, flare, secondary, SDE)..." />
            <button onclick="runGrep()">Grep Disk</button>
          </div>
          <div class="log-list" id="grep-results"></div>
        </div>
      </div>
    </section>

    <section class="card">
      <h2>Autonomous Agent Timeline</h2>
      <div class="log-list" id="event-log"></div>
    </section>
  </main>

  <script>
    let report = null;

    function pillClass(disp) {
      if (disp.includes('EXOPLANET')) return 'planet';
      if (disp.includes('BINARY')) return 'eb';
      if (disp.includes('FLARE')) return 'flare';
      if (disp.includes('VARIABLE')) return 'var';
      return 'quiet';
    }

    function selectStar(idx) {
      if (!report || !report.results[idx]) return;
      const r = report.results[idx];
      document.querySelectorAll('#results-body tr').forEach((tr, i) => {
        tr.classList.toggle('selected', i === idx);
      });
      document.getElementById('detail-title').textContent =
        `${r.target.name} (TIC ${r.target.tic_id}) — ${r.disposition.replaceAll('_', ' ')}`;
      const t = r.transit;
      const v = r.vetting;
      const flags = v && v.vetting_flags && v.vetting_flags.length
        ? v.vetting_flags.join(', ')
        : 'All automated vetting checks passed';
      const aiBlock = r.custom_script_output
        ? `<div style="margin-top:8px;color:#34d399;font-size:12.5px;" class="mono"><strong>Air-Gapped AI Verification (${r.custom_script_path || 'verify_candidate.py'}):</strong> ${r.custom_script_output}</div>`
        : '';
      document.getElementById('detail-panel').innerHTML = `
        <img class="plot-img" src="/api/plot/${r.target.tic_id}" alt="TESS Diagnostic Plot" />
        <div style="margin-top:10px;display:flex;gap:8px;align-items:center;">
          <button onclick="sharePlot(${r.target.tic_id})">Generate Archil Share Link (disk.share)</button>
          <span id="share-status" class="mono" style="font-size:12px;color:#94a3b8;"></span>
        </div>
        <div class="summary-box">
          <div><strong>Astrophysicist Assessment:</strong> ${r.agent_summary || '—'}</div>
          ${r.deep_dive_notes ? `<div style="margin-top:8px;color:#38bdf8;"><strong>Specialist Deep-Dive Fork:</strong> ${r.deep_dive_notes}</div>` : ''}
          ${aiBlock}
          <div style="margin-top:8px;font-size:12.5px;color:#94a3b8;">
            <strong>Source:</strong> ${r.data_source} (Sector ${r.sector_used ?? '—'}, ${r.num_points.toLocaleString()} cadences) &nbsp;|&nbsp;
            <strong>Vetting:</strong> ${flags}
          </div>
        </div>
      `;
    }

    async function sharePlot(ticId) {
      const st = document.getElementById('share-status');
      st.textContent = 'Generating presigned Archil URL...';
      const res = await fetch('/api/share/' + ticId);
      const data = await res.json();
      if (data.url) {
        st.innerHTML = `<a href="${data.url}" target="_blank" style="color:#38bdf8;">${data.url.slice(0, 72)}...</a>`;
      } else {
        st.textContent = 'Share URL unavailable on this backend.';
      }
    }

    async function runGrep() {
      const q = document.getElementById('grep-input').value.trim();
      if (!q) return;
      const res = await fetch('/api/grep?q=' + encodeURIComponent(q));
      const data = await res.json();
      const el = document.getElementById('grep-results');
      if (!data.matches.length) {
        el.innerHTML = '<div class="log-item" style="color:#94a3b8;">No matches found on Archil disk.</div>';
        return;
      }
      el.innerHTML = data.matches.slice(0, 25).map(m =>
        `<div class="log-item"><span class="mono" style="color:#38bdf8;">${m.path}:${m.line_number}</span> ${m.line}</div>`
      ).join('');
    }

    async function load() {
      const res = await fetch('/api/report');
      if (!res.ok) {
        document.getElementById('results-body').innerHTML =
          '<tr><td colspan="9" style="color:#94a3b8;">No hunt report found on disk yet. Run <code>starsift hunt</code> first.</td></tr>';
        return;
      }
      report = await res.json();

      document.getElementById('header-badges').innerHTML = `
        <span class="badge">Backend: <strong>${report.backend.toUpperCase()}</strong></span>
        <span class="badge">Disk: <strong class="mono">${report.disk_id}</strong></span>
        <span class="badge">Region: <strong>${report.region}</strong></span>
        <span class="badge">Brain: <strong>${report.llm_provider}</strong></span>
      `;

      const planets = report.results.filter(r => r.disposition.includes('EXOPLANET')).length;
      const forks = report.sandboxes.filter(s => s.parent_id).length;
      const topSde = report.results.reduce((m, r) => Math.max(m, r.transit ? r.transit.sde : 0), 0);

      const baseStr = report.base_setup_seconds != null ? report.base_setup_seconds.toFixed(1) + 's' : '—';
      const forkStr = report.avg_fork_ms != null ? Math.round(report.avg_fork_ms) + ' ms' : '—';
      const speedupStr = report.fork_speedup_x != null ? report.fork_speedup_x.toFixed(1) + '×' : '—';

      document.getElementById('stats-grid').innerHTML = `
        <div class="card"><div class="stat-label">Stars Analyzed</div><div class="stat-value">${report.results.length}</div></div>
        <div class="card"><div class="stat-label">Exoplanet Candidates</div><div class="stat-value mint">${planets}</div></div>
        <div class="card"><div class="stat-label">Top BLS SDE</div><div class="stat-value gold">${topSde.toFixed(2)}</div></div>
        <div class="card"><div class="stat-label">Sandboxes Forked</div><div class="stat-value accent">${forks}</div></div>
        <div class="card"><div class="stat-label">Base Cold Setup</div><div class="stat-value">${baseStr}</div></div>
        <div class="card"><div class="stat-label">Avg Fork Time</div><div class="stat-value mint">${forkStr}</div></div>
        <div class="card"><div class="stat-label">Fork Speedup</div><div class="stat-value gold">${speedupStr}</div></div>
      `;

      document.getElementById('results-body').innerHTML = report.results.map((r, idx) => {
        const t = r.transit;
        const v = r.vetting;
        return `
          <tr class="clickable" onclick="selectStar(${idx})">
            <td><strong>${r.target.name}</strong></td>
            <td class="mono">${r.target.tic_id}</td>
            <td><span class="pill ${pillClass(r.disposition)}">${r.disposition.replaceAll('_', ' ')}</span></td>
            <td class="mono">${t ? t.period_days.toFixed(4) : '—'}</td>
            <td class="mono">${t ? t.depth_ppm.toFixed(0) : '—'}</td>
            <td class="mono">${t ? t.planet_radius_rearth.toFixed(2) + ' R⊕' : '—'}</td>
            <td class="mono"><strong>${t ? t.sde.toFixed(2) : '—'}</strong></td>
            <td>${v ? (v.passed_vetting ? '✅ PASS' : '⚠️ FLAG') : '—'}</td>
            <td class="mono" style="color:#94a3b8;">${r.sandbox_id ? r.sandbox_id.slice(0, 18) : '—'}</td>
          </tr>
        `;
      }).join('');

      document.getElementById('sandbox-list').innerHTML = report.sandboxes.map(s => `
        <div class="sb-item">
          <div>
            <div><strong>${s.name}</strong> <span style="color:#94a3b8;">(${s.role})</span></div>
            <div class="mono" style="color:#64748b;font-size:11.5px;">${s.sandbox_id}${s.parent_id ? ' ← ' + s.parent_id : ''}</div>
          </div>
          <div style="text-align:right;">
            <div style="color:#38bdf8;font-weight:600;">${s.status}</div>
            <div style="color:#94a3b8;font-size:11px;">fw: ${s.firewall_mode}</div>
          </div>
        </div>
      `).join('');

      document.getElementById('event-log').innerHTML = report.events.map(e => `
        <div class="log-item"><span class="log-phase">${e.phase}</span>${e.message}</div>
      `).join('');

      if (report.results.length > 0) selectStar(0);
    }
    load();
  </script>
</body>
</html>
"""


def create_dashboard_app(backend: ObservatoryBackend) -> FastAPI:
    app = FastAPI(title="Starsift Mission Control", version="0.1.0")

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(DASHBOARD_HTML)

    @app.get("/api/report")
    def get_report() -> dict[str, Any]:
        if not backend.exists("latest_hunt.json"):
            raise HTTPException(status_code=404, detail="No hunt report found on disk")
        return json.loads(backend.get_bytes("latest_hunt.json").decode("utf-8"))

    @app.get("/api/plot/{tic_id}")
    def get_plot(tic_id: int) -> Response:
        key = f"results/tic_{tic_id}/diagnostic.png"
        if not backend.exists(key):
            raise HTTPException(status_code=404, detail=f"Plot not found for TIC {tic_id}")
        return Response(content=backend.get_bytes(key), media_type="image/png")

    @app.get("/api/dossier/{tic_id}")
    def get_dossier(tic_id: int) -> dict[str, str]:
        key = f"results/tic_{tic_id}/dossier.md"
        if not backend.exists(key):
            raise HTTPException(status_code=404, detail=f"Dossier not found for TIC {tic_id}")
        return {"tic_id": str(tic_id), "markdown": backend.get_bytes(key).decode("utf-8")}

    @app.get("/api/grep")
    def grep_disk(q: str = Query(..., min_length=1)) -> dict[str, Any]:
        matches = backend.grep_disk("results", q)
        return {"query": q, "matches": matches}

    @app.get("/api/share/{tic_id}")
    def share_plot(tic_id: int) -> dict[str, Any]:
        key = f"results/tic_{tic_id}/diagnostic.png"
        if not backend.exists(key):
            raise HTTPException(status_code=404, detail=f"Plot not found for TIC {tic_id}")
        url = backend.share_url(key, expires_in=3600)
        return {"tic_id": tic_id, "key": key, "url": url}

    return app
