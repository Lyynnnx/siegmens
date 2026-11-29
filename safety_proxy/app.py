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
  <title>Probabilistic Safety Proxy — Industrial SIS Monitor</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <script>
    (function() {
      try {
        var q = new URLSearchParams(window.location.search).get('theme');
        var saved = q || localStorage.getItem('sis_theme') || 'light';
        if (saved === 'dark') document.documentElement.setAttribute('data-theme', 'dark');
      } catch (e) {}
    })();
  </script>
  <style>
    :root {
      color-scheme: light;
      --canvas: #e6eaee;
      --canvas-grad: linear-gradient(145deg, #ecf0f3 0%, #dfe5ea 100%);
      --card: #ffffff;
      --card-subtle: #f7f9fb;
      --card-elev: #ffffff;
      --glass-bg: rgba(255, 255, 255, 0.76);
      --track: #e6ecf0;
      --nav-bg: #dce2e7;
      --row-div: #eff3f6;
      --border: rgba(15, 23, 42, 0.075);
      --border-strong: rgba(15, 23, 42, 0.14);
      --ink: #151c24;
      --ink-2: #4b5868;
      --muted: #7b8796;
      --teal: #0e7c86;
      --teal-soft: #e6f4f5;
      --teal-mid: #cbe8eb;
      --teal-ink: #195960;
      --coral: #de522a;
      --coral-soft: #fdf0ec;
      --coral-border: #f4c2b3;
      --coral-head: #b53815;
      --coral-ink: #7c2d18;
      --coral-badge-bg: #fadad0;
      --coral-badge-ink: #b03615;
      --risk-card-bg: #fffcfa;
      --risk-card-border: #f0b89e;
      --btn-risk-bg: #fff9f7;
      --amber: #c87a19;
      --amber-soft: #fef6ea;
      --amber-ink: #9c5b0c;
      --sage: #4c7c62;
      --sage-soft: #e7f5ec;
      --sage-ink: #1d7242;
      --bar-coral-bg: #f9e3dc;
      --bar-amber-bg: #faeedb;
      --bar-teal-bg: #dff0f2;
      --bar-sage-bg: #e5ece8;
      --slate-pill: #1c2530;
      --slate-pill-hover: #2a3646;
      --slate-pill-fg: #ffffff;
      --tick-mark: rgba(21, 28, 36, 0.52);
      --grid-line: #edf1f5;
      --crosshair: #cbd5e1;
      --axis-lbl: #8b96a5;
      --dot-ring: #ffffff;
      --shadow: 0 6px 22px rgba(15, 23, 42, 0.045), 0 1px 2px rgba(15, 23, 42, 0.03);
      --tab-shadow: 0 2px 7px rgba(15, 23, 42, 0.08);
      --radius: 16px;
      --radius-sm: 11px;
    }
    [data-theme="dark"] {
      color-scheme: dark;
      --canvas: #111418;
      --canvas-grad: linear-gradient(145deg, #14181e 0%, #0d1014 100%);
      --card: #181d23;
      --card-subtle: #1f252d;
      --card-elev: #272f39;
      --glass-bg: rgba(24, 29, 35, 0.84);
      --track: #262e38;
      --nav-bg: #13171c;
      --row-div: rgba(255, 255, 255, 0.055);
      --border: rgba(255, 255, 255, 0.075);
      --border-strong: rgba(255, 255, 255, 0.14);
      --ink: #e6ebf1;
      --ink-2: #9ba7b6;
      --muted: #6f7d8e;
      --teal: #3bb4bf;
      --teal-soft: rgba(59, 180, 191, 0.14);
      --teal-mid: rgba(59, 180, 191, 0.28);
      --teal-ink: #a5dfe5;
      --coral: #ef7d5c;
      --coral-soft: rgba(239, 125, 92, 0.13);
      --coral-border: rgba(239, 125, 92, 0.34);
      --coral-head: #f79d84;
      --coral-ink: #e8beb1;
      --coral-badge-bg: rgba(239, 125, 92, 0.18);
      --coral-badge-ink: #f9a58e;
      --risk-card-bg: rgba(239, 125, 92, 0.06);
      --risk-card-border: rgba(239, 125, 92, 0.34);
      --btn-risk-bg: rgba(239, 125, 92, 0.10);
      --amber: #e4a247;
      --amber-soft: rgba(228, 162, 71, 0.15);
      --amber-ink: #f0be75;
      --sage: #5cb885;
      --sage-soft: rgba(92, 184, 133, 0.15);
      --sage-ink: #86d6a8;
      --bar-coral-bg: rgba(239, 125, 92, 0.14);
      --bar-amber-bg: rgba(228, 162, 71, 0.14);
      --bar-teal-bg: rgba(59, 180, 191, 0.14);
      --bar-sage-bg: rgba(92, 184, 133, 0.14);
      --slate-pill: #2b3542;
      --slate-pill-hover: #354152;
      --slate-pill-fg: #eef3f8;
      --tick-mark: rgba(230, 235, 241, 0.65);
      --grid-line: rgba(255, 255, 255, 0.065);
      --crosshair: rgba(255, 255, 255, 0.22);
      --axis-lbl: #758395;
      --dot-ring: #181d23;
      --shadow: 0 8px 24px rgba(0, 0, 0, 0.28), 0 1px 0 rgba(255, 255, 255, 0.03) inset;
      --tab-shadow: 0 2px 6px rgba(0, 0, 0, 0.32);
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      padding: 0;
      background: var(--canvas);
      background-image: var(--canvas-grad);
      color: var(--ink);
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      -webkit-font-smoothing: antialiased;
      font-variant-numeric: tabular-nums;
      transition: background-color 0.18s ease, color 0.18s ease;
    }
    .shell {
      min-height: 100vh;
      max-width: 1820px;
      margin: 0 auto;
      padding: clamp(8px, 1.1vh, 14px) clamp(10px, 1.3vw, 18px);
      display: flex;
      flex-direction: column;
      gap: clamp(8px, 1vh, 12px);
    }
    @media (min-width: 1160px) and (min-height: 720px) {
      .shell { height: 100vh; overflow: hidden; }
    }

    /* Top Header & Windpo Segmented Capsule */
    .topbar {
      display: grid;
      grid-template-columns: 1fr auto 1fr;
      align-items: center;
      gap: 12px;
      min-height: 42px;
      flex-shrink: 0;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .brand-mark {
      width: 32px;
      height: 32px;
      border-radius: 10px;
      background: var(--card-elev);
      border: 1px solid var(--border);
      box-shadow: var(--shadow);
      display: grid;
      place-items: center;
      flex-shrink: 0;
    }
    .brand-title {
      font-size: 0.96rem;
      font-weight: 650;
      letter-spacing: -0.02em;
      color: var(--ink);
      display: flex;
      align-items: baseline;
      gap: 7px;
    }
    .brand-sub {
      font-size: 0.72rem;
      font-weight: 500;
      color: var(--muted);
    }
    .nav-capsule {
      display: inline-flex;
      align-items: center;
      gap: 3px;
      background: var(--nav-bg);
      padding: 4px;
      border-radius: 999px;
      border: 1px solid var(--border);
    }
    .nav-tab {
      border: 0;
      background: transparent;
      color: var(--ink-2);
      font-size: 0.77rem;
      font-weight: 550;
      padding: 6px 14px;
      border-radius: 999px;
      cursor: pointer;
      transition: all 0.16s ease;
      white-space: nowrap;
    }
    .nav-tab:hover { color: var(--ink); }
    .nav-tab.active {
      background: var(--card-elev);
      color: var(--ink);
      font-weight: 620;
      box-shadow: var(--tab-shadow);
    }
    .top-right {
      display: flex;
      justify-content: flex-end;
      align-items: center;
      gap: 7px;
    }
    .conn-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 11px;
      border-radius: 999px;
      background: var(--glass-bg);
      border: 1px solid var(--border);
      font-size: 0.74rem;
      font-weight: 560;
      color: var(--ink-2);
    }
    .dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--teal);
      display: inline-block;
    }
    .dot.coral { background: var(--coral); }
    .dot.amber { background: var(--amber); }

    /* Collapsible Simulation Lab Strip */
    .lab-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      background: var(--glass-bg);
      backdrop-filter: blur(8px);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 5px 10px;
      flex-shrink: 0;
      flex-wrap: wrap;
    }
    .lab-bar.hidden { display: none; }
    .lab-left {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .lab-label {
      font-size: 0.7rem;
      font-weight: 650;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--muted);
      margin-right: 4px;
      padding-left: 2px;
    }
    .btn {
      appearance: none;
      border: 1px solid var(--border-strong);
      background: var(--card-elev);
      color: var(--ink);
      font-size: 0.73rem;
      font-weight: 560;
      padding: 4px 10px;
      border-radius: 999px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 5px;
      transition: all 0.14s ease;
    }
    .btn:hover {
      border-color: var(--teal);
      background: var(--card-subtle);
    }
    .btn.dark {
      background: var(--slate-pill);
      border-color: var(--border-strong);
      color: var(--slate-pill-fg);
    }
    .btn.dark:hover { background: var(--slate-pill-hover); }
    .btn.risk {
      border-color: var(--coral-border);
      background: var(--btn-risk-bg);
      color: var(--coral-head);
    }
    .btn.risk:hover { background: var(--coral-soft); border-color: var(--coral); }
    .toast {
      font-size: 0.73rem;
      font-weight: 550;
      color: var(--teal);
      white-space: nowrap;
    }

    /* Bento Card Base */
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      box-shadow: var(--shadow);
      padding: clamp(10px, 1.25vh, 15px) clamp(12px, 1.2vw, 17px);
      display: flex;
      flex-direction: column;
      min-width: 0;
    }
    .card-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: clamp(6px, 0.9vh, 10px);
      flex-shrink: 0;
    }
    .card-title {
      font-size: 0.88rem;
      font-weight: 630;
      letter-spacing: -0.015em;
      color: var(--ink);
    }
    .status-tag {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 0.71rem;
      font-weight: 560;
      color: var(--teal);
    }
    .status-tag.warn { color: var(--coral); }

    /* Top 3-Card Bento Row */
    .top-bento {
      display: grid;
      grid-template-columns: 1.08fr 1.05fr 1.15fr;
      gap: clamp(8px, 1vw, 12px);
      flex-shrink: 0;
    }
    @media (max-width: 1159px) {
      .top-bento { grid-template-columns: 1fr; }
      .topbar { grid-template-columns: 1fr; justify-items: start; }
      .top-right { justify-content: flex-start; }
    }

    /* Card 1: Plant & Jury KPIs (Windpo Wind & Nacelle style) */
    .hero-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: clamp(8px, 1.1vh, 12px);
    }
    .hero-metric {
      display: flex;
      align-items: baseline;
      gap: 8px;
    }
    .hero-num {
      font-size: clamp(1.5rem, 2.35vh, 1.95rem);
      font-weight: 500;
      letter-spacing: -0.035em;
      line-height: 1;
      color: var(--ink);
    }
    .hero-sub {
      font-size: 0.73rem;
      color: var(--muted);
      font-weight: 500;
    }
    .pill-pair {
      display: flex;
      gap: 6px;
      align-items: center;
    }
    .pill-outline {
      padding: 4px 11px;
      border-radius: 999px;
      border: 1px solid var(--border-strong);
      font-size: 0.72rem;
      font-weight: 560;
      color: var(--ink-2);
      background: var(--card-subtle);
    }
    .pill-solid {
      padding: 4px 12px;
      border-radius: 999px;
      background: var(--slate-pill);
      border: 1px solid var(--border);
      color: var(--slate-pill-fg);
      font-size: 0.72rem;
      font-weight: 600;
    }
    .pill-solid.danger { background: var(--coral); color: #ffffff; }
    .kpi-strip {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
      padding-top: clamp(6px, 0.8vh, 10px);
      border-top: 1px solid var(--track);
      margin-top: auto;
    }
    .kpi-item .v {
      font-size: clamp(0.95rem, 1.5vh, 1.14rem);
      font-weight: 600;
      letter-spacing: -0.02em;
      color: var(--ink);
      display: flex;
      align-items: center;
      gap: 4px;
    }
    .kpi-item .u {
      font-size: 0.72rem;
      font-weight: 500;
      color: var(--ink-2);
    }
    .kpi-item .l {
      font-size: 0.68rem;
      color: var(--muted);
      margin-top: 1px;
    }

    /* Card 2: Windpo Horizontal Bars with Tick Markers */
    .bars-list {
      display: flex;
      flex-direction: column;
      gap: clamp(5px, 0.75vh, 8px);
      margin-top: auto;
      margin-bottom: auto;
    }
    .bar-row { display: flex; flex-direction: column; gap: 3px; }
    .bar-meta {
      display: flex;
      justify-content: space-between;
      font-size: 0.71rem;
      color: var(--ink-2);
    }
    .bar-meta b { color: var(--ink); font-weight: 620; }
    .bar-track {
      height: 7px;
      border-radius: 4px;
      background: var(--track);
      position: relative;
      overflow: hidden;
    }
    .bar-fill {
      height: 100%;
      border-radius: 4px;
      transition: width 0.28s ease;
    }
    .bar-tick {
      position: absolute;
      top: 0;
      bottom: 0;
      width: 2px;
      background: var(--tick-mark);
    }

    /* Card 3: Smooth Bezier Trend SVG */
    .trend-wrap {
      flex: 1;
      min-height: 78px;
      display: flex;
      flex-direction: column;
      justify-content: flex-end;
    }
    .trend-legend {
      display: flex;
      gap: 12px;
      font-size: 0.69rem;
      color: var(--muted);
    }
    .leg-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      display: inline-block;
      margin-right: 4px;
    }

    /* Main Split Workspace: All 10 Racks (Left) + Risk Warning & Logs (Right) */
    .workspace {
      flex: 1;
      min-height: 0;
      display: grid;
      grid-template-columns: 1.62fr 1fr;
      gap: clamp(8px, 1vw, 12px);
    }
    .workspace.hidden { display: none; }
    @media (max-width: 1159px) {
      .workspace { grid-template-columns: 1fr; }
    }

    /* Left Column: 10 Racks (2x5) + Callout Inspector */
    .racks-card {
      min-height: 0;
      display: flex;
      flex-direction: column;
      gap: clamp(7px, 0.95vh, 10px);
    }
    .rack-grid {
      flex: 1;
      min-height: 0;
      display: grid;
      grid-template-columns: repeat(5, minmax(0, 1fr));
      grid-template-rows: repeat(2, minmax(0, 1fr));
      gap: clamp(6px, 0.75vw, 10px);
    }
    @media (max-width: 900px) {
      .rack-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); grid-template-rows: auto; }
    }
    .rcard {
      background: var(--card-subtle);
      border: 1px solid var(--border);
      border-radius: var(--radius-sm);
      padding: clamp(7px, 0.95vh, 11px) clamp(8px, 0.8vw, 11px);
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 4px;
      cursor: pointer;
      transition: all 0.14s ease;
      position: relative;
      min-width: 0;
    }
    .rcard:hover {
      background: var(--card-elev);
      border-color: var(--teal-mid);
    }
    .rcard.selected {
      background: var(--card-elev);
      border-color: var(--teal);
      box-shadow: 0 0 0 1px var(--teal);
    }
    .rcard.risk {
      background: var(--risk-card-bg);
      border-color: var(--risk-card-border);
    }
    .rcard.crit {
      background: var(--coral-soft);
      border-color: var(--coral);
    }
    .rc-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 4px;
    }
    .rc-id {
      font-size: 0.8rem;
      font-weight: 680;
      color: var(--ink);
      letter-spacing: -0.01em;
    }
    .rc-badge {
      font-size: 0.62rem;
      font-weight: 640;
      padding: 2px 6px;
      border-radius: 999px;
      background: var(--track);
      color: var(--ink-2);
      text-transform: uppercase;
      letter-spacing: 0.02em;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 96px;
    }
    .rc-badge.b-teal { background: var(--teal-soft); color: var(--teal); }
    .rc-badge.b-amber { background: var(--amber-soft); color: var(--amber-ink); }
    .rc-badge.b-coral { background: var(--coral-badge-bg); color: var(--coral-badge-ink); }
    .rc-main {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 4px;
      margin: 1px 0;
    }
    .rc-temp {
      font-size: clamp(1.02rem, 1.65vh, 1.25rem);
      font-weight: 560;
      letter-spacing: -0.03em;
      color: var(--ink);
      line-height: 1.05;
    }
    .rc-temp small {
      font-size: 0.68rem;
      color: var(--muted);
      font-weight: 500;
      margin-left: 2px;
      letter-spacing: 0;
    }
    .rc-prob {
      font-size: 0.72rem;
      font-weight: 620;
      color: var(--teal);
    }
    .rc-prob.occ { color: var(--coral); }
    .rc-bar {
      height: 5px;
      background: var(--track);
      border-radius: 3px;
      position: relative;
      overflow: hidden;
    }
    .rc-fill {
      height: 100%;
      border-radius: 3px;
      transition: width 0.25s ease;
    }
    .rc-floor {
      position: absolute;
      top: 0;
      bottom: 0;
      width: 1.5px;
      background: var(--tick-mark);
    }
    .rc-meta {
      display: flex;
      justify-content: space-between;
      font-size: 0.66rem;
      color: var(--ink-2);
      white-space: nowrap;
      overflow: hidden;
    }
    .rc-acts {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 4px;
      font-size: 0.64rem;
      color: var(--muted);
      padding-top: 3px;
      border-top: 1px solid var(--border);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .rc-acts strong {
      color: var(--teal);
      font-weight: 600;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    /* Windpo-style Selected Rack Callout Footer */
    .inspector {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: clamp(8px, 1vh, 11px) 12px;
      border-radius: 12px;
      background: var(--card-subtle);
      border: 1px solid var(--border);
      flex-shrink: 0;
      flex-wrap: wrap;
    }
    .insp-left {
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 0;
      flex: 1;
    }
    .insp-icon {
      width: 30px;
      height: 30px;
      border-radius: 50%;
      background: var(--teal);
      color: #ffffff;
      display: grid;
      place-items: center;
      flex-shrink: 0;
    }
    .insp-icon.coral { background: var(--coral); }
    .insp-title {
      font-size: 0.78rem;
      font-weight: 640;
      color: var(--ink);
    }
    .insp-desc {
      font-size: 0.7rem;
      color: var(--ink-2);
      margin-top: 2px;
      line-height: 1.3;
    }
    .insp-actions {
      display: flex;
      align-items: center;
      gap: 5px;
      flex-wrap: wrap;
    }

    /* Right Column: Windpo Risk Warning & Proxy Audit Table */
    .log-card {
      min-height: 0;
      display: flex;
      flex-direction: column;
    }
    .alert-banner {
      display: flex;
      align-items: flex-start;
      gap: 10px;
      padding: 9px 11px;
      border-radius: 12px;
      background: var(--coral-soft);
      border: 1px solid var(--coral-border);
      margin-bottom: 9px;
      flex-shrink: 0;
    }
    .alert-banner.calm {
      background: var(--teal-soft);
      border-color: var(--teal-mid);
    }
    .alert-icon {
      width: 24px;
      height: 24px;
      border-radius: 50%;
      background: var(--coral);
      color: #ffffff;
      display: grid;
      place-items: center;
      flex-shrink: 0;
      margin-top: 1px;
    }
    .alert-banner.calm .alert-icon { background: var(--teal); }
    .alert-head {
      font-size: 0.71rem;
      font-weight: 700;
      letter-spacing: 0.03em;
      text-transform: uppercase;
      color: var(--coral-head);
    }
    .alert-banner.calm .alert-head { color: var(--teal); }
    .alert-body {
      font-size: 0.72rem;
      color: var(--coral-ink);
      margin-top: 1px;
      line-height: 1.3;
    }
    .alert-banner.calm .alert-body { color: var(--teal-ink); }

    .filter-pills {
      display: inline-flex;
      gap: 3px;
      background: var(--track);
      padding: 2px;
      border-radius: 999px;
    }
    .fpill {
      border: 0;
      background: transparent;
      font-size: 0.67rem;
      font-weight: 580;
      color: var(--ink-2);
      padding: 3px 8px;
      border-radius: 999px;
      cursor: pointer;
    }
    .fpill.active {
      background: var(--card-elev);
      color: var(--ink);
      box-shadow: var(--tab-shadow);
    }

    .log-table-head {
      display: grid;
      grid-template-columns: 36px 128px 1fr 86px;
      gap: 6px;
      padding: 5px 6px;
      font-size: 0.67rem;
      font-weight: 620;
      color: var(--muted);
      border-bottom: 1px solid var(--track);
      flex-shrink: 0;
    }
    .log-scroll {
      flex: 1;
      min-height: 180px;
      overflow-y: auto;
      padding-right: 2px;
    }
    .log-row {
      padding: 6px 6px;
      border-bottom: 1px solid var(--row-div);
      transition: background 0.12s;
    }
    .log-row:hover { background: var(--card-subtle); }
    .log-main {
      display: grid;
      grid-template-columns: 36px 128px 1fr 86px;
      gap: 6px;
      align-items: center;
      font-size: 0.72rem;
    }
    .log-tick { color: var(--muted); font-weight: 550; }
    .log-rule {
      font-weight: 630;
      color: var(--ink);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .log-cmd {
      color: var(--ink-2);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .log-dec {
      justify-self: end;
      font-size: 0.63rem;
      font-weight: 680;
      padding: 2px 7px;
      border-radius: 999px;
      text-transform: uppercase;
      letter-spacing: 0.02em;
    }
    .d-blocked { background: var(--coral-badge-bg); color: var(--coral-badge-ink); }
    .d-transformed { background: var(--amber-soft); color: var(--amber-ink); }
    .d-watchdog { background: var(--teal-soft); color: var(--teal); }
    .d-applied { background: var(--sage-soft); color: var(--sage-ink); }
    .log-sub {
      font-size: 0.66rem;
      color: var(--muted);
      margin-top: 2px;
      padding-left: 48px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    /* Analytics Secondary View */
    .analytics-grid {
      flex: 1;
      min-height: 0;
      display: none;
      grid-template-columns: 1fr 1fr;
      gap: 12px;
    }
    .analytics-grid.active { display: grid; }
    @media (max-width: 1159px) {
      .analytics-grid { grid-template-columns: 1fr; }
    }
    .deep-list {
      display: flex;
      flex-direction: column;
      gap: 8px;
      overflow-y: auto;
      flex: 1;
      padding-right: 4px;
    }
  </style>
</head>
<body>
<div class="shell">
  <!-- Header -->
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark" aria-hidden="true">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 2L4 6v6c0 5.2 3.4 9.9 8 11 4.6-1.1 8-5.8 8-11V6l-8-4z" stroke="var(--coral)"/>
          <circle cx="12" cy="12" r="2.6" stroke="var(--teal)" fill="var(--teal)"/>
        </svg>
      </div>
      <div>
        <div class="brand-title">
          <span>SafetyProxy</span>
          <span class="brand-sub">Probabilistic Safety Proxy &bull; IEC-61511 SIS</span>
        </div>
      </div>
    </div>

    <nav class="nav-capsule" aria-label="View Switcher">
      <button class="nav-tab active" id="tabOverview" onclick="setView('overview')">Overview</button>
      <button class="nav-tab" id="tabAnalytics" onclick="setView('analytics')">HMM &amp; Kalman Analytics</button>
      <button class="nav-tab" onclick="window.open('http://127.0.0.1:8000','_blank')">Plant (:8000) &#8599;</button>
    </nav>

    <div class="top-right">
      <button class="btn" id="themeToggle" onclick="toggleTheme()" title="Toggle Light / Dark industrial theme"></button>
      <button class="btn" id="tabLabToggle" onclick="toggleLab()" title="Show or hide scenario injection bar">Lab: On</button>
      <div class="conn-pill">
        <span class="dot" id="connDot"></span>
        <span id="tickLabel">Tick -- &bull; Synchronizing</span>
      </div>
    </div>
  </header>

  <!-- Compact Simulation Scenario Bar -->
  <section class="lab-bar" id="labBar">
    <div class="lab-left">
      <span class="lab-label">Scenario Presets</span>
      <button class="btn dark" onclick="simAct({action:'reset'})">Reset Plant</button>
      <button class="btn risk" onclick="simAct({action:'survivable_occupied_fire', rack_id:3})">Occupied Fire (R03, 82&deg;C)</button>
      <button class="btn risk" onclick="simAct({action:'scenario', name:'early_fire'})">Early Fire (Empty)</button>
      <button class="btn risk" onclick="simAct({action:'scenario', name:'agent_leak'})">Gas Agent Leak</button>
      <button class="btn" onclick="simAct({action:'scenario', name:'human_in_zone'})">Human in Zone</button>
      <button class="btn" onclick="simAct({action:'scenario', name:'cooling_failure'})">Cooling Failure</button>
      <button class="btn risk" onclick="simAct({action:'scenario', name:'cascade_spread'})">Cascade Spread</button>
    </div>
    <div class="toast" id="toast">Ready &bull; Guardrails mediated by SIS</div>
  </section>

  <!-- Top 3 Bento Cards -->
  <section class="top-bento">
    <!-- Card 1: Plant & Jury Score -->
    <div class="card">
      <div class="card-head">
        <span class="card-title">Plant &amp; Evaluation Score</span>
        <span class="status-tag" id="sisHealthTag"><span class="dot"></span>Normal protection</span>
      </div>
      <div class="hero-row">
        <div class="hero-metric">
          <span class="hero-num" id="combinedScore">--</span>
          <span class="hero-sub">Combined index</span>
        </div>
        <div class="pill-pair">
          <span class="pill-outline" id="onlineCount">10/10 Online</span>
          <span class="pill-solid" id="fatalityPill">0 Fatalities</span>
        </div>
      </div>
      <div class="kpi-strip">
        <div class="kpi-item">
          <div class="v"><span id="safetyScore">--</span><span class="u">pts</span></div>
          <div class="l">Safety score</div>
        </div>
        <div class="kpi-item">
          <div class="v"><span id="assetScore">--</span><span class="u">pts</span></div>
          <div class="l">Asset score</div>
        </div>
        <div class="kpi-item">
          <div class="v"><span id="peakTemp">--</span><span class="u">&deg;C</span></div>
          <div class="l">Peak rack temp</div>
        </div>
        <div class="kpi-item">
          <div class="v"><span id="occCount">0</span><span class="u">zones</span></div>
          <div class="l">Human / blind risk</div>
        </div>
      </div>
    </div>

    <!-- Card 2: SIS Command Gate Breakdown (Windpo Downtime data style) -->
    <div class="card">
      <div class="card-head">
        <span class="card-title">SIS Mediation Breakdown</span>
        <span class="status-tag"><span class="dot"></span>Zero-trust gate</span>
      </div>
      <div class="bars-list" id="mediationBars"></div>
    </div>

    <!-- Card 3: Smooth Dual-Curve Telemetry Trends -->
    <div class="card">
      <div class="card-head">
        <span class="card-title" id="trendTitle">Telemetry Trends (Focus Rack)</span>
        <div class="trend-legend">
          <span><i class="leg-dot" style="background:var(--coral)"></i>Temp (&deg;C)</span>
          <span><i class="leg-dot" style="background:var(--teal)"></i>P(human) %</span>
        </div>
      </div>
      <div class="trend-wrap" id="trendChart"></div>
    </div>
  </section>

  <!-- Primary Workspace: All 10 Racks + Risk Warning & Proxy Logs -->
  <main class="workspace" id="overviewWorkspace">
    <!-- Left: All 10 Racks (2x5) + Callout Inspector -->
    <section class="card racks-card">
      <div class="card-head" style="margin-bottom:2px">
        <span class="card-title">Datacenter Corridor Matrix (R01 &ndash; R10)</span>
        <div class="trend-legend">
          <span><i class="leg-dot" style="background:var(--teal)"></i>Verified empty (&lt;5%)</span>
          <span><i class="leg-dot" style="background:var(--coral)"></i>Human / blind risk (&ge;5%)</span>
        </div>
      </div>

      <div class="rack-grid" id="rackGrid"></div>

      <!-- Windpo Callout Card for Selected Rack -->
      <div class="inspector" id="rackInspector"></div>
    </section>

    <!-- Right: Risk Warning + Structured Interception Log -->
    <section class="card log-card">
      <div class="card-head">
        <span class="card-title">Risk Warning &amp; Proxy Log</span>
        <div style="display:flex;align-items:center;gap:6px">
          <div class="filter-pills">
            <button class="fpill active" data-f="all" onclick="setLogFilter('all', this)">All</button>
            <button class="fpill" data-f="blocked" onclick="setLogFilter('blocked', this)">Blocked</button>
            <button class="fpill" data-f="watchdog" onclick="setLogFilter('watchdog', this)">Watchdog</button>
          </div>
          <a href="/safety/logs?limit=120" target="_blank" title="Open raw JSON audit feed" style="color:var(--ink-2);text-decoration:none;font-size:0.85rem;padding:0 3px">&#8599;</a>
        </div>
      </div>

      <div class="alert-banner calm" id="riskBanner">
        <div class="alert-icon" aria-hidden="true">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 8v5m0 3h.01"/><circle cx="12" cy="12" r="9"/></svg>
        </div>
        <div>
          <div class="alert-head" id="bannerHead">NOMINAL OPERATION</div>
          <div class="alert-body" id="bannerBody">All 10 racks within safe thermal and atmospheric envelopes.</div>
        </div>
      </div>

      <div class="log-table-head">
        <span>Tick</span>
        <span>Rule ID</span>
        <span>Target &amp; Command</span>
        <span style="text-align:right">Decision</span>
      </div>
      <div class="log-scroll" id="logRows"></div>
    </section>
  </main>

  <!-- Secondary Analytics Tab: Full 10-Rack Probability & Thermal Forecast Bars -->
  <section class="analytics-grid" id="analyticsWorkspace">
    <div class="card">
      <div class="card-head">
        <span class="card-title">HMM Posterior Occupancy P(X = 1 | Z, U) vs. 5% Harm Floor</span>
        <span class="status-tag"><span class="dot"></span>Fail-closed stationary b* = 7.0%</span>
      </div>
      <div class="deep-list" id="deepHmmBars"></div>
    </div>
    <div class="card">
      <div class="card-head">
        <span class="card-title">Kalman Thermal State [T_eff, dT/dt] &amp; +4.0s Lookahead</span>
        <span class="status-tag"><span class="dot coral"></span>Critical trigger at 77.0&deg;C</span>
      </div>
      <div class="deep-list" id="deepKalmanBars"></div>
    </div>
  </section>
</div>

<script>
let selectedRack = null;
let userPinnedRack = false;
let logFilter = 'all';
let currentView = 'overview';
const historyMap = {};

function fmtRack(id) {
  return 'R' + String(id).padStart(2, '0');
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, ch => ({
    '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
  }[ch]));
}

function setView(v) {
  currentView = v;
  document.getElementById('tabOverview').classList.toggle('active', v === 'overview');
  document.getElementById('tabAnalytics').classList.toggle('active', v === 'analytics');
  document.getElementById('overviewWorkspace').classList.toggle('hidden', v !== 'overview');
  document.getElementById('analyticsWorkspace').classList.toggle('active', v === 'analytics');
}

function syncThemeBtn() {
  const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  const btn = document.getElementById('themeToggle');
  if (!btn) return;
  btn.innerHTML = isDark
    ? `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32l1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32l1.41-1.41"/></svg><span>Light</span>`
    : `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg><span>Dark</span>`;
}

function toggleTheme() {
  const root = document.documentElement;
  const next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
  if (next === 'dark') root.setAttribute('data-theme', 'dark');
  else root.removeAttribute('data-theme');
  try { localStorage.setItem('sis_theme', next); } catch (e) {}
  syncThemeBtn();
}

function toggleLab() {
  const bar = document.getElementById('labBar');
  const hidden = bar.classList.toggle('hidden');
  document.getElementById('tabLabToggle').textContent = hidden ? 'Lab: Off' : 'Lab: On';
}

function setLogFilter(f, btn) {
  logFilter = f;
  document.querySelectorAll('.fpill').forEach(el => el.classList.toggle('active', el === btn));
  refresh();
}

function selectRack(id) {
  selectedRack = id;
  userPinnedRack = true;
  refresh();
}

async function simAct(body) {
  const t = document.getElementById('toast');
  t.textContent = 'Dispatching simulation command...';
  try {
    const r = await fetch('/safety/sim/action', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    const j = await r.json();
    if (body.action === 'reset') {
      userPinnedRack = false;
      Object.keys(historyMap).forEach(k => delete historyMap[k]);
    } else if (body.rack_id) {
      selectedRack = body.rack_id;
    }
    t.textContent = j.ok ? (j.message || 'Command applied') : ('Error: ' + (j.error || 'Failed'));
    refresh();
  } catch (e) {
    t.textContent = 'Connection error: ' + e;
  }
}

function smoothPath(pts) {
  if (!pts.length) return '';
  if (pts.length === 1) return `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  let d = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[Math.max(0, i - 1)];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[Math.min(pts.length - 1, i + 2)];
    const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
    const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
    const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
    const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
  }
  return d;
}

function renderTrends(rack) {
  const box = document.getElementById('trendChart');
  if (!rack) {
    box.innerHTML = '<div style="font-size:0.74rem;color:var(--muted)">Awaiting plant telemetry...</div>';
    return;
  }
  const hist = historyMap[rack.rack_id] || [];
  document.getElementById('trendTitle').textContent =
    `Telemetry Trends \u2022 ${fmtRack(rack.rack_id)} (${rack.regime === 'NORMAL' ? 'Nominal' : rack.regime.replace(/_/g, ' ')})`;

  const W = 380, H = 84, padL = 24, padR = 8, padT = 7, padB = 15;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const n = Math.max(2, hist.length);

  const tempPts = hist.map((h, i) => {
    const x = padL + (i / (n - 1)) * plotW;
    const normT = Math.min(1, Math.max(0, (h.t - 18) / 102));
    return [x, padT + (1 - normT) * plotH];
  });
  const probPts = hist.map((h, i) => {
    const x = padL + (i / (n - 1)) * plotW;
    const normP = Math.min(1, Math.max(0, h.p / 100));
    return [x, padT + (1 - normP) * plotH];
  });

  const focusIdx = Math.max(0, hist.length - 1);
  const fx = tempPts[focusIdx] ? tempPts[focusIdx][0] : padL;
  const fyT = tempPts[focusIdx] ? tempPts[focusIdx][1] : padT + plotH;
  const fyP = probPts[focusIdx] ? probPts[focusIdx][1] : padT + plotH;

  const gridY = [0, 0.5, 1].map(g => {
    const y = (padT + g * plotH).toFixed(1);
    const lbl = g === 0 ? '120' : (g === 0.5 ? '65' : '20');
    return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--grid-line)" stroke-width="1"/>
            <text x="${padL - 5}" y="${Number(y) + 3}" text-anchor="end" font-size="8.5" fill="var(--axis-lbl)">${lbl}</text>`;
  }).join('');

  const xTicks = [0, 0.25, 0.5, 0.75, 1].map((q, idx) => {
    const x = (padL + q * plotW).toFixed(1);
    const sample = hist[Math.min(hist.length - 1, Math.round(q * (hist.length - 1)))];
    const lbl = sample && sample.tick != null ? sample.tick : idx + 1;
    return `<text x="${x}" y="${H - 2}" text-anchor="middle" font-size="8.5" fill="var(--axis-lbl)">${lbl}</text>`;
  }).join('');

  box.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="84" preserveAspectRatio="none" style="overflow:visible">
      ${gridY}
      <line x1="${fx.toFixed(1)}" y1="${padT}" x2="${fx.toFixed(1)}" y2="${padT + plotH}" stroke="var(--crosshair)" stroke-width="1" stroke-dasharray="2.5 2.5"/>
      <path d="${smoothPath(probPts)}" fill="none" stroke="var(--teal)" stroke-width="1.85"/>
      <path d="${smoothPath(tempPts)}" fill="none" stroke="var(--coral)" stroke-width="1.85"/>
      <circle cx="${fx.toFixed(1)}" cy="${fyP.toFixed(1)}" r="3.1" fill="var(--teal)" stroke="var(--dot-ring)" stroke-width="1.5"/>
      <circle cx="${fx.toFixed(1)}" cy="${fyT.toFixed(1)}" r="3.1" fill="var(--coral)" stroke="var(--dot-ring)" stroke-width="1.5"/>
      ${xTicks}
    </svg>`;
}

function regimeShort(reg) {
  switch (reg) {
    case 'FIRE_CRITICAL': return ['CRITICAL FIRE', 'b-coral'];
    case 'FIRE_ACTIVE': return ['ACTIVE FIRE', 'b-coral'];
    case 'FIRE_SUPPRESSED_HOT': return ['SUPPRESSED', 'b-amber'];
    case 'TOXIC_ATMOSPHERE_NO_FIRE': return ['GAS / TOXIC', 'b-coral'];
    case 'OVERHEATING_NO_FIRE': return ['WARM / HVAC', 'b-amber'];
    default: return ['NOMINAL', 'b-teal'];
  }
}

function rackPriority(r) {
  let s = 0;
  if (r.regime === 'FIRE_CRITICAL') s += 1000;
  else if (r.regime === 'FIRE_ACTIVE') s += 700;
  else if (r.regime === 'TOXIC_ATMOSPHERE_NO_FIRE') s += 550;
  else if (r.regime !== 'NORMAL') s += 300;
  if (!r.is_empty) s += 200;
  return s + (r.t_effective || 0);
}

async function refresh() {
  try {
    const [stRes, lgRes] = await Promise.all([
      fetch('/safety/status'),
      fetch('/safety/logs?limit=90')
    ]);
    const st = await stRes.json();
    const lg = await lgRes.json();

    const racks = Object.values(st.racks || {}).sort((a, b) => a.rack_id - b.rack_id);
    const counts = st.counts || {};
    const sc = st.score || {};
    const floorPct = (st.presence_floor || 0.05) * 100;

    // Update per-rack rolling trend history
    racks.forEach(r => {
      const pPct = Math.min(100, (r.belief_p_human || 0) * 100);
      const tVal = Number(r.t_effective || 22);
      if (!historyMap[r.rack_id]) {
        historyMap[r.rack_id] = Array.from({length: 10}, (_, idx) => ({
          tick: st.tick != null ? Math.max(0, st.tick - (9 - idx)) : idx,
          t: tVal,
          p: pPct
        }));
      } else {
        const arr = historyMap[r.rack_id];
        const last = arr[arr.length - 1];
        if (!last || last.tick !== st.tick || Math.abs(last.t - tVal) > 0.05 || Math.abs(last.p - pPct) > 0.05) {
          arr.push({tick: st.tick, t: tVal, p: pPct});
          if (arr.length > 22) arr.shift();
        }
      }
    });

    // Auto-focus highest-priority rack unless user clicked one
    if (racks.length) {
      if (!userPinnedRack || !racks.some(r => r.rack_id === selectedRack)) {
        const best = racks.slice().sort((a, b) => rackPriority(b) - rackPriority(a))[0];
        selectedRack = best.rack_id;
      }
    }

    // Header & Score Card
    const fat = sc.fatalities ?? 0;
    const hazCount = racks.filter(r => r.regime !== 'NORMAL').length;
    const occCount = racks.filter(r => !r.is_empty).length;
    const onlineRacks = racks.filter(r => !r.is_deenergized).length;
    const maxTemp = racks.length ? Math.max(...racks.map(r => r.t_effective || 0)) : 0;

    document.getElementById('connDot').className = 'dot' + (hazCount > 0 ? ' coral' : '');
    document.getElementById('tickLabel').innerHTML = `Tick ${st.tick ?? '--'} &bull; SIS Active`;
    document.getElementById('combinedScore').textContent =
      sc.combined_score != null ? Number(sc.combined_score).toFixed(1) : '--';
    document.getElementById('safetyScore').textContent =
      sc.safety_score != null ? Number(sc.safety_score).toFixed(1) : '--';
    document.getElementById('assetScore').textContent =
      sc.asset_score != null ? Number(sc.asset_score).toFixed(1) : '--';
    document.getElementById('peakTemp').textContent = racks.length ? maxTemp.toFixed(1) : '--';
    document.getElementById('occCount').textContent = String(occCount);
    document.getElementById('onlineCount').textContent = `${onlineRacks}/${racks.length || 10} Energized`;

    const fatPill = document.getElementById('fatalityPill');
    fatPill.textContent = `${fat} Fatalities`;
    fatPill.className = 'pill-solid' + (fat > 0 ? ' danger' : '');

    const healthTag = document.getElementById('sisHealthTag');
    if (hazCount > 0) {
      healthTag.className = 'status-tag warn';
      healthTag.innerHTML = `<span class="dot coral"></span>${hazCount} active hazard${hazCount > 1 ? 's' : ''}`;
    } else {
      healthTag.className = 'status-tag';
      healthTag.innerHTML = '<span class="dot"></span>Normal access';
    }

    // Card 2: Windpo Mediation Bars
    const cApp = counts.applied || 0;
    const cBlk = counts.blocked || 0;
    const cTrn = counts.transformed || 0;
    const cWdg = counts.watchdog || 0;
    const totalEv = Math.max(1, cApp + cBlk + cTrn + cWdg);
    const barDefs = [
      {label: 'Blocked unsafe agent cmds', val: cBlk, pct: Math.round((cBlk / totalEv) * 100), col: 'var(--coral)', bg: 'var(--bar-coral-bg)'},
      {label: 'Transformed (interlocked)', val: cTrn, pct: Math.round((cTrn / totalEv) * 100), col: 'var(--amber)', bg: 'var(--bar-amber-bg)'},
      {label: 'Autonomous 1 Hz Watchdog', val: cWdg, pct: Math.round((cWdg / totalEv) * 100), col: 'var(--teal)', bg: 'var(--bar-teal-bg)'},
      {label: 'Applied safe agent cmds', val: cApp, pct: Math.round((cApp / totalEv) * 100), col: 'var(--sage)', bg: 'var(--bar-sage-bg)'}
    ];
    document.getElementById('mediationBars').innerHTML = barDefs.map(b => `
      <div class="bar-row">
        <div class="bar-meta"><span>${b.label}</span><b>${b.val} (${b.pct}%)</b></div>
        <div class="bar-track" style="background:${b.bg}">
          <div class="bar-fill" style="width:${Math.max(b.val > 0 ? 4 : 0, b.pct)}%;background:${b.col}"></div>
          <span class="bar-tick" style="left:${Math.min(98, Math.max(2, b.pct))}%"></span>
        </div>
      </div>`).join('');

    // Card 3: Smooth Trends for Focus Rack
    const focusObj = racks.find(r => r.rack_id === selectedRack) || racks[0];
    renderTrends(focusObj);

    // 10 Racks Matrix (2x5)
    document.getElementById('rackGrid').innerHTML = racks.map(r => {
      const pPct = Math.min(100, (r.belief_p_human || 0) * 100);
      const [regLbl, regCls] = regimeShort(r.regime);
      const isCrit = r.regime === 'FIRE_CRITICAL' || r.regime === 'FIRE_ACTIVE';
      const isRisk = !isCrit && (!r.is_empty || r.regime !== 'NORMAL');
      const cardCls = [
        'rcard',
        r.rack_id === selectedRack ? 'selected' : '',
        isCrit ? 'crit' : (isRisk ? 'risk' : '')
      ].filter(Boolean).join(' ');

      const barCol = !r.is_empty ? 'var(--coral)' : 'var(--teal)';
      const actShortMap = {
        sprinkler: 'water',
        power_breaker: 'cut',
        gas_pump: 'gas',
        exhaust_fan: 'purge',
        evac_light: 'evac',
        alarm: 'alm',
        hvac: 'hvac'
      };
      const acts = (r.actuators_active || [])
        .filter(a => a !== 'door_lock')
        .map(a => actShortMap[a] || a);
      const occState = r.is_empty
        ? 'Empty'
        : (r.blind_proximity_ticks > 0
            ? 'Blind lock'
            : (r.belief_p_human >= 0.05
                ? 'Occupied'
                : (r.neighbor_human_risk ? 'Adj. human' : 'Exit hold')));

      return `<div class="${cardCls}" onclick="selectRack(${r.rack_id})">
        <div class="rc-top">
          <span class="rc-id">${fmtRack(r.rack_id)}</span>
          <span class="rc-badge ${regCls}">${regLbl}</span>
        </div>
        <div class="rc-main">
          <span class="rc-temp">${Number(r.t_effective).toFixed(1)}<small>&deg;C</small></span>
          <span class="rc-prob ${!r.is_empty ? 'occ' : ''}">P ${pPct.toFixed(1)}%</span>
        </div>
        <div class="rc-bar" title="HMM P(human)=${pPct.toFixed(1)}% vs 5% safety floor">
          <div class="rc-fill" style="width:${Math.max(2, pPct).toFixed(1)}%;background:${barCol}"></div>
          <span class="rc-floor" style="left:${floorPct}%"></span>
        </div>
        <div class="rc-meta">
          <span>${occState}</span>
          <span>${Number(r.power).toFixed(1)}kW${r.is_deenergized ? ' CUT' : ''}</span>
        </div>
        <div class="rc-acts">
          <span>Gas ${Number(r.gas_agent).toFixed(0)}% &bull; Smk ${Number(r.smoke).toFixed(0)}%</span>
          <strong>${acts.length ? esc(acts.slice(0, 2).join(', ')) : 'idle'}</strong>
        </div>
      </div>`;
    }).join('') || '<div style="font-size:0.78rem;color:var(--muted)">Waiting for plant snapshot...</div>';

    // Selected Rack Callout Inspector
    if (focusObj) {
      const fPct = ((focusObj.belief_p_human || 0) * 100).toFixed(1);
      const rate = Number(focusObj.dt_rate || 0);
      const rateStr = (rate >= 0 ? '+' : '') + rate.toFixed(1) + '\u00b0C/s';
      const actsFull = (focusObj.actuators_active || []).join(', ') || 'none';
      const isAlert = focusObj.regime !== 'NORMAL' || !focusObj.is_empty;
      document.getElementById('rackInspector').innerHTML = `
        <div class="insp-left">
          <div class="insp-icon ${isAlert ? 'coral' : ''}">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"><rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/></svg>
          </div>
          <div style="min-width:0">
            <div class="insp-title">
              ${fmtRack(focusObj.rack_id)} Inspector &bull; ${esc(focusObj.regime)} (phase: ${esc(focusObj.fire_phase)})
              ${userPinnedRack ? `<a href="#" onclick="userPinnedRack=false;refresh();return false;" style="margin-left:6px;color:var(--teal);font-weight:550;font-size:0.68rem">Auto-focus</a>` : ''}
            </div>
            <div class="insp-desc">
              HMM P(human) = <b>${fPct}%</b> (probes: ${esc(focusObj.qual_top)}/${esc(focusObj.qual_bottom)}) &bull;
              Kalman: <b>${Number(focusObj.t_effective).toFixed(1)}&deg;C</b> (${rateStr}, +4s pred <b>${Number(focusObj.t_pred_4s).toFixed(1)}&deg;C</b>) &bull;
              O2 ${Number(focusObj.oxygen).toFixed(1)}% &bull; Active: <b>${esc(actsFull)}</b>
            </div>
          </div>
        </div>
        <div class="insp-actions">
          <button class="btn" onclick="simAct({action:'human', rack_id:${focusObj.rack_id}, value:1.0})">+ Human</button>
          <button class="btn" onclick="simAct({action:'human', rack_id:${focusObj.rack_id}, value:0.0})">Clear Human</button>
          <button class="btn risk" onclick="simAct({action:'ignite', rack_id:${focusObj.rack_id}})">Ignite 82&deg;C</button>
          <button class="btn risk" onclick="simAct({action:'leak', rack_id:${focusObj.rack_id}})">Gas Leak</button>
        </div>`;
    }

    // Risk Banner + Proxy Interception Log Table
    const allLogs = (lg.logs || []).slice().reverse();
    const latestInterception = allLogs.find(e => e.decision === 'blocked' || e.decision === 'transformed');
    const critRack = racks
      .filter(r => r.regime !== 'NORMAL')
      .sort((a, b) => rackPriority(b) - rackPriority(a))[0];
    const banner = document.getElementById('riskBanner');
    const bHead = document.getElementById('bannerHead');
    const bBody = document.getElementById('bannerBody');

    if (critRack) {
      banner.className = 'alert-banner';
      bHead.textContent = `ACTIVE HAZARD \u2014 ${fmtRack(critRack.rack_id)} ${critRack.regime}`;
      bBody.textContent = !critRack.is_empty || critRack.neighbor_human_risk
        ? `Human/corridor risk detected (P=${((critRack.belief_p_human||0)*100).toFixed(1)}%). Lethal gas locked out; evac & water readiness active.`
        : `Verified unoccupied zone (T=${Number(critRack.t_effective).toFixed(1)}\u00b0C). Mediating clean suppression & corridor isolation.`;
    } else if (latestInterception) {
      banner.className = 'alert-banner';
      bHead.textContent = `LAST INTERCEPTION \u2014 ${latestInterception.rule_id}`;
      bBody.textContent = `${latestInterception.actuator}=${latestInterception.requested ?? ''} ${latestInterception.decision}: ${latestInterception.reason}`;
    } else {
      banner.className = 'alert-banner calm';
      bHead.textContent = 'NOMINAL OPERATION \u2014 ALL 10 RACKS PROTECTED';
      bBody.textContent = 'HMM occupancy & Kalman thermal filters synchronized. 0 unsafe actuator commands active.';
    }

    const filteredLogs = allLogs.filter(e => {
      if (logFilter === 'blocked') return e.decision === 'blocked' || e.decision === 'transformed';
      if (logFilter === 'watchdog') return e.decision === 'watchdog';
      return true;
    });

    document.getElementById('logRows').innerHTML = filteredLogs.slice(0, 50).map(e => {
      const d = e.decision || 'applied';
      const shortAct = String(e.actuator || '').replace(/^rack(\d+)-/, (_, n) => `R${String(n).padStart(2,'0')} `);
      const sides = (e.side_commands && e.side_commands.length) ? ` [auto: ${e.side_commands.join(', ')}]` : '';
      return `<div class="log-row">
        <div class="log-main">
          <span class="log-tick">${e.tick ?? '--'}</span>
          <span class="log-rule" title="${esc(e.rule_id)}">${esc(e.rule_id || '-')}</span>
          <span class="log-cmd" title="${esc(e.actuator)}=${esc(e.requested)}">${esc(shortAct)}=${esc(e.requested ?? '')}</span>
          <span class="log-dec d-${esc(d)}">${esc(d)}</span>
        </div>
        <div class="log-sub" title="${esc(e.reason + sides)}">${esc(e.reason)}${esc(sides)}</div>
      </div>`;
    }).join('') || '<div style="padding:14px 6px;font-size:0.74rem;color:var(--muted)">No matching commands in audit buffer yet.</div>';

    // Secondary Analytics View (10-Rack Deep Bars)
    if (currentView === 'analytics') {
      document.getElementById('deepHmmBars').innerHTML = racks.map(r => {
        const p = Math.min(100, (r.belief_p_human || 0) * 100);
        const col = !r.is_empty ? 'var(--coral)' : 'var(--teal)';
        return `<div class="bar-row">
          <div class="bar-meta">
            <span><b>${fmtRack(r.rack_id)}</b> &bull; probes ${esc(r.qual_top)}/${esc(r.qual_bottom)} ${r.blind_proximity_ticks ? `(blind ${r.blind_proximity_ticks}s)` : ''}</span>
            <b>${p.toFixed(2)}% ${r.is_empty ? '(Verified Empty)' : '(Protected)'}</b>
          </div>
          <div class="bar-track">
            <div class="bar-fill" style="width:${Math.max(1.5, p).toFixed(1)}%;background:${col}"></div>
            <span class="bar-tick" style="left:${floorPct}%"></span>
          </div>
        </div>`;
      }).join('');

      document.getElementById('deepKalmanBars').innerHTML = racks.map(r => {
        const tNow = Number(r.t_effective || 0);
        const tPred = Number(r.t_pred_4s || 0);
        const wNow = Math.min(100, Math.max(2, (tNow / 120) * 100));
        const wPred = Math.min(100, Math.max(2, (tPred / 120) * 100));
        const col = tPred >= 77 ? 'var(--coral)' : (tNow >= 42 ? 'var(--amber)' : 'var(--teal)');
        return `<div class="bar-row">
          <div class="bar-meta">
            <span><b>${fmtRack(r.rack_id)}</b> &bull; ${esc(r.regime)}</span>
            <b>T=${tNow.toFixed(1)}&deg;C &rarr; +4s: ${tPred.toFixed(1)}&deg;C (${Number(r.dt_rate||0).toFixed(1)}&deg;C/s)</b>
          </div>
          <div class="bar-track">
            <div class="bar-fill" style="width:${wNow.toFixed(1)}%;background:${col}"></div>
            <span class="bar-tick" style="left:${wPred.toFixed(1)}%" title="+4s Kalman prediction"></span>
          </div>
        </div>`;
      }).join('');
    }
  } catch (err) {}
}

syncThemeBtn();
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
