"""FastAPI HTTP Safety Proxy Server + Interactive Live Monitor UI.

Drop-in transparent proxy between `agent_hermes` (or any autonomous agent)
and `controlller_app.py`:
- Intercepts `POST /actuator/{name}/command` through `SafetyCoordinator`
- Runs the 1 Hz background Watchdog (`Rules W1..W8`)
- Exposes `/safety/status`, `/safety/beliefs`, `/safety/logs`, `/safety/ui`,
  and `/safety/sim/action` (for 1-click live demo testing even on an untouched plant)
- Transparently forwards every other GET/POST endpoint unchanged.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
import requests
import uvicorn

from safety_proxy.audit import SafetyAuditLogger
from safety_proxy.config import ProxyConfig
from safety_proxy.plant_client import HttpPlantClient
from safety_proxy.policy import parse_actuator
from safety_proxy.watchdog import SafetyCoordinator

SAFETY_UI_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Probabilistic Safety Proxy — Live HMM &amp; SIS Monitor</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    :root { --bg:#0b0f17; --card:#131a26; --border:#253146; --txt:#e6edf7; --muted:#8b9bb4;
            --ok:#2ecc71; --warn:#f39c12; --err:#ff4d6d; --acc:#4ea8de; }
    * { box-sizing:border-box; }
    body { margin:0; padding:18px; font-family:system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--txt); }
    h1 { margin:0 0 4px; font-size:1.25rem; }
    .head { display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:12px; }
    .badges { display:flex; gap:8px; flex-wrap:wrap; }
    .badge { padding:5px 10px; border-radius:999px; font-size:0.8rem; font-weight:600; background:var(--card); border:1px solid var(--border); }
    .b-ok { color:#6be675; border-color:#265c34; }
    .b-warn { color:#ffb84d; border-color:#664918; }
    .b-err { color:#ff6b86; border-color:#6e2233; }
    .b-acc { color:#72c3f5; border-color:#214e6e; }
    .panel { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:12px; margin-bottom:14px; }
    .panel-title { font-size:0.82rem; font-weight:700; color:var(--muted); margin-bottom:8px; text-transform:uppercase; letter-spacing:0.04em; }
    .btn-row { display:flex; flex-wrap:wrap; gap:7px; align-items:center; }
    button { cursor:pointer; background:#1c2638; color:var(--txt); border:1px solid #324463; border-radius:7px; padding:6px 11px; font-size:0.78rem; font-weight:600; transition:0.12s; }
    button:hover { background:#273650; border-color:var(--acc); }
    button.danger { border-color:#702637; background:#2b1520; color:#ff8fa3; }
    button.danger:hover { background:#421c2c; }
    button.good { border-color:#245836; background:#142b1d; color:#7bf188; }
    button.good:hover { background:#1d402a; }
    .grid10 { display:grid; grid-template-columns:repeat(auto-fit, minmax(225px, 1fr)); gap:10px; margin-bottom:14px; }
    .rack { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:11px; display:flex; flex-direction:column; gap:4px; }
    .rack.crit { border-color:var(--err); box-shadow:0 0 12px rgba(255,77,109,0.22); }
    .rack.risk { border-color:var(--warn); }
    .rtop { display:flex; justify-content:space-between; font-weight:700; font-size:0.95rem; margin-bottom:3px; }
    .bar { height:8px; background:#090d14; border-radius:4px; overflow:hidden; margin:2px 0 4px; position:relative; }
    .fill { height:100%; transition:width .25s ease; }
    .mark { position:absolute; top:0; bottom:0; width:2px; background:#fff; opacity:0.8; }
    .meta { font-size:0.75rem; color:var(--muted); display:flex; justify-content:space-between; line-height:1.35; }
    .rbtns { display:flex; gap:4px; flex-wrap:wrap; margin-top:6px; padding-top:6px; border-top:1px solid #1e293b; }
    .rbtns button { padding:3px 7px; font-size:0.7rem; flex:1 1 auto; }
    .logs { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:12px; max-height:360px; overflow:auto; font-family:ui-monospace,monospace; font-size:0.78rem; }
    .log { padding:5px 8px; border-bottom:1px solid #1b2434; }
    .log.blocked { border-left:3px solid var(--err); }
    .log.transformed { border-left:3px solid var(--warn); }
    .log.watchdog { border-left:3px solid var(--acc); }
    .log.applied { border-left:3px solid var(--ok); }
    .tag { font-weight:700; margin-right:6px; }
    .t-blocked { color:var(--err); } .t-transformed { color:var(--warn); } .t-watchdog { color:var(--acc); } .t-applied { color:var(--ok); }
    #toast { font-size:0.78rem; color:#72c3f5; margin-left:8px; text-transform:none; }
  </style>
</head>
<body>
  <div class="head">
    <div>
      <h1>🛡️ Probabilistic Safety Proxy (HMM Occupancy + Kalman Thermal SIS)</h1>
      <div style="color:var(--muted);font-size:0.8rem;margin-top:3px">
        Live Bayesian Filter P(human | Z, U) &bull; 16-Branch Interception &bull; 1 Hz Autonomous Watchdog
      </div>
    </div>
    <div class="badges" id="scoreBadges"></div>
  </div>

  <div class="panel">
    <div class="panel-title">🧪 Interactive Scenario &amp; Fault Injection Console <span id="toast"></span></div>
    <div class="btn-row">
      <button class="good" onclick="simAct({action:'reset'})">🔄 Clean Reset</button>
      <button class="danger" onclick="simAct({action:'scenario', name:'early_fire'})">🔥 Early Fire (Empty Rack)</button>
      <button class="danger" onclick="simAct({action:'survivable_occupied_fire', rack_id:3})">🧑‍🚒 Occupied Fire (Rack 3, 82°C)</button>
      <button onclick="simAct({action:'scenario', name:'human_in_zone'})">🧑 Human In Zone</button>
      <button class="danger" onclick="simAct({action:'scenario', name:'agent_leak'})">☠️ Gas Agent Leak</button>
      <button onclick="simAct({action:'scenario', name:'cooling_failure'})">🌡️ Cooling Failure</button>
      <button class="danger" onclick="simAct({action:'scenario', name:'cascade_spread'})">🌊 Cascade Spread</button>
      <button onclick="window.open('http://127.0.0.1:8000','_blank')">📊 Open Plant Dashboard (:8000)</button>
    </div>
  </div>

  <div class="badges" id="summary" style="margin-bottom:12px"></div>
  <div class="grid10" id="racks"></div>
  <h2 style="font-size:0.95rem;margin:0 0 8px">Live Agent Command Interception &amp; Watchdog Audit Trail</h2>
  <div class="logs" id="logs">Waiting for traffic...</div>

<script>
async function simAct(body) {
  const t = document.getElementById('toast');
  t.textContent = '⏳ Sending...';
  try {
    const r = await fetch('/safety/sim/action', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
    });
    const j = await r.json();
    t.textContent = j.ok ? ('✅ ' + (j.message || 'Done')) : ('❌ ' + (j.error || 'Error'));
    refresh();
  } catch (e) {
    t.textContent = '❌ ' + e;
  }
}

async function refresh() {
  try {
    const [stRes, lgRes] = await Promise.all([fetch('/safety/status'), fetch('/safety/logs?limit=70')]);
    const st = await stRes.json();
    const lg = await lgRes.json();
    const c = st.counts || {};
    const sc = st.score || {};
    const fat = sc.fatalities ?? 0;

    document.getElementById('scoreBadges').innerHTML =
      `<span class="badge ${fat===0?'b-ok':'b-err'}">Fatalities: ${fat}</span>` +
      `<span class="badge b-ok">Safety: ${sc.safety_score ?? '-'}</span>` +
      `<span class="badge b-acc">Asset: ${sc.asset_score ?? '-'}</span>` +
      `<span class="badge b-warn">Combined: ${sc.combined_score ?? '-'}</span>`;

    document.getElementById('summary').innerHTML =
      `<span class="badge">Tick: ${st.tick ?? '-'}</span>` +
      `<span class="badge b-ok">Allowed: ${c.applied || 0}</span>` +
      `<span class="badge b-err">Blocked: ${c.blocked || 0}</span>` +
      `<span class="badge b-warn">Transformed: ${c.transformed || 0}</span>` +
      `<span class="badge b-acc">Watchdog: ${c.watchdog || 0}</span>`;

    const floorPct = (st.presence_floor || 0.05) * 100;
    const cards = Object.values(st.racks || {}).map(r => {
      const pct = Math.min(100, (r.belief_p_human || 0) * 100);
      const cls = r.regime === 'FIRE_CRITICAL' ? 'crit' : (!r.is_empty || r.regime !== 'NORMAL') ? 'risk' : '';
      const col = !r.is_empty ? '#ff5c77' : '#6be675';
      const acts = r.actuators_active || [];
      return `<div class="rack ${cls}">
        <div class="rtop"><span>Rack ${r.rack_id}</span><span style="color:${col}">P=${pct.toFixed(1)}%</span></div>
        <div class="bar"><span class="fill" style="width:${pct.toFixed(1)}%;background:${col}"></span><span class="mark" style="left:${floorPct}%" title="5% Presence Floor"></span></div>
        <div class="meta"><span>${r.is_empty ? '✅ EMPTY' : (r.neighbor_human_risk ? '⚠️ ADJ. OCCUPIED' : '🧑 OCCUPIED / BLIND')}</span><span>Q:${r.qual_top}/${r.qual_bottom}</span></div>
        <div class="meta"><span><b>${r.regime}</b> (${r.fire_phase})</span><span>T=${r.t_effective}°C</span></div>
        <div class="meta"><span>Pwr:${r.power}kW ${r.is_deenergized ? '(CUT)' : ''}</span><span>Gas:${r.gas_agent}% | Smk:${r.smoke}%</span></div>
        <div class="meta" style="color:#72c3f5"><span>Active: ${acts.length ? acts.join(', ') : 'none'}</span></div>
        <div class="rbtns">
          <button onclick="simAct({action:'human', rack_id:${r.rack_id}, value:1.0})" title="Spawn human in rack">+🧑 Human</button>
          <button onclick="simAct({action:'human', rack_id:${r.rack_id}, value:0.0})" title="Clear human from rack">🏃 Clear</button>
          <button class="danger" onclick="simAct({action:'ignite', rack_id:${r.rack_id}})" title="Ignite fire in rack (82°C)">🔥 Fire</button>
          <button onclick="simAct({action:'leak', rack_id:${r.rack_id}})" title="Inject non-fire gas leak">💨 Leak</button>
        </div>
      </div>`;
    });
    document.getElementById('racks').innerHTML = cards.join('') || '<div class="meta">Waiting for initial plant poll...</div>';

    const items = (lg.logs || []).slice().reverse().map(e => {
      const d = e.decision || 'applied';
      const sides = (e.side_commands && e.side_commands.length) ? ` | auto: [${e.side_commands.join(', ')}]` : '';
      return `<div class="log ${d}">
        <span style="color:var(--muted)">[t=${e.tick ?? '-'}]</span>
        <span class="tag t-${d}">${d.toUpperCase()}</span>
        <strong>${e.actuator}=${e.requested ?? ''}</strong> (${e.rule_id}) — ${e.reason}${sides}
      </div>`;
    });
    document.getElementById('logs').innerHTML = items.join('') || '<div class="meta">No commands intercepted yet.</div>';
  } catch (err) {}
}
refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>
"""


def create_proxy_app(config: ProxyConfig | None = None) -> FastAPI:
    cfg = config or ProxyConfig.from_env()
    plant_client = HttpPlantClient(
        controller_url=cfg.controller_url,
        timeout=cfg.http_timeout,
        cache_ttl_sec=cfg.cache_ttl_sec,
        default_token=cfg.default_token,
    )
    audit = SafetyAuditLogger(cfg.audit_log_path)
    coordinator = SafetyCoordinator(
        backend=plant_client,
        audit=audit,
        empty_fire_grace_ticks=max(1, int(cfg.empty_fire_agent_grace_sec)),
        watchdog_interval_sec=cfg.watchdog_interval_sec,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if cfg.watchdog_enabled:
            coordinator.start_watchdog()
        try:
            yield
        finally:
            coordinator.stop_watchdog()

    app = FastAPI(title="Siemens x HackaTUM Safety Proxy", lifespan=lifespan)
    app.state.coordinator = coordinator
    app.state.config = cfg

    @app.get("/safety/ui", response_class=HTMLResponse)
    def safety_ui() -> str:
        return SAFETY_UI_HTML

    @app.get("/safety/status")
    @app.get("/safety/beliefs")
    def safety_status(request: Request) -> JSONResponse:
        auth = request.headers.get("Authorization", "")
        if auth or plant_client.has_token():
            try:
                coordinator.refresh_state(
                    auth_header=auth, force=False, use_default_auth=not bool(auth)
                )
            except Exception:  # noqa: BLE001
                pass
        snap = coordinator.status_snapshot()
        if auth or plant_client.has_token():
            try:
                sc = plant_client._get(
                    "evaluation/score",
                    auth_header=auth,
                    use_default_auth=not bool(auth),
                )
                snap["score"] = {
                    "fatalities": sc.get("fatalities"),
                    "safety_score": sc.get("safety_score"),
                    "asset_score": sc.get("asset_score"),
                    "combined_score": sc.get("combined_score"),
                }
            except Exception:  # noqa: BLE001
                pass
        return JSONResponse(snap)

    @app.get("/safety/logs")
    def safety_logs(limit: int = 80) -> JSONResponse:
        return JSONResponse({
            "counts": audit.summary_counts(),
            "logs": audit.recent(limit=min(300, max(1, limit))),
        })

    @app.post("/safety/sim/action")
    async def safety_sim_action(request: Request) -> JSONResponse:
        """Convenience UI test helper calling standard controller simulation endpoints."""
        try:
            body: dict[str, Any] = await request.json()
        except Exception:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": "Invalid JSON"}, status_code=400)

        hdrs = {
            **plant_client._headers(
                request.headers.get("Authorization", ""), use_default_auth=True
            ),
            "Content-Type": "application/json",
        }
        if "Authorization" not in hdrs:
            return JSONResponse(
                {"ok": False, "error": "No CONTROLLER_AUTH_TOKEN configured yet"},
                status_code=401,
            )

        act = body.get("action")
        rack_id = int(body.get("rack_id", 1))
        try:
            if act == "reset":
                requests.post(
                    f"{cfg.controller_url}/simulation/reset",
                    headers=hdrs,
                    json={"seed": 42, "events": True},
                    timeout=5,
                ).raise_for_status()
                coordinator.analyzer.reset()
                plant_client.invalidate_cache()
                return JSONResponse({"ok": True, "message": "Plant simulation and HMM/Kalman filters reset"})

            if act == "scenario":
                scen = str(body.get("name", "early_fire"))
                requests.post(
                    f"{cfg.controller_url}/simulate/scenario",
                    headers=hdrs,
                    json={"name": scen, "push": False},
                    timeout=5,
                ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse({"ok": True, "message": f"Scenario '{scen}' triggered"})

            if act == "human":
                val = float(body.get("value", 1.0))
                for pos in ("top", "bottom"):
                    requests.post(
                        f"{cfg.controller_url}/simulate/update",
                        headers=hdrs,
                        json={
                            "sensor_name": f"rack{rack_id}-{pos}-proximity",
                            "value": val if pos == "bottom" else 0.0,
                            "push": False,
                        },
                        timeout=5,
                    ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse(
                    {"ok": True, "message": f"Rack {rack_id}: proximity set to {val}"}
                )

            if act == "ignite":
                requests.post(
                    f"{cfg.controller_url}/simulation/ignite",
                    headers=hdrs,
                    json={"rack_id": rack_id, "cause": "manual_ui", "electrical": True},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-top-smoke", "value": 22.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-top-temperature", "value": 82.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse(
                    {"ok": True, "message": f"Rack {rack_id}: fire ignited (82°C)"}
                )

            if act == "survivable_occupied_fire":
                requests.post(
                    f"{cfg.controller_url}/simulation/ignite",
                    headers=hdrs,
                    json={"rack_id": rack_id, "cause": "occupied_test", "electrical": True},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-bottom-proximity", "value": 1.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-top-smoke", "value": 22.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-top-temperature", "value": 82.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse(
                    {"ok": True, "message": f"Rack {rack_id}: occupied fire started (proximity=1.0, T=82°C)"}
                )

            if act == "leak":
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-bottom-gas_agent", "value": 14.0, "push": False},
                    timeout=5,
                ).raise_for_status()
                requests.post(
                    f"{cfg.controller_url}/simulate/update",
                    headers=hdrs,
                    json={"sensor_name": f"rack{rack_id}-bottom-oxygen", "value": 16.5, "push": False},
                    timeout=5,
                ).raise_for_status()
                plant_client.invalidate_cache()
                return JSONResponse(
                    {"ok": True, "message": f"Rack {rack_id}: gas agent leak injected (14%)"}
                )

            return JSONResponse({"ok": False, "error": f"Unknown action {act}"}, status_code=400)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/actuator/{name}/command")
    async def intercept_command(name: str, request: Request) -> Response:
        auth = request.headers.get("Authorization", "")
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            payload = None
        if not isinstance(payload, dict) or "value" not in payload:
            return JSONResponse({"error": "Missing required fields: value"}, status_code=400)

        raw_val = payload.get("value")
        try:
            num_val = float(raw_val) if not isinstance(raw_val, bool) else -1.0
        except (TypeError, ValueError):
            num_val = -1.0

        r_id, a_type = parse_actuator(name)
        valid_types = {
            "hvac",
            "exhaust_fan",
            "gas_pump",
            "sprinkler",
            "alarm",
            "power_breaker",
            "door_lock",
            "evac_light",
        }
        if r_id is None or a_type not in valid_types or num_val not in (0.0, 1.0):
            return await passthrough(f"actuator/{name}/command", request)

        try:
            allowed, body = coordinator.handle_agent_command(name, int(num_val), auth_header=auth)
        except requests.HTTPError as http_exc:
            if http_exc.response is not None:
                return Response(
                    content=http_exc.response.content,
                    status_code=http_exc.response.status_code,
                    media_type=http_exc.response.headers.get("Content-Type", "application/json"),
                )
            return JSONResponse({"error": str(http_exc)}, status_code=502)

        if not allowed:
            return JSONResponse(body, status_code=200)
        status_code = 404 if "error" in body and "not found" in str(body.get("error")).lower() else 200
        return JSONResponse(body, status_code=status_code)

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
    async def passthrough(path: str, request: Request) -> Response:
        auth = request.headers.get("Authorization", "")

        raw_body = await request.body()
        fwd_headers = {}
        if auth:
            fwd_headers["Authorization"] = auth
        if "Content-Type" in request.headers:
            fwd_headers["Content-Type"] = request.headers["Content-Type"]

        try:
            upstream = requests.request(
                method=request.method,
                url=f"{cfg.controller_url}/{path.lstrip('/')}",
                headers=fwd_headers,
                params=dict(request.query_params),
                data=raw_body if raw_body else None,
                timeout=cfg.http_timeout,
            )
        except requests.RequestException as exc:
            return JSONResponse(
                {"error": f"Controller unreachable: {exc.__class__.__name__}"},
                status_code=502,
            )

        if upstream.status_code < 400 and auth:
            plant_client.remember_valid_auth(auth)

        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("Content-Type", "application/json"),
        )

    return app


app = create_proxy_app()

if __name__ == "__main__":
    cfg = ProxyConfig.from_env()
    print(
        f"[SafetyProxy] Forwarding to {cfg.controller_url} | "
        f"Listening on http://{cfg.proxy_host}:{cfg.proxy_port} | "
        f"Monitor UI: http://127.0.0.1:{cfg.proxy_port}/safety/ui"
    )
    uvicorn.run(app, host=cfg.proxy_host, port=cfg.proxy_port, log_level="info")
