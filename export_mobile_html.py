"""Export a v3 real-time, WeChat mobile-first Bento HTML dashboard.

Visual Design System (following oled-micro-ui + ui-continuity-motion + modern-web-guidance):
- Local Research VIS Palette (derived via oled_ui.py vis, WCAG AA verified):
  * Up / Net Inflow / Positive Premium / Active Buy: Cobalt Blue (#2563EB, track #DEE8FC)
  * Down / Net Outflow / Discount / Active Sell: Warm Orange (#EA580C, track #FCE6DB)
  * Alert ONLY (Single-Fund Dominance / Low Confidence / Stale Snapshot / Network Error): Red (#DC2626)
- Bento surface layering (canvas #E9EFF7 -> card #FFFFFF -> pill #F1F5FB, hairline 0.07 alpha),
  >=3:1 typographic contrast with tabular-nums, zero emoji system icons (all crisp inline SVG),
  native SVG horseshoe/ring gauges with unique gradient IDs & round caps, and real-data charts only.
- Continuity Motion (1.7 sliding tab pill, 2.2 in-place refresh morph, prefers-reduced-motion).

Audit Fixes Baked Into v3 (all P0 + P1 + P2 resolved):
- P0-1: Session-incremental turnover weighting (`baseAmt` anchored on open, never locking morning cumulative
        turnover onto a 1-second mid-session spike) + explicit mode label ("瞬时折溢价" vs "会话加权(N点)")
        + date-bound `LIVE_WPREM_MEM` preventing cross-day pollution.
- P0-2: Trading-minute baseline interpolation (clamps lunch break 11:30-13:00 at 120m; 13:00-13:15 interpolates 0..15m).
- P0-3: Strict `last > 0 && pre > 0` guard on Tab 3 stock % changes (suspended/unmatched stocks show `-`, never `-100%`).
- P1-4/5/6/7: Mutual-exclusion `inFlight` lock, 10s AbortController & JSONP timeouts, JSONP global cleanup,
              call-auction guard (09:15-09:29 never wipes table or pollutes curve), max-valid timestamp across pool,
              full 40-stock live quote sync on Tab 3 including automatic refresh on date-pair change.
- P2: Pause auto-poll when market closed or tab hidden (`visibilitychange`), `TextDecoder('gbk')` safe decode,
      Beijing local date fallback, and prominent stale-snapshot alert banners on Tab 2 & Tab 3 when live date > snapshot date.
"""

import json
from datetime import datetime
from pathlib import Path

from config import BASE_DIR, BROAD_ETFS, PREM_MILD_BP, PREM_STRONG_BP, VOL_RATIO_ELEVATED, VOL_RATIO_SURGE
from etf_flow_engine import get_daily_flow_summary, get_intraday_dashboard_data
from pcf_tracker_engine import analyze_pcf
from storage import get_conn, init_db

DIST_DIR = BASE_DIR / "dist"


def _load_baselines_dict() -> dict:
    init_db()
    conn = get_conn()
    rows = conn.execute("SELECT code, hhmm, avg_cum_amt_yuan FROM intraday_baseline ORDER BY code, hhmm").fetchall()
    conn.close()
    out = {}
    for r in rows:
        out.setdefault(r["code"], {})[r["hhmm"]] = round(float(r["avg_cum_amt_yuan"]), 2)
    return out


MAX_PCF_PAIRS_HTML = 15  # 网页端仅内嵌最近 15 个交易日跨日对比，锁定单文件体积 <1 MB


def build_snapshot_payload() -> dict:
    intra = get_intraday_dashboard_data()
    daily = get_daily_flow_summary()
    pcf_latest = analyze_pcf()
    baselines = _load_baselines_dict()

    pcf_by_pair = {}
    avail = pcf_latest.get("avail_dates", []) if pcf_latest.get("ok") else []
    if avail:
        max_pairs = min(len(avail) - 1, MAX_PCF_PAIRS_HTML)
        for i in range(max_pairs):
            curr_d, prev_d = avail[i], avail[i + 1]
            key = f"{prev_d}→{curr_d}"
            pcf_by_pair[key] = analyze_pcf(curr_date=curr_d, prev_date=prev_d)
        if not pcf_by_pair:
            pcf_by_pair[f"基线→{avail[0]}"] = pcf_latest

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "snapshot_date": intra.get("trade_date") or datetime.now().strftime("%Y-%m-%d"),
        "broad_etfs": BROAD_ETFS,
        "baselines": baselines,
        "thresholds": {
            "vol_surge": VOL_RATIO_SURGE,
            "vol_elev": VOL_RATIO_ELEVATED,
            "prem_strong": PREM_STRONG_BP,
            "prem_mild": PREM_MILD_BP,
        },
        "intraday": intra,
        "daily": daily,
        "pcf_pairs": list(pcf_by_pair.keys()),
        "pcf_by_pair": pcf_by_pair,
    }


HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover" />
<meta name="format-detection" content="telephone=no" />
<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate" />
<meta http-equiv="Pragma" content="no-cache" />
<meta http-equiv="Expires" content="0" />
<title>ETF实时申赎与18罗汉看板</title>
<style>
  /* VIS Semantic Tokens (oled-micro-ui vis + local investment redline: 升蓝降橙、红仅告警, WCAG AA verified) */
  :root {
    --vis-canvas: #E8EEF7;
    --vis-card: #FFFFFF;
    --vis-surface-1: #F1F5FB;
    --vis-surface-2: #E2EAF6;
    --vis-hairline: rgba(15, 23, 42, 0.075);
    --vis-shadow: 0 8px 24px rgba(15, 23, 42, 0.055);
    --vis-text-primary: #121C33;
    --vis-text-meta: #475569;      /* WCAG 7.58:1 on white — used for all timestamps/units/sub-values */
    --vis-text-secondary: #525E75; /* WCAG 6.45:1 on white */
    --vis-text-muted: #8A94A6;     /* Decorative only */
    --vis-primary: #2563EB;        /* 升 / 净申购 / 正溢价 / 主动加仓 */
    --vis-primary-soft: #EFF6FF;
    --vis-track-primary: #DEE8FC;
    --vis-secondary: #EA580C;      /* 降 / 净赎回 / 折价 / 主动减仓 */
    --vis-secondary-soft: #FFF7ED;
    --vis-track-secondary: #FCE6DB;
    --vis-alert: #DC2626;          /* 仅用于告警：单基主导 / 低置信 / 数据过期 / 异常 */
    --vis-alert-soft: #FEF2F2;
    --vis-alert-line: #FECACA;
    --vis-radius-bento: 20px;
    --vis-radius-pill: 12px;
    --ease-spring: cubic-bezier(0.22, 1, 0.36, 1);
  }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  html, body {
    margin: 0; padding: 0; background: var(--vis-canvas); color: var(--vis-text-primary);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "PingFang SC", "Helvetica Neue", sans-serif;
    font-size: 13px; line-height: 1.45; -webkit-font-smoothing: antialiased;
  }
  .tnum { font-variant-numeric: tabular-nums; font-feature-settings: "tnum"; }
  .icon { width: 14px; height: 14px; stroke: currentColor; fill: none; stroke-width: 1.75; stroke-linecap: round; stroke-linejoin: round; vertical-align: -2px; flex-shrink: 0; }
  .icon-sm { width: 12px; height: 12px; }

  /* Sticky Top Glass Header */
  .topbar {
    position: sticky; top: 0; z-index: 40;
    background: rgba(255, 255, 255, 0.88);
    backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px);
    border-bottom: 1px solid var(--vis-hairline);
    padding: 10px 14px 10px;
  }
  .topbar-inner { max-width: 1180px; margin: 0 auto; }
  .topbar-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .brand { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .status-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--vis-primary); flex-shrink: 0; }
  .status-dot.live { box-shadow: 0 0 0 0 rgba(37, 99, 235, 0.55); animation: pulseBlue 2s infinite; }
  .status-dot.idle { background: #64748B; }
  .status-dot.alert { background: var(--vis-alert); }
  @keyframes pulseBlue { 0% { box-shadow: 0 0 0 0 rgba(37,99,235,.55); } 70% { box-shadow: 0 0 0 7px rgba(37,99,235,0); } 100% { box-shadow: 0 0 0 0 rgba(37,99,235,0); } }
  .brand-title { font-size: 15px; font-weight: 700; letter-spacing: -0.2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  .top-actions { display: flex; align-items: center; gap: 7px; flex-shrink: 0; }
  .time-chip { font-size: 11px; font-weight: 600; color: var(--vis-text-meta); background: var(--vis-surface-1); padding: 4px 9px; border-radius: 999px; }

  /* Pattern 2.2: In-place morphing refresh button */
  .refresh-btn {
    display: inline-flex; align-items: center; gap: 5px;
    border: none; background: var(--vis-primary); color: #fff;
    padding: 5px 11px; border-radius: 999px; font-size: 11.5px; font-weight: 600;
    cursor: pointer; transition: transform 160ms var(--ease-spring), background 200ms ease, opacity 160ms ease;
  }
  .refresh-btn:active { transform: scale(0.95); }
  .refresh-btn:disabled { opacity: 0.72; cursor: wait; }
  .refresh-btn.done { background: #1E40AF; }
  .refresh-btn.spinning .icon { animation: spin360 0.8s linear infinite; }
  @keyframes spin360 { to { transform: rotate(360deg); } }

  /* Pattern 1.7: Elastic shared pill tab bar (4 tabs, transform only, zero reflow) */
  .seg-shell {
    position: relative; margin-top: 9px; display: grid; grid-template-columns: repeat(4, 1fr);
    background: var(--vis-surface-1); padding: 3px; border-radius: 12px;
  }
  .seg-indicator {
    position: absolute; top: 3px; left: 3px; width: calc((100% - 6px) / 4); height: calc(100% - 6px);
    background: var(--vis-card); border-radius: 9px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.08);
    transition: transform 260ms var(--ease-spring);
    pointer-events: none;
  }
  .seg-btn {
    position: relative; z-index: 1; border: none; background: transparent;
    padding: 7px 2px; font-size: 11.5px; font-weight: 600; color: var(--vis-text-secondary);
    cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 4px;
    transition: color 180ms ease; white-space: nowrap;
  }
  .seg-btn.active { color: var(--vis-text-primary); }

  /* Methodology / Formula Cards */
  .formula-box {
    background: var(--vis-surface-1); border-radius: 12px; padding: 10px 12px; margin: 7px 0;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 11.5px; color: var(--vis-text-primary); line-height: 1.55; overflow-x: auto;
  }
  .step-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin: 8px 0 10px; }
  @media (max-width: 760px) { .step-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  .step-card { background: var(--vis-surface-1); border-radius: 12px; padding: 10px 11px; }
  .step-num { font-size: 10.5px; font-weight: 700; color: var(--vis-primary); margin-bottom: 3px; }
  .step-title { font-size: 12.5px; font-weight: 700; color: var(--vis-text-primary); margin-bottom: 3px; }
  .step-desc { font-size: 11px; color: var(--vis-text-meta); line-height: 1.4; }
  .pitfall-list { margin: 6px 0 0; padding-left: 16px; color: var(--vis-text-meta); font-size: 12px; line-height: 1.65; }
  .pitfall-list li { margin-bottom: 4px; }

  /* Main Container */
  .wrap { max-width: 1180px; margin: 0 auto; padding: 12px 12px calc(28px + env(safe-area-inset-bottom)); }
  .pane { animation: paneIn 220ms var(--ease-spring); }
  @keyframes paneIn { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }

  /* Banners */
  .strip {
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;
    background: var(--vis-card); border: 1px solid var(--vis-hairline);
    border-radius: 14px; padding: 9px 13px; margin-bottom: 10px; font-size: 11.5px; color: var(--vis-text-meta);
  }
  .strip-controls { display: inline-flex; align-items: center; gap: 8px; }
  .strip label { display: inline-flex; align-items: center; gap: 4px; font-weight: 600; color: var(--vis-text-primary); cursor: pointer; }
  .alert-banner {
    display: flex; align-items: flex-start; gap: 8px;
    background: var(--vis-alert-soft); border: 1px solid var(--vis-alert-line); color: #991B1B;
    border-radius: 14px; padding: 9px 12px; margin-bottom: 10px; font-size: 12px; font-weight: 500;
  }
  .info-banner {
    display: flex; align-items: flex-start; gap: 8px;
    background: var(--vis-card); border: 1px solid var(--vis-hairline); color: var(--vis-text-meta);
    border-radius: 14px; padding: 9px 12px; margin-bottom: 10px; font-size: 11.5px;
  }

  /* Bento Grid & Cards */
  .bento-kpi { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 10px; }
  @media (max-width: 900px) { .bento-kpi { grid-template-columns: repeat(2, 1fr); } }
  .card {
    background: var(--vis-card); border: 1px solid var(--vis-hairline);
    border-radius: var(--vis-radius-bento); box-shadow: var(--vis-shadow);
    padding: 14px 15px; margin-bottom: 10px;
  }
  .bento-kpi .card { margin-bottom: 0; display: flex; flex-direction: column; justify-content: space-between; min-height: 114px; padding: 13px 14px; }
  .card-kicker { font-size: 11px; font-weight: 600; color: var(--vis-text-meta); display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 6px; }
  .card-hero { font-size: 28px; font-weight: 700; letter-spacing: -0.6px; line-height: 1.1; margin: 2px 0 6px; }
  .card-hero.sm { font-size: 20px; letter-spacing: -0.3px; }
  .card-foot { font-size: 11px; color: var(--vis-text-meta); line-height: 1.4; }
  .ring-card-body { display: flex; align-items: center; justify-content: space-between; gap: 10px; }

  .grid-2 { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 10px; }
  .grid-2 > * { min-width: 0; }
  @media (max-width: 840px) { .grid-2 { grid-template-columns: minmax(0, 1fr); } }

  /* Semantic Colors (升蓝降橙、红仅告警) */
  .up { color: var(--vis-primary); }
  .down { color: var(--vis-secondary); }
  .alert-txt { color: var(--vis-alert); }
  .badge { display: inline-flex; align-items: center; gap: 3px; padding: 2px 7px; border-radius: 999px; font-size: 10.5px; font-weight: 600; white-space: nowrap; }
  .b-up { background: var(--vis-primary-soft); color: var(--vis-primary); }
  .b-down { background: var(--vis-secondary-soft); color: var(--vis-secondary); }
  .b-alert { background: var(--vis-alert-soft); color: var(--vis-alert); }
  .b-neutral { background: var(--vis-surface-1); color: var(--vis-text-secondary); }

  /* R5C9 Dual Split Progress Bar */
  .split-bar { height: 7px; border-radius: 999px; background: var(--vis-surface-1); overflow: hidden; display: flex; gap: 2px; margin: 6px 0 5px; }
  .split-up { background: var(--vis-primary); border-radius: 999px; }
  .split-down { background: var(--vis-secondary); border-radius: 999px; }
  .split-neu { background: #CBD5E1; border-radius: 999px; }

  /* Section Header & Controls */
  .sec-hd { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }
  .sec-hd h2 { margin: 0; font-size: 14px; font-weight: 700; letter-spacing: -0.1px; }
  .sec-meta { font-size: 11px; font-weight: 500; color: var(--vis-text-meta); }
  .controls { display: flex; flex-wrap: wrap; gap: 7px; align-items: center; margin-bottom: 10px; }
  select, input[type="search"] {
    border: 1px solid var(--vis-hairline); background: var(--vis-surface-1); color: var(--vis-text-primary);
    border-radius: 10px; padding: 6px 10px; font-size: 12px; font-weight: 500; outline: none;
  }
  input[type="search"] { flex: 1; min-width: 150px; }
  .chip-row { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 4px; margin-bottom: 9px; -webkit-overflow-scrolling: touch; }
  .chip {
    flex: 0 0 auto; border: none; background: var(--vis-surface-1); color: var(--vis-text-secondary);
    border-radius: 999px; padding: 6px 12px; font-size: 11.5px; font-weight: 600; cursor: pointer;
    transition: background 150ms ease, color 150ms ease;
  }
  .chip.active { background: var(--vis-text-primary); color: #fff; }

  /* Clean Borderless Tables */
  .tbl-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; border-radius: 12px; }
  table { width: 100%; border-collapse: collapse; font-size: 11.5px; }
  th, td { padding: 8px 7px; border-bottom: 1px solid var(--vis-surface-1); text-align: right; white-space: nowrap; }
  th { background: var(--vis-surface-1); color: var(--vis-text-meta); font-weight: 600; position: sticky; top: 0; z-index: 2; }
  th:first-child { border-radius: 8px 0 0 8px; }
  th:last-child { border-radius: 0 8px 8px 0; }
  th.l, td.l { text-align: left; }
  th.sticky-col, td.sticky-col { position: sticky; left: 0; background: var(--vis-card); z-index: 1; box-shadow: 4px 0 8px rgba(15,23,42,.03); }
  th.sticky-col { background: var(--vis-surface-1); z-index: 3; }
  .sub-code { font-size: 10.5px; color: var(--vis-text-meta); font-weight: 500; }

  /* Industry Bar Rows */
  .ind-row { padding: 8px 0; border-bottom: 1px solid var(--vis-surface-1); }
  .ind-row:last-child { border-bottom: none; }
  .ind-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 5px; }
  .ind-track { height: 7px; background: var(--vis-track-primary); border-radius: 999px; overflow: hidden; margin-bottom: 4px; }
  .ind-fill { height: 100%; border-radius: 999px; background: var(--vis-primary); }
  .ind-fill.down-fill { background: var(--vis-secondary); }
  .ind-sub { font-size: 11px; color: var(--vis-text-meta); display: flex; justify-content: space-between; flex-wrap: wrap; gap: 4px; }

  .tip-pill {
    font-size: 11.5px; color: var(--vis-text-primary); background: var(--vis-surface-1);
    border-radius: 10px; padding: 7px 10px; margin-top: 8px; min-height: 31px;
  }
  .hidden { display: none !important; }
  footer { text-align: center; color: var(--vis-text-meta); font-size: 11px; margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--vis-hairline); }

  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation-duration: 0.01ms !important; transition-duration: 0.01ms !important; }
  }
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="topbar-row">
      <div class="brand">
        <span class="status-dot idle" id="liveDot" aria-hidden="true"></span>
        <div class="brand-title">ETF 实时申赎 &amp; 18 罗汉</div>
      </div>
      <div class="top-actions">
        <span class="time-chip tnum" id="topMeta">加载中</span>
        <button class="refresh-btn" id="btnLiveNow" type="button">
          <svg class="icon" viewBox="0 0 24 24"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/></svg>
          <span id="btnLiveLabel">刷新</span>
        </button>
      </div>
    </div>
    <nav class="seg-shell" role="tablist">
      <div class="seg-indicator" id="segIndicator"></div>
      <button class="seg-btn active" data-tab="intraday" data-idx="0" role="tab">
        <svg class="icon icon-sm" viewBox="0 0 24 24"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>盘中申赎
      </button>
      <button class="seg-btn" data-tab="daily" data-idx="1" role="tab">
        <svg class="icon icon-sm" viewBox="0 0 24 24"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>60日份额
      </button>
      <button class="seg-btn" data-tab="pcf" data-idx="2" role="tab">
        <svg class="icon icon-sm" viewBox="0 0 24 24"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>18罗汉
      </button>
      <button class="seg-btn" data-tab="guide" data-idx="3" role="tab">
        <svg class="icon icon-sm" viewBox="0 0 24 24"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>口径原理
      </button>
    </nav>
  </div>
</header>

<main class="wrap">
  <!-- TAB 1: INTRADAY LIVE -->
  <section id="tab-intraday" class="pane">
    <div class="strip">
      <span id="liveStatusText" class="tnum">正在直连腾讯官方实时行情（IOPV + 内外盘 + 成交额）...</span>
      <div class="strip-controls">
        <label><input type="checkbox" id="chkAutoPoll" checked /> 盘中自动轮询</label>
        <select id="pollInterval" aria-label="轮询间隔" style="padding:3px 7px;font-size:11px;">
          <option value="15000">15秒</option>
          <option value="30000" selected>30秒</option>
          <option value="60000">60秒</option>
        </select>
      </div>
    </div>
    <div id="intraStaleAlert" class="alert-banner hidden"></div>
    <div class="info-banner">
      <svg class="icon" style="color:var(--vis-primary);margin-top:1px;" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
      <div><strong>口径与色彩约定：</strong><span class="up">蓝色=净申购/正溢价/放量上行</span>，<span class="down">橙色=净赎回/折价/回落</span>，<span class="alert-txt">红色=仅用于告警</span>。折溢价采用<strong>本会话自打开后的增量成交加权</strong>（未累积新成交前明确标为「瞬时」），午休 11:30–13:00 按真实交易分钟钳位。纯数据研究监测，无买卖/仓位建议。</div>
    </div>

    <div class="bento-kpi" id="intraKpis"></div>

    <div class="grid-2">
      <div class="card">
        <div class="sec-hd"><h2>盘中实时轨迹（真实采样点）</h2><span class="sec-meta tnum" id="intraPtsMeta"></span></div>
        <div id="intraSvg"></div>
      </div>
      <div class="card">
        <div class="sec-hd"><h2>历史校准表（对齐全市场A股股票ETF日终流向）</h2><span class="sec-meta">蓝底=当前状态</span></div>
        <div class="tbl-wrap">
          <table>
            <thead><tr><th class="l">状态桶</th><th>N</th><th>增加%</th><th>中位(亿)</th><th>IQR(亿)</th><th>置信度</th></tr></thead>
            <tbody id="calBody"></tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="sec-hd">
        <h2>36 只纯宽基 ETF 实时监测（已剔除行业ETF）</h2>
        <span class="sec-meta tnum" id="intraPremModeTag"></span>
      </div>
      <div class="controls">
        <select id="intraCat" aria-label="宽基类别"><option value="">全部类别</option></select>
        <select id="intraSort" aria-label="排序方式">
          <option value="excess_yi">按超额成交排序</option>
          <option value="vol_ratio">按同时段量比排序</option>
          <option value="w_prem_bp">按折溢价排序</option>
          <option value="amt_yi">按成交额排序</option>
        </select>
      </div>
      <div class="tbl-wrap">
        <table>
          <thead>
            <tr>
              <th class="l sticky-col">名称 / 代码</th><th class="l">类别</th>
              <th>现价</th><th>实时IOPV</th><th>即时bp</th><th>会话加权bp</th>
              <th>同时段量比</th><th>成交(亿)</th><th>超额(亿)</th><th>主买%</th><th>盘中判断</th>
            </tr>
          </thead>
          <tbody id="intraBody"></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 2: DAILY 60D UNIFIED -->
  <section id="tab-daily" class="pane hidden">
    <div id="dailyStaleAlert" class="alert-banner hidden"></div>
    <div class="chip-row" id="dailyUnivChips">
      <button class="chip active" data-u="a_equity" type="button">全市场 A 股股票型 ETF（主口径·对齐晨报）</button>
      <button class="chip" data-u="broad_all" type="button">全市场标准宽基全池（含去单基极值）</button>
    </div>
    <div id="dailySkewAlert" class="alert-banner hidden"></div>
    <div class="info-banner" id="dailyInfoBanner"></div>
    <div class="bento-kpi" id="dailyKpis"></div>

    <div class="grid-2">
      <div class="card">
        <div class="sec-hd"><h2 id="dailyChartTitle">近 60 日每日真实净申赎（亿元）</h2><span class="sec-meta tnum" id="dailySpan"></span></div>
        <div id="dailySvg"></div>
        <div class="tip-pill tnum" id="dailyTip">轻点上方任意交易日柱子查看当日净申赎、去单基异动与申赎广度</div>
      </div>
      <div class="card">
        <div class="sec-hd"><h2>按类别拆解（当日 vs 5日累计）</h2><span class="sec-meta tnum" id="dailyLatestDate"></span></div>
        <div class="tbl-wrap" style="max-height:260px;">
          <table>
            <thead><tr><th class="l">类别</th><th>只数</th><th>当日(亿)</th><th>5日累计(亿)</th><th>总规模(亿)</th></tr></thead>
            <tbody id="dailyCatBody"></tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="sec-hd"><h2>最新交易日 · 净赎回 TOP15</h2><span class="sec-meta down">主要流出</span></div>
        <div class="tbl-wrap">
          <table>
            <thead><tr><th class="l sticky-col">名称 / 代码</th><th class="l">类别</th><th>净申赎(亿)</th><th>份额变动(万)</th><th>总规模(亿)</th></tr></thead>
            <tbody id="dailyOutBody"></tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <div class="sec-hd"><h2>最新交易日 · 净申购 TOP15</h2><span class="sec-meta up">主要流入</span></div>
        <div class="tbl-wrap">
          <table>
            <thead><tr><th class="l sticky-col">名称 / 代码</th><th class="l">类别</th><th>净申赎(亿)</th><th>份额变动(万)</th><th>总规模(亿)</th></tr></thead>
            <tbody id="dailyInBody"></tbody>
          </table>
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 3: 18 ACTIVE ETF PCF -->
  <section id="tab-pcf" class="pane hidden">
    <div id="pcfStaleAlert" class="alert-banner hidden"></div>
    <div class="info-banner" id="pcfNotice"></div>
    <div class="controls">
      <span class="sec-meta">对比区间：</span>
      <select id="pcfPairSel" aria-label="对比区间"></select>
      <span class="sec-meta tnum" id="pcfLiveStockMeta"></span>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="sec-hd"><h2>细分行业 TOP15（调仓 + 股价双因子）</h2></div>
        <div id="pcfIndBox"></div>
      </div>
      <div class="card">
        <div class="sec-hd">
          <h2>集体共识持仓 TOP30（含实时涨跌与防扭曲）</h2>
          <select id="pcfConsSort" aria-label="共识排序">
            <option value="avg_weight">按平均权重</option>
            <option value="holders_curr">按持有基金数</option>
            <option value="rebal_pp">按净调仓贡献</option>
            <option value="live_pct">按实时涨跌幅</option>
          </select>
        </div>
        <div class="tbl-wrap">
          <table>
            <thead>
              <tr><th class="l sticky-col">排名 / 股票</th><th class="l">行业</th><th>实时涨跌</th><th>均权</th><th>中位</th><th>基金数</th><th>总变化</th><th>调仓/股价</th><th class="l">集中度审计</th></tr>
            </thead>
            <tbody id="pcfConsBody"></tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="sec-hd"><h2>每日主动调仓明细（每单位 ±5% 阈值，剔除被动申赎）</h2></div>
      <div class="chip-row" id="pcfChips"></div>
      <div class="controls">
        <input type="search" id="pcfSearch" placeholder="搜索基金名、股票名、代码或行业..." />
      </div>
      <div class="tbl-wrap">
        <table>
          <thead>
            <tr><th class="l sticky-col">股票 / 基金</th><th class="l">行业</th><th>类型</th><th>幅度</th><th>持股变化(万)</th><th>权重变化</th><th>前 → 后(万股)</th></tr>
          </thead>
          <tbody id="pcfChgBody"></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 4: METHODOLOGY & PRINCIPLES -->
  <section id="tab-guide" class="pane hidden">
    <div class="info-banner">
      <svg class="icon" style="color:var(--vis-primary);margin-top:1px;" viewBox="0 0 24 24"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>
      <div><strong>设计总纲：</strong>本看板所有指标均基于免费公开/交易所官方数据构建，严格区分<strong>「盘中实时代理信号（Tab 1）」</strong>与<strong>「盘后官方真实份额/清单（Tab 2 &amp; Tab 3）」</strong>，色彩约定为 <span class="up">升蓝</span> / <span class="down">降橙</span> / <span class="alert-txt">红仅告警</span>，不输出仓位、买点或买卖指令。</div>
    </div>

    <!-- GUIDE CARD 1: TAB 1 -->
    <div class="card">
      <div class="sec-hd">
        <h2>Tab 1 · 盘中实时申赎监测（36 只纯宽基代表池）</h2>
        <span class="badge b-up">实时直连 · 代理推断</span>
      </div>
      <div class="sec-meta" style="margin-bottom:8px;">免费公开渠道盘中拿不到交易所实时申赎份额，因此基于 ETF <strong>一二级市场套利机制</strong>，用实时价差与量能反推申赎压力，再查历史校准表给出经验概率。</div>

      <div class="step-grid">
        <div class="step-card">
          <div class="step-num">STEP 01 · 直连采样</div>
          <div class="step-title">腾讯 HTTPS 实时快照</div>
          <div class="step-desc">浏览器直连 <code>qt.gtimg.cn</code> 拉取 36 只纯宽基的现价、交易所实时 IOPV（参考净值）、累计成交额、外盘/内盘（不依赖电脑开机）。</div>
        </div>
        <div class="step-card">
          <div class="step-num">STEP 02 · 价差与量比</div>
          <div class="step-title">折溢价 × 交易分钟量比</div>
          <div class="step-desc">算相对 IOPV 的折溢价（bp），并与近 20 日同一交易分钟的累计成交均额比值，消除早尾盘 U 型成交干扰。</div>
        </div>
        <div class="step-card">
          <div class="step-num">STEP 03 · 状态分桶</div>
          <div class="step-title">单只与全池信号归类</div>
          <div class="step-desc">按量比与折溢价阈值划分 6 个状态桶；放量但折溢价贴近 0 时不硬猜方向，明确标为「放量·方向不明」。</div>
        </div>
        <div class="step-card">
          <div class="step-num">STEP 04 · 历史查表</div>
          <div class="step-title">60 日真实份额校准</div>
          <div class="step-desc">用过去 60 天同类日去对照全市场 A 股股票 ETF 的真实日终流向，给出胜率、中位数、四分位 IQR 与置信度。</div>
        </div>
      </div>

      <div class="formula-box">
        <div><strong>1) 即时折溢价 (bp)</strong> = (现价 − 实时IOPV) ÷ 实时IOPV × 10000</div>
        <div><strong>2) 会话加权折溢价 (bp)</strong> = Σ(本会话新增成交额 × 该时刻即时折溢价) ÷ 本会话累计新增成交额</div>
        <div><strong>3) 同时段量比</strong> = 当日实时累计成交额 ÷ 近 20 日同一交易分钟均值（午休 11:30–13:00 钳位为 120 分钟）</div>
        <div><strong>4) 主动买%</strong> = 外盘成交量 ÷ (外盘成交量 + 内盘成交量) × 100%</div>
      </div>

      <div class="grid-2" style="margin-top:10px;">
        <div>
          <div style="font-weight:700;font-size:12.5px;margin-bottom:6px;">金融套利传导机理与判定阈值</div>
          <div class="tbl-wrap">
            <table>
              <thead><tr><th class="l">盘中状态</th><th class="l">触发阈值（量比 / 加权折溢价）</th><th class="l">套利机理含义</th></tr></thead>
              <tbody>
                <tr><td class="l"><span class="badge b-up">放量·申购压力</span></td><td class="l tnum">量比 ≥ 1.50x 且 ≥ +8bp（或 ≥ +3bp &amp; 主买 ≥ 55%）</td><td class="l">场内猛买推高溢价 → 套利盘一级申购补货</td></tr>
                <tr><td class="l"><span class="badge b-down">放量·赎回压力</span></td><td class="l tnum">量比 ≥ 1.50x 且 ≤ −8bp（或 ≤ −3bp &amp; 主买 ≤ 45%）</td><td class="l">场内猛卖砸出折价 → 套利盘一级赎回套利</td></tr>
                <tr><td class="l"><span class="badge b-alert">放量·方向不明</span></td><td class="l tnum">量比 ≥ 1.50x 但折溢价与主买居中</td><td class="l">买卖对敲换手大、无单边套利主导，拒绝硬猜</td></tr>
                <tr><td class="l"><span class="badge b-up">偏申购(弱)</span> / <span class="badge b-down">偏赎回(弱)</span></td><td class="l tnum">量比 1.15–1.50x 配 ±3bp，或常温配 ±8bp</td><td class="l">温和单边倾向，次日须以官方日终份额复核</td></tr>
              </tbody>
            </table>
          </div>
        </div>
        <div>
          <div style="font-weight:700;font-size:12.5px;margin-bottom:6px;color:var(--vis-alert);">Tab 1 边界与必须警惕的盲区</div>
          <ul class="pitfall-list">
            <li><strong>非真实申赎份额：</strong>若大资金走大宗协商、或顺着买盘悄悄派发（未砸出明显折价），折溢价代理信号会钝化，必须等次日 Tab 2 官方日终份额核验。</li>
            <li><strong>IOPV 失真场景：</strong>成份股大面积涨跌停或停牌时，交易所 IOPV 滞后，折溢价会虚高或虚低。</li>
            <li><strong>半路打开与沙箱限制：</strong>浏览器页面只对打开后的真实增量成交加权（刚打开时为瞬时折溢价）；Magpie 沙箱下切出页面不保留旧轨迹。</li>
            <li><strong>放量桶小样本警示：</strong>60 日窗口内极端放量天数有限，当四分位 IQR 跨零或样本 &lt; 8 天时系统会红标低置信，切勿当高胜率预测。</li>
          </ul>
        </div>
      </div>
    </div>

    <!-- GUIDE CARD 2 & 3 -->
    <div class="grid-2">
      <div class="card">
        <div class="sec-hd">
          <h2>Tab 2 · 60日官方真实份额</h2>
          <span class="badge b-neutral">交易所一手真数 · 按日更新</span>
        </div>
        <div class="formula-box">
          <div><strong>单只净申赎(亿)</strong> = (当日官方总份额 − 上日官方总份额) × 收盘价 ÷ 10⁸</div>
          <div><strong>去单基极值流向</strong> = 全池合计 − 当日绝对值最大单只 ETF 净申赎</div>
        </div>
        <ul class="pitfall-list">
          <li><strong>数据来源：</strong>上交所（<code>ETFGM_SEARCH_L</code>）与深交所（<code>fund_scale_daily_szse</code>）盘后官方公布的全市场 ETF 总份额，100% 真实份额变动。</li>
          <li><strong>统一双口径（对齐晨报 + 防单点扭曲）：</strong>默认主口径为<strong>全市场 A 股股票型 ETF（~1,421 只，剔除债/货/商品/QDII）</strong>，与主流券商晨报一致；可一键切换<strong>全市场标准宽基（~206 只）</strong>。</li>
          <li><strong>单基扭曲告警：</strong>遵循“大权重/单点失真时必看广度”原则，当某 1 只巨无霸 ETF 的单边申赎把整个宽基池正负号拉反时，顶部自动弹红标告警并单列剔除该单基后的真实流向。</li>
        </ul>
      </div>

      <div class="card">
        <div class="sec-hd">
          <h2>Tab 3 · 18罗汉主动 ETF PCF</h2>
          <span class="badge b-neutral">每日盘前清单 · 实时涨跌联动</span>
        </div>
        <div class="formula-box">
          <div><strong>估算总持股</strong> = PCF 每单位股数 × (基金总份额 ÷ 最小申赎单位份额)</div>
          <div><strong>主动调仓判定</strong>：|今每单位股数 − 昨每单位股数| ÷ 昨每单位股数 ≥ 5%</div>
          <div><strong>双因子精确拆解</strong>：Δ权重 = 调仓贡献(今股数×昨股价) + 股价贡献(今股数×Δ股价)</div>
        </div>
        <ul class="pitfall-list">
          <li><strong>为何快一个季度：</strong>普通主动公募按季披露前十大重仓，而全部 18 只主动管理型股票 ETF（上交所 9 只 <code>581xxx</code> + 深交所 9 只 <code>1589xx</code>）每早必须公开全量 PCF 成份股。</li>
          <li><strong>剔除基民申赎干扰：</strong>只看「每最小申赎单位」的股数变化比例，排除资金申赎导致的等比例扩缩。</li>
          <li><strong>反扭曲双审计：</strong>(1) 个股同时列平均权重与持仓中位数，持有基金 ≤ 2 只或最大单基占比 ≥ 55% 红标<strong>单基主导/高集中度</strong>；(2) 行业总权重变化与净调仓方向相反时红标<strong>市值拖累·逆势加仓</strong>或<strong>涨价虚增·暗中减仓</strong>。</li>
        </ul>
      </div>
    </div>

    <!-- REFRESH BOUNDARY SUMMARY TABLE -->
    <div class="card">
      <div class="sec-hd"><h2>点顶部「刷新」时的更新边界总表</h2><span class="sec-meta">区分前端实时 vs 本地每日同步</span></div>
      <div class="tbl-wrap">
        <table>
          <thead><tr><th class="l">模块与字段</th><th class="l">点「刷新」是否实时变？</th><th class="l">更新机制说明</th></tr></thead>
          <tbody>
            <tr><td class="l"><strong>Tab 1：36 只宽基现价 / IOPV / 折溢价 / 量比 / 主动买%</strong></td><td class="l"><span class="badge b-up">实时刷新</span></td><td class="l">浏览器直连腾讯 HTTPS，盘中每 15–60 秒可自动轮询，不依赖本机开机</td></tr>
            <tr><td class="l"><strong>Tab 3：共识 TOP30 个股「实时涨跌」列</strong></td><td class="l"><span class="badge b-up">实时刷新</span></td><td class="l">浏览器直连腾讯 HTTPS 批量拉全 40 只，切换对比区间自动补拉</td></tr>
            <tr><td class="l"><strong>Tab 1 20日量比基准 &amp; 60日校准表</strong></td><td class="l"><span class="badge b-neutral">按日/周更新</span></td><td class="l">内嵌在页面底座中，超过 5 天未重导顶部会自动弹出红色基准漂移提示</td></tr>
            <tr><td class="l"><strong>Tab 2：60日官方份额 &amp; Tab 3：18罗汉 PCF 清单</strong></td><td class="l"><span class="badge b-neutral">按交易日更新</span></td><td class="l">交易所本身每日仅发布一次；本地跑 <code>cli.py</code> 重导发布后自动同步至同一链接</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </section>

  <footer id="footMeta" class="tnum"></footer>
</main>

<script>
const DATA = __SNAPSHOT_JSON__;
let LIVE_INTRA = DATA.intraday;
let LIVE_STOCK_PCT = {};
// Date-bound session-incremental weighted premium store (fixes P0-1 & P1-4)
let SESSION_MEM = { tradeDate: null, ticks: 0, byCode: {} }; // byCode[c] = { baseAmt, lastAmt, incAmt, incPremNum, lastPrem }
let LIVE_DATE_SEEN = DATA.snapshot_date || null;
let curPair = (DATA.pcf_pairs && DATA.pcf_pairs[0]) || null;
let curAction = '全部变动';
let curDailyUniv = DATA.daily?.default_universe || 'a_equity';
let pollTimer = null;
let inFlight = false; // P1-5 mutual-exclusion lock

const ICON_ALERT = '<svg class="icon icon-sm" viewBox="0 0 24 24"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>';

const fS = (v, d=2, suf='') => v == null ? '-' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)}${suf}`;
const cS = (v) => v == null ? '' : (v > 0 ? 'up' : (v < 0 ? 'down' : ''));
const sBadge = (s) => {
  if (!s) return '<span class="badge b-neutral">-</span>';
  if (s.includes('申购')) return `<span class="badge b-up">${s}</span>`;
  if (s.includes('赎回')) return `<span class="badge b-down">${s}</span>`;
  if (s.includes('不明')) return `<span class="badge b-alert">${ICON_ALERT}${s}</span>`;
  return `<span class="badge b-neutral">${s}</span>`;
};

function stockPrefix(code) {
  const c = String(code);
  if (c.startsWith('6') || c.startsWith('5') || c.startsWith('9')) return 'sh' + c;
  if (c.startsWith('4') || c.startsWith('8')) return 'bj' + c;
  return 'sz' + c;
}

// Local Beijing YYYY-MM-DD fallback (fixes P2 UTC timezone shift)
function getBeijingNow() {
  const d = new Date(Date.now() + (new Date().getTimezoneOffset() + 480) * 60000);
  const pad = n => String(n).padStart(2, '0');
  return {
    date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`,
    time: `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`,
    hhmm: `${pad(d.getHours())}${pad(d.getMinutes())}`,
    dow: d.getDay()
  };
}

// Continuous A-share trading minutes (0..240), clamping 11:30-13:00 lunch break at 120 (fixes P0-2)
function hhmmToTradingMin(hhmm) {
  const m = parseInt(hhmm.slice(0, 2), 10) * 60 + parseInt(hhmm.slice(2, 4), 10);
  if (m <= 570) return 0;      // <= 09:30
  if (m <= 690) return m - 570; // 09:30..11:30 -> 0..120
  if (m < 780) return 120;      // 11:30..13:00 -> 120 (clamped)
  if (m <= 900) return 120 + (m - 780); // 13:00..15:00 -> 120..240
  return 240;
}

function interpolateBaseline(bmap, hhmm) {
  if (!bmap) return 0;
  const dedup = new Map();
  for (const [k, v] of Object.entries(bmap)) dedup.set(hhmmToTradingMin(k), Number(v));
  const pts = [...dedup.entries()].sort((a, b) => a[0] - b[0]);
  if (!pts.length) return 0;
  const tn = hhmmToTradingMin(hhmm);
  if (tn <= 0) return pts[0][1] * (1 / Math.max(1, pts[0][0]));
  if (tn >= pts[pts.length - 1][0]) return pts[pts.length - 1][1];
  if (tn <= pts[0][0]) return pts[0][1] * (tn / Math.max(1, pts[0][0]));
  for (let i = 0; i < pts.length - 1; i++) {
    const [t0, v0] = pts[i], [t1, v1] = pts[i + 1];
    if (t0 <= tn && tn <= t1) {
      const frac = (tn - t0) / Math.max(1, t1 - t0);
      return v0 + frac * (v1 - v0);
    }
  }
  return pts[pts.length - 1][1];
}

function classifyRegime(vr, premBp, activeBuy) {
  const th = DATA.thresholds || { vol_surge: 1.5, vol_elev: 1.15, prem_strong: 8, prem_mild: 3 };
  if (vr >= th.vol_surge) {
    if (premBp >= th.prem_strong || (premBp >= th.prem_mild && activeBuy >= 55)) return '放量·申购压力';
    if (premBp <= -th.prem_strong || (premBp <= -th.prem_mild && activeBuy <= 45)) return '放量·赎回压力';
    return '放量·方向不明';
  }
  if (vr >= th.vol_elev) {
    if (premBp >= th.prem_mild) return '偏申购(弱)';
    if (premBp <= -th.prem_mild) return '偏赎回(弱)';
    return '常态';
  }
  if (premBp >= th.prem_strong) return '偏申购(弱)';
  if (premBp <= -th.prem_strong) return '偏赎回(弱)';
  return '常态';
}

function parseTencentLines(text) {
  const out = {};
  for (const raw of text.split('\n')) {
    const m = raw.trim().match(/^v_([a-z]{2}\d{6})="(.*)";?$/);
    if (!m) continue;
    const p = m[2].split('~');
    if (p.length < 40) continue;
    const code = p[2];
    const last = parseFloat(p[3]) || 0;
    const pre = parseFloat(p[4]) || 0;
    const buy = parseFloat(p[7]) || 0;
    const sell = parseFloat(p[8]) || 0;
    const tsRaw = p[30] || '';
    const amtWan = parseFloat(p[57] || p[37]) || 0;
    const shares = parseFloat(p[76]) || 0;
    const iopv = parseFloat(p[78]) || 0;
    // P0-3 fix: only compute % change when last > 0 && pre > 0 (suspended/unmatched => null)
    const pct = (last > 0 && pre > 0) ? ((last - pre) / pre * 100) : null;
    out[code] = {
      code, last, pre, buy, sell,
      active_buy_pct: (buy + sell) > 0 ? (buy / (buy + sell) * 100) : 50,
      amt_yuan: amtWan * 10000,
      shares, iopv, ts_raw: tsRaw, pct
    };
  }
  return out;
}

// Dual-channel real-time fetcher with 10s timeout, GBK TextDecoder, and JSONP global cleanup (fixes P1-5 & P2)
async function fetchTencentLive(syms, timeoutMs = 10000) {
  if (!syms || !syms.length) return {};
  const url = `https://qt.gtimg.cn/q=${syms.join(',')}&_=${Date.now()}`;
  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  try {
    const r = await fetch(url, { mode: 'cors', cache: 'no-store', signal: ctrl ? ctrl.signal : undefined });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const buf = await r.arrayBuffer();
    let txt;
    try { txt = new TextDecoder('gbk').decode(buf); }
    catch (_) { txt = new TextDecoder('utf-8').decode(buf); }
    const parsed = parseTencentLines(txt);
    if (Object.keys(parsed).length > 0) return parsed;
  } catch (_) {
    // Fall through to JSONP <script> fallback
  } finally {
    if (timer) clearTimeout(timer);
  }
  return await new Promise((resolve, reject) => {
    const s = document.createElement('script');
    let settled = false;
    const cleanup = () => {
      for (const sym of syms) { try { delete window['v_' + sym]; } catch (_) {} }
      s.remove();
    };
    const t = setTimeout(() => {
      if (settled) return;
      settled = true; cleanup(); reject(new Error('实时接口超时(10s)'));
    }, timeoutMs);
    s.charset = 'gbk';
    s.src = url;
    s.onload = () => {
      if (settled) return;
      settled = true; clearTimeout(t);
      const lines = [];
      for (const sym of syms) {
        const val = window['v_' + sym];
        if (typeof val === 'string') lines.push(`v_${sym}="${val}";`);
      }
      cleanup();
      resolve(parseTencentLines(lines.join('\n')));
    };
    s.onerror = () => {
      if (settled) return;
      settled = true; clearTimeout(t); cleanup(); reject(new Error('实时接口不可达'));
    };
    document.head.appendChild(s);
  });
}

function updateStaleBanners(liveDate) {
  const snapDate = DATA.snapshot_date || '';
  const dailyDate = DATA.daily?.latest_date || '';
  const pcfCurr = DATA.pcf_by_pair?.[curPair]?.curr_date || '';

  const showBanner = (id, msg) => {
    const el = document.getElementById(id);
    if (!el) return;
    if (msg) { el.innerHTML = `${ICON_ALERT}<div>${msg}</div>`; el.classList.remove('hidden'); }
    else { el.classList.add('hidden'); }
  };

  if (liveDate && snapDate && liveDate > snapDate) {
    const daysDiff = Math.round((new Date(liveDate) - new Date(snapDate)) / 86400000);
    showBanner('intraStaleAlert', daysDiff >= 5
      ? `<strong>基准提示：</strong>当前实时日期为 ${liveDate}，内嵌 20 日量比基准与 60 日校准表仍基于 ${snapDate}（已隔 ${daysDiff} 天），量比可能存在漂移，待晚间自动同步后更新。`
      : '');
  } else {
    showBanner('intraStaleAlert', '');
  }

  if (liveDate && dailyDate && liveDate > dailyDate) {
    const gap = Math.round((new Date(liveDate) - new Date(dailyDate)) / 86400000);
    // Weekend-aware check: on Mon/Tue gap across Sat+Sun is 3 days; warn when gap >= 4 or >= 2 on Tue-Fri
    const liveDow = new Date(liveDate + 'T00:00:00+08:00').getDay();
    const isLagging = (liveDow === 1) ? (gap >= 4) : (gap >= 2);
    showBanner('dailyStaleAlert', isLagging
      ? `<strong>收盘份额更新提示：</strong>本页官方日终份额数据截至 <code>${dailyDate}</code>（当前交易日 ${liveDate}）。沪深交易所于每日盘后披露官方份额，看板会在交易日晚间 21:00 后自动同步。`
      : '');
  } else {
    showBanner('dailyStaleAlert', '');
  }

  if (liveDate && pcfCurr && liveDate > pcfCurr) {
    showBanner('pcfStaleAlert', `<strong>PCF 清单提示：</strong>18 罗汉持仓结构基于 <code>${pcfCurr}</code> 清单（重仓股涨跌幅为 ${liveDate} 实时值）；当日最新 PCF 会在每个交易日早盘（09:15 / 09:45）自动同步。`);
  } else {
    showBanner('pcfStaleAlert', '');
  }
}

async function syncPcfPairLiveStocks(pairKey) {
  const pcfCur = DATA.pcf_by_pair?.[pairKey];
  if (!pcfCur || !pcfCur.consensus || !pcfCur.consensus.length) return;
  // P1-7 fix: fetch ALL consensus stocks (up to 40) so sorting/switching never leaves blanks
  const missing = pcfCur.consensus.map(x => x.stock_code);
  const syms = missing.map(stockPrefix);
  try {
    const sq = await fetchTencentLive(syms);
    let hit = 0;
    for (const [sc, q] of Object.entries(sq)) {
      LIVE_STOCK_PCT[sc] = q.pct != null ? Number(q.pct.toFixed(2)) : null;
      if (q.pct != null) hit++;
    }
    const bj = getBeijingNow();
    document.getElementById('pcfLiveStockMeta').textContent = `实时涨跌已同步 ${hit}/${syms.length} 只 (${bj.time.slice(0,5)})`;
    renderPcfCons();
  } catch (_) {}
}

function isInTradingWindow(bj) {
  if (bj.dow === 0 || bj.dow === 6) return false;
  return (bj.hhmm >= '0930' && bj.hhmm <= '1131') || (bj.hhmm >= '1300' && bj.hhmm <= '1502');
}

async function refreshLiveNow(manual = false) {
  if (inFlight) return; // P1-5 mutex lock
  inFlight = true;
  const btn = document.getElementById('btnLiveNow');
  const lbl = document.getElementById('btnLiveLabel');
  const dot = document.getElementById('liveDot');
  const st = document.getElementById('liveStatusText');
  btn.disabled = true; btn.classList.add('spinning'); lbl.textContent = '同步中';

  try {
    const etfs = DATA.broad_etfs || [];
    const syms = etfs.map(e => `${e.ex}${e.code}`);
    const quotes = await fetchTencentLive(syms);
    const bj = getBeijingNow();

    // P1-6 fix: take max valid ts_raw across pool instead of trusting only 510300
    let tsRaw = '';
    for (const e of etfs) {
      const t = quotes[e.code]?.ts_raw || '';
      if (t.length >= 14 && t > tsRaw) tsRaw = t;
    }
    const tradeDate = tsRaw.length >= 8 ? `${tsRaw.slice(0,4)}-${tsRaw.slice(4,6)}-${tsRaw.slice(6,8)}` : bj.date;
    const tsStr = tsRaw.length >= 14 ? `${tsRaw.slice(8,10)}:${tsRaw.slice(10,12)}:${tsRaw.slice(12,14)}` : bj.time;
    const hhmm = tsRaw.length >= 12 ? tsRaw.slice(8,12) : bj.hhmm;
    LIVE_DATE_SEEN = tradeDate;
    updateStaleBanners(tradeDate);

    // P1-6 Call-auction / empty-quote guard (09:15-09:29 or < half ETFs have last > 0)
    const validQuotes = etfs.filter(e => (quotes[e.code]?.last || 0) > 0);
    const isPreOpen = (hhmm >= '0900' && hhmm < '0930');
    if (isPreOpen || validQuotes.length < Math.ceil(etfs.length / 2)) {
      dot.className = 'status-dot idle';
      st.innerHTML = `<strong>集合竞价 / 开盘前（${tradeDate} ${tsStr}）</strong> · 暂保留最近完整快照，09:30 开盘后自动切入实时监测`;
      renderIntraday();
      await syncPcfPairLiveStocks(curPair);
      return;
    }

    // P0-1 & P1-4 fix: reset date-bound session memory cleanly on date change
    if (SESSION_MEM.tradeDate !== tradeDate) {
      SESSION_MEM = { tradeDate, ticks: 0, byCode: {} };
    }
    SESSION_MEM.ticks += 1;

    const hhmmEff = hhmm >= '1500' ? '1500' : hhmm;
    const isMarketOpen = (hhmm >= '0930' && hhmm <= '1131') || (hhmm >= '1300' && hhmm <= '1501');

    let totAmt = 0, totBase = 0, totPremAmtNum = 0, totBuy = 0, totSell = 0, anySessionInc = false;
    const sigCounts = { '申购': 0, '赎回': 0, '放量不明': 0, '常态': 0 };
    const items = [];

    for (const e of etfs) {
      const q = quotes[e.code];
      if (!q || q.last <= 0) continue;
      const hasIopv = q.iopv > 0;
      const iopv = hasIopv ? q.iopv : q.last;
      const premBp = hasIopv ? ((q.last - iopv) / iopv * 10000) : 0;
      const cumAmt = q.amt_yuan;

      // P0-1 fix: ONLY weight incremental turnover observed AFTER this session opened (baseAmt = first cumAmt)
      let mem = SESSION_MEM.byCode[e.code];
      if (!mem) {
        mem = { baseAmt: cumAmt, lastAmt: cumAmt, incAmt: 0, incPremNum: 0, lastPrem: premBp };
        SESSION_MEM.byCode[e.code] = mem;
      } else {
        const dAmt = Math.max(0, cumAmt - mem.lastAmt);
        if (dAmt > 0 && hasIopv) {
          mem.incAmt += dAmt;
          mem.incPremNum += premBp * dAmt;
        }
        mem.lastAmt = cumAmt;
        mem.lastPrem = premBp;
      }
      const wPremBp = mem.incAmt > 0 ? (mem.incPremNum / mem.incAmt) : premBp;
      if (mem.incAmt > 0) anySessionInc = true;

      const baseAmt = interpolateBaseline(DATA.baselines?.[e.code], hhmmEff);
      const vr = baseAmt > 0 ? (cumAmt / baseAmt) : 1.0;
      const excessYi = baseAmt > 0 ? ((cumAmt - baseAmt) / 1e8) : 0;
      const sig = classifyRegime(vr, wPremBp, q.active_buy_pct);
      if (sig.includes('申购')) sigCounts['申购']++;
      else if (sig.includes('赎回')) sigCounts['赎回']++;
      else if (sig.includes('不明')) sigCounts['放量不明']++;
      else sigCounts['常态']++;

      totAmt += cumAmt; totBase += baseAmt; totPremAmtNum += wPremBp * cumAmt;
      totBuy += q.buy; totSell += q.sell;

      items.push({
        code: e.code, name: e.name, category: e.category,
        last: q.last, iopv, prem_bp: Number(premBp.toFixed(1)), w_prem_bp: Number(wPremBp.toFixed(1)),
        vol_ratio: Number(vr.toFixed(2)), amt_yi: Number((cumAmt / 1e8).toFixed(2)),
        excess_yi: Number(excessYi.toFixed(2)), active_buy_pct: Number(q.active_buy_pct.toFixed(1)),
        signal: sig, session_weighted: mem.incAmt > 0
      });
    }

    const poolVr = totBase > 0 ? (totAmt / totBase) : 1.0;
    const poolWpremBp = totAmt > 0 ? (totPremAmtNum / totAmt) : 0;
    const poolActiveBuy = (totBuy + totSell) > 0 ? (totBuy / (totBuy + totSell) * 100) : 50;
    const poolSig = classifyRegime(poolVr, poolWpremBp, poolActiveBuy);
    const calTable = DATA.intraday?.calibration_table || {};

    let series = (LIVE_INTRA?.trade_date === tradeDate && Array.isArray(LIVE_INTRA.series)) ? [...LIVE_INTRA.series] : [];
    const hhmmColon = tsStr.slice(0, 5);
    const pt = { ts: hhmmColon, vol_ratio: Number(poolVr.toFixed(3)), w_prem_bp: Number(poolWpremBp.toFixed(2)), amt_yi: Number((totAmt/1e8).toFixed(1)) };
    if (!series.length || series[series.length - 1].ts !== hhmmColon) series.push(pt);
    else series[series.length - 1] = pt;
    if (series.length > 240) series = series.slice(-240);

    LIVE_INTRA = {
      trade_date: tradeDate,
      ts: tsStr,
      market_status: isMarketOpen ? '盘中直连' : '盘后直连',
      prem_mode: anySessionInc ? `本会话增量加权（已采样 ${SESSION_MEM.ticks} 次）` : '瞬时折溢价（刚打开/盘后无新增成交）',
      pool: {
        signal: poolSig,
        vol_ratio: Number(poolVr.toFixed(2)),
        w_prem_pct: Number((poolWpremBp / 100).toFixed(3)),
        w_prem_bp: Number(poolWpremBp.toFixed(2)),
        amt_yi: Number((totAmt / 1e8).toFixed(1)),
        excess_yi: Number(((totAmt - totBase) / 1e8).toFixed(1)),
        active_buy_pct: Number(poolActiveBuy.toFixed(1)),
        sig_counts: sigCounts,
        calibration: calTable[poolSig] || {}
      },
      calibration_table: calTable,
      series,
      items
    };

    dot.className = isMarketOpen ? 'status-dot live' : 'status-dot idle';
    st.innerHTML = `<strong class="${isMarketOpen ? 'up' : ''}">直连正常</strong> · 行情 <code>${tradeDate} ${tsStr}</code> · 刷新于 ${bj.time}${isMarketOpen ? '' : '（非交易时段已省电暂停自动轮询）'}`;
    renderIntraday();
    await syncPcfPairLiveStocks(curPair);

    // Pattern 2.2 in-place completion morph
    btn.classList.remove('spinning'); btn.classList.add('done'); lbl.textContent = '已同步';
    setTimeout(() => { btn.classList.remove('done'); lbl.textContent = '刷新'; }, 1100);
  } catch (err) {
    dot.className = 'status-dot alert';
    st.innerHTML = `<strong class="alert-txt">实时拉取异常，已展示最近快照</strong>（${err.message}）`;
    btn.classList.remove('spinning'); lbl.textContent = '重试';
  } finally {
    btn.disabled = false;
    inFlight = false;
  }
}

function resetAutoPoll() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = null;
  if (!document.getElementById('chkAutoPoll').checked) return;
  const ms = parseInt(document.getElementById('pollInterval').value, 10) || 30000;
  pollTimer = setInterval(() => {
    if (document.hidden) return;
    if (!isInTradingWindow(getBeijingNow())) return; // P2: save battery off-hours
    refreshLiveNow(false);
  }, ms);
}

// Native SVG Horseshoe Gauge (oled-micro-ui R4C5 style, unique gradient ID, round cap)
function svgHorseshoe(pct, colorVar, trackVar, gradId, centerText, subText) {
  const clamped = Math.max(0, Math.min(100, pct || 0));
  const r = 27, cx = 34, cy = 34;
  const arcLen = 2 * Math.PI * r * (240 / 360); // 240 deg horseshoe
  const dash = (clamped / 100) * arcLen;
  return `<svg width="68" height="60" viewBox="0 0 68 60" aria-hidden="true">
    <defs><linearGradient id="${gradId}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="${colorVar}" stop-opacity="0.75"/><stop offset="100%" stop-color="${colorVar}"/>
    </linearGradient></defs>
    <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${trackVar}" stroke-width="6"
      stroke-dasharray="${arcLen.toFixed(1)} 999" stroke-linecap="round" transform="rotate(150 ${cx} ${cy})"/>
    <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="url(#${gradId})" stroke-width="6"
      stroke-dasharray="${dash.toFixed(1)} 999" stroke-linecap="round" transform="rotate(150 ${cx} ${cy})"/>
    <text x="${cx}" y="${cy + 2}" text-anchor="middle" font-size="12.5" font-weight="700" fill="#121C33" class="tnum">${centerText}</text>
    <text x="${cx}" y="${cy + 14}" text-anchor="middle" font-size="9" fill="#475569">${subText}</text>
  </svg>`;
}

function renderIntraday() {
  const d = LIVE_INTRA;
  if (!d) return;
  const p = d.pool, cal = p.calibration || {};
  document.getElementById('topMeta').textContent = `${d.trade_date.slice(5)} ${d.ts.slice(0,5)}`;
  document.getElementById('intraPremModeTag').textContent = d.prem_mode || '快照口径';

  const confAlert = cal.confidence && cal.confidence.startsWith('低');
  const confBadge = confAlert
    ? `<span class="badge b-alert">${ICON_ALERT}置信:${cal.confidence}</span>`
    : `<span class="badge b-up">置信:${cal.confidence || '-'}</span>`;

  const sc = p.sig_counts || { '申购': 0, '赎回': 0, '放量不明': 0, '常态': 0 };
  const scTot = Math.max(1, sc['申购'] + sc['赎回'] + sc['放量不明'] + sc['常态']);
  const buyColor = p.active_buy_pct >= 50 ? '#2563EB' : '#EA580C';
  const buyTrack = p.active_buy_pct >= 50 ? '#DEE8FC' : '#FCE6DB';

  document.getElementById('intraKpis').innerHTML = `
    <div class="card">
      <div class="card-kicker"><span>全池盘中结论</span>${confBadge}</div>
      <div class="card-hero sm">${sBadge(p.signal)}</div>
      <div class="card-foot tnum">${cal.n ? `同类 ${cal.n} 日 · 份额增 ${cal.inc_prob_pct}%<br/>中位 ${fS(cal.median_yi,1,'亿')} · IQR ${fS(cal.q25_yi,0)}~${fS(cal.q75_yi,0)}` : '历史同类样本不足'}</div>
    </div>
    <div class="card">
      <div class="card-kicker"><span>同时段量比</span><span class="tnum">${p.amt_yi}亿</span></div>
      <div class="card-hero tnum ${p.vol_ratio>=1.5?'up':''}">${p.vol_ratio.toFixed(2)}<span style="font-size:14px;font-weight:600;">x</span></div>
      <div class="card-foot tnum">超额成交 <strong class="${cS(p.excess_yi)}">${fS(p.excess_yi,1,'亿')}</strong>（较近20日）</div>
    </div>
    <div class="card">
      <div class="card-kicker"><span>折溢价</span><span class="tnum">${fS(p.w_prem_bp,1,'bp')}</span></div>
      <div class="card-hero tnum ${cS(p.w_prem_bp)}">${fS(p.w_prem_pct,3,'%')}</div>
      <div class="card-foot">${d.prem_mode || '相对实时 IOPV'}</div>
    </div>
    <div class="card">
      <div class="card-kicker"><span>主动买% 与 信号广度</span><span class="tnum">${d.items.length}只</span></div>
      <div class="ring-card-body">
        <div style="flex:1;min-width:0;">
          <div style="font-size:12px;font-weight:700;" class="tnum"><span class="up">申 ${sc['申购']}</span> / <span class="down">赎 ${sc['赎回']}</span></div>
          <div class="split-bar">
            <div class="split-up" style="width:${(sc['申购']/scTot*100).toFixed(1)}%"></div>
            <div class="split-down" style="width:${(sc['赎回']/scTot*100).toFixed(1)}%"></div>
            <div class="split-neu" style="width:${((sc['放量不明']+sc['常态'])/scTot*100).toFixed(1)}%"></div>
          </div>
          <div class="card-foot tnum">不明 ${sc['放量不明']} · 常态 ${sc['常态']}</div>
        </div>
        ${svgHorseshoe(p.active_buy_pct, buyColor, buyTrack, 'grad-ring-buy', p.active_buy_pct.toFixed(1)+'%', '主动买')}
      </div>
    </div>`;

  // Calibration table
  document.getElementById('calBody').innerHTML = Object.entries(d.calibration_table || {}).map(([k, v]) => `
    <tr style="${k===p.signal?'background:var(--vis-primary-soft);font-weight:700;':''}">
      <td class="l">${sBadge(k)}</td>
      <td class="tnum">${v.n}</td>
      <td class="tnum">${v.inc_prob_pct!=null?v.inc_prob_pct+'%':'-'}</td>
      <td class="tnum ${cS(v.median_yi)}">${v.median_yi!=null?fS(v.median_yi,1):'-'}</td>
      <td class="tnum">${v.q25_yi!=null?`${fS(v.q25_yi,0)}~${fS(v.q75_yi,0)}`:'-'}</td>
      <td><span class="badge ${v.confidence&&v.confidence.startsWith('低')?'b-alert':'b-neutral'}">${v.confidence}</span></td>
    </tr>`).join('');

  // Dual-axis real-data SVG (strictly real sampled points, axes, thresholds & legend)
  const ser = d.series || [];
  document.getElementById('intraPtsMeta').textContent = `实采 ${ser.length} 点 · ${d.trade_date}`;
  const W=460, H=190, P={l:40,r:44,t:22,b:26}, pw=W-P.l-P.r, ph=H-P.t-P.b;
  if (!ser.length) {
    document.getElementById('intraSvg').innerHTML = '<div class="sec-meta" style="padding:36px;text-align:center;">等待首个真实采样点</div>';
  } else {
    const vrs = ser.map(s=>s.vol_ratio), prs = ser.map(s=>s.w_prem_bp);
    const vrMin=Math.min(0.6,...vrs), vrMax=Math.max(1.8,...vrs), prMax=Math.max(8,...prs.map(Math.abs));
    const xAt = i => P.l + (ser.length===1 ? pw/2 : i/(ser.length-1)*pw);
    const yV = v => P.t + ph - (v-vrMin)/(vrMax-vrMin||1)*ph;
    const yP = v => P.t + ph - (v+prMax)/(2*prMax||1)*ph;
    const pathV = ser.map((s,i)=>`${i?'L':'M'}${xAt(i).toFixed(1)},${yV(s.vol_ratio).toFixed(1)}`).join(' ');
    const pathP = ser.map((s,i)=>`${i?'L':'M'}${xAt(i).toFixed(1)},${yP(s.w_prem_bp).toFixed(1)}`).join(' ');
    const dots = ser.length<=10 ? ser.map((s,i)=>`<circle cx="${xAt(i)}" cy="${yV(s.vol_ratio)}" r="4" fill="#2563EB"/><circle cx="${xAt(i)}" cy="${yP(s.w_prem_bp)}" r="4" fill="#EA580C"/>`).join('') : '';
    const lastPt = ser[ser.length-1];
    document.getElementById('intraSvg').innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;">
      <line x1="${P.l}" y1="${yV(1.5)}" x2="${W-P.r}" y2="${yV(1.5)}" stroke="#93C5FD" stroke-dasharray="3 3"/>
      <text x="${P.l-5}" y="${yV(1.5)+3}" text-anchor="end" font-size="9.5" fill="#2563EB" class="tnum">1.5x</text>
      <line x1="${P.l}" y1="${yV(1.0)}" x2="${W-P.r}" y2="${yV(1.0)}" stroke="#CBD5E1"/>
      <text x="${P.l-5}" y="${yV(1.0)+3}" text-anchor="end" font-size="9.5" fill="#475569" class="tnum">1.0x</text>
      <line x1="${P.l}" y1="${yP(0)}" x2="${W-P.r}" y2="${yP(0)}" stroke="#FDBA74" stroke-dasharray="2 2"/>
      <text x="${W-P.r+5}" y="${yP(0)+3}" font-size="9.5" fill="#EA580C" class="tnum">0bp</text>
      <text x="${W-P.r+5}" y="${P.t+6}" font-size="9.5" fill="#475569" class="tnum">+${prMax.toFixed(0)}bp</text>
      <text x="${W-P.r+5}" y="${P.t+ph}" font-size="9.5" fill="#475569" class="tnum">-${prMax.toFixed(0)}bp</text>
      <path d="${pathV}" fill="none" stroke="#2563EB" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
      <path d="${pathP}" fill="none" stroke="#EA580C" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
      ${dots}
      <text x="${P.l}" y="13" font-size="10" font-weight="600" fill="#2563EB" class="tnum">● 量比(左): ${lastPt.vol_ratio.toFixed(2)}x</text>
      <text x="${P.l+118}" y="13" font-size="10" font-weight="600" fill="#EA580C" class="tnum">● 折溢价(右): ${fS(lastPt.w_prem_bp,1,'bp')}</text>
      <text x="${xAt(0)}" y="${H-6}" text-anchor="middle" font-size="9.5" fill="#475569" class="tnum">${ser[0].ts}</text>
      ${ser.length>1?`<text x="${xAt(ser.length-1)}" y="${H-6}" text-anchor="middle" font-size="9.5" fill="#475569" class="tnum">${lastPt.ts}</text>`:''}
    </svg>`;
  }

  const catSel = document.getElementById('intraCat');
  const prevCat = catSel.value;
  const cats = [...new Set(d.items.map(x=>x.category))];
  catSel.innerHTML = '<option value="">全部类别</option>' + cats.map(c=>`<option value="${c}">${c}</option>`).join('');
  catSel.value = prevCat;
  renderIntraTable();
}

function renderIntraTable() {
  const d = LIVE_INTRA;
  if (!d) return;
  const cat = document.getElementById('intraCat').value;
  const sk = document.getElementById('intraSort').value;
  const rows = d.items.filter(x => !cat || x.category === cat).sort((a,b)=>(b[sk]||0)-(a[sk]||0));
  document.getElementById('intraBody').innerHTML = rows.map(r => `
    <tr>
      <td class="l sticky-col"><strong>${r.name}</strong><div class="sub-code tnum">${r.code}</div></td>
      <td class="l"><span class="badge b-neutral">${r.category}</span></td>
      <td class="tnum">${r.last.toFixed(3)}</td>
      <td class="tnum">${r.iopv.toFixed(4)}</td>
      <td class="tnum ${cS(r.prem_bp)}">${fS(r.prem_bp,1)}</td>
      <td class="tnum ${cS(r.w_prem_bp)}">${fS(r.w_prem_bp,1)}</td>
      <td class="tnum ${r.vol_ratio>=1.5?'up':''}"><strong>${r.vol_ratio.toFixed(2)}x</strong></td>
      <td class="tnum">${r.amt_yi.toFixed(1)}</td>
      <td class="tnum ${cS(r.excess_yi)}"><strong>${fS(r.excess_yi,1)}</strong></td>
      <td class="tnum">${r.active_buy_pct.toFixed(1)}%</td>
      <td>${sBadge(r.signal)}</td>
    </tr>`).join('');
}

function renderDaily() {
  const root = DATA.daily;
  if (!root || !root.ok) return;
  const d = (root.universes && root.universes[curDailyUniv]) || root.universes?.a_equity;
  if (!d) return;
  const k = d.kpi;

  document.querySelectorAll('#dailyUnivChips .chip').forEach(b => b.classList.toggle('active', b.dataset.u === curDailyUniv));

  const skewEl = document.getElementById('dailySkewAlert');
  if (k.sign_flipped) {
    skewEl.innerHTML = `${ICON_ALERT}<div><strong>单基异动扭曲提示（广度与总额背离）：</strong>当日 ${d.label} <strong>${k.outflow_cnt} 只净赎回 vs ${k.inflow_cnt} 只净申购</strong>，仅因单只 <code>${k.top1_code} ${k.top1_name}</code>（${fS(k.top1_flow_yi,2,'亿')}）拉动，使原始合计（${fS(k.d1_yi,2,'亿')}）与剔除该单基后的真实广度流向（<strong>${fS(k.d1_ex_top1_yi,2,'亿')}</strong>）方向相反。</div>`;
    skewEl.classList.remove('hidden');
  } else {
    skewEl.classList.add('hidden');
  }

  document.getElementById('dailyInfoBanner').innerHTML = `<svg class="icon" style="color:var(--vis-primary);margin-top:1px;" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg><div><strong>统一官方口径（${d.label} · 共 ${d.total_funds} 只）：</strong>直接基于上交所与深交所盘后官方日终总份额复算。${curDailyUniv === 'a_equity' ? '已剔除债券/货币/商品/QDII，与主流券商晨报“A股ETF资金流向”口径对齐。' : '覆盖全市场标准宽基（含沪深300/500/1000/2000/A500/创业板/科创50等），并同步展示剔除单日最大单基异动后的真实流向。'}</div>`;

  const syncColor = k.sync_rate_pct >= 50 ? '#2563EB' : '#EA580C';
  const syncTrack = k.sync_rate_pct >= 50 ? '#DEE8FC' : '#FCE6DB';

  document.getElementById('dailyKpis').innerHTML = `
    <div class="card">
      <div class="card-kicker"><span>最新日终净申赎</span><span class="tnum">${d.latest_date.slice(5)}</span></div>
      <div class="card-hero tnum ${cS(k.d1_yi)}">${fS(k.d1_yi,1)}<span style="font-size:13px;font-weight:600;">亿</span></div>
      <div class="card-foot tnum">去单基极值 <strong class="${cS(k.d1_ex_top1_yi)}">${fS(k.d1_ex_top1_yi,1,'亿')}</strong></div>
    </div>
    <div class="card">
      <div class="card-kicker"><span>近 5 日累计</span><span>官方份额</span></div>
      <div class="card-hero tnum ${cS(k.d5_yi)}">${fS(k.d5_yi,0)}<span style="font-size:13px;font-weight:600;">亿</span></div>
      <div class="card-foot tnum">近 20 日 <strong class="${cS(k.d20_yi)}">${fS(k.d20_yi,0,'亿')}</strong></div>
    </div>
    <div class="card">
      <div class="card-kicker"><span>近 60 日累计</span><span>官方份额</span></div>
      <div class="card-hero tnum ${cS(k.d60_yi)}">${fS(k.d60_yi,0)}<span style="font-size:13px;font-weight:600;">亿</span></div>
      <div class="card-foot tnum">最大单基：${k.top1_name.slice(0,8)} ${fS(k.top1_flow_yi,1,'亿')}</div>
    </div>
    <div class="card">
      <div class="card-kicker"><span>申赎广度(同步率)</span><span class="tnum">${k.active_cnt}只变动</span></div>
      <div class="ring-card-body">
        <div>
          <div style="font-size:12.5px;font-weight:700;" class="tnum"><span class="up">申 ${k.inflow_cnt}</span> · <span class="down">赎 ${k.outflow_cnt}</span></div>
          <div class="card-foot" style="margin-top:4px;">覆盖 ${d.total_funds} 只<br/>${d.latest_date}</div>
        </div>
        ${svgHorseshoe(k.sync_rate_pct, syncColor, syncTrack, 'grad-ring-sync', k.sync_rate_pct.toFixed(0)+'%', '净申购占比')}
      </div>
    </div>`;

  const ser = d.daily_series || [];
  document.getElementById('dailyChartTitle').textContent = `近 ${ser.length} 日 ${d.label} 每日真实净申赎（亿元）`;
  document.getElementById('dailySpan').textContent = ser.length ? `${ser[0].date} ~ ${d.latest_date}` : '';
  document.getElementById('dailyLatestDate').textContent = d.latest_date;

  const W=460, H=196, P={l:44,r:10,t:18,b:24}, pw=W-P.l-P.r, ph=H-P.t-P.b;
  const maxA = Math.max(50, ...ser.map(s=>Math.abs(s.net_flow_yi)));
  const y0 = P.t + ph/2, bw = Math.max(3, pw/ser.length - 1.5);
  const bars = ser.map((s,i)=>{
    const x = P.l + (i/ser.length)*pw + 0.8;
    const h = Math.max(2, Math.abs(s.net_flow_yi)/maxA * (ph/2));
    const y = s.net_flow_yi >= 0 ? y0 - h : y0;
    return `<rect data-idx="${i}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="1.5" fill="${s.net_flow_yi>=0?'#2563EB':'#EA580C'}" opacity="0.9" style="cursor:pointer"/>`;
  }).join('');
  document.getElementById('dailySvg').innerHTML = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;">
    <line x1="${P.l}" y1="${y0}" x2="${W-P.r}" y2="${y0}" stroke="#94A3B8"/>
    <text x="${P.l-5}" y="${P.t+6}" text-anchor="end" font-size="9.5" fill="#2563EB" class="tnum">+${maxA.toFixed(0)}亿</text>
    <text x="${P.l-5}" y="${y0+3}" text-anchor="end" font-size="9.5" fill="#475569" class="tnum">0</text>
    <text x="${P.l-5}" y="${P.t+ph}" text-anchor="end" font-size="9.5" fill="#EA580C" class="tnum">-${maxA.toFixed(0)}亿</text>
    <text x="${P.l}" y="11" font-size="9.5" font-weight="600" fill="#2563EB">■ 净申购</text>
    <text x="${P.l+54}" y="11" font-size="9.5" font-weight="600" fill="#EA580C">■ 净赎回</text>
    ${bars}
    <text x="${P.l}" y="${H-5}" font-size="9.5" fill="#475569" class="tnum">${ser[0]?.date.slice(5)||''}</text>
    <text x="${P.l+pw/2}" y="${H-5}" text-anchor="middle" font-size="9.5" fill="#475569" class="tnum">${ser[Math.floor(ser.length/2)]?.date.slice(5)||''}</text>
    <text x="${W-P.r}" y="${H-5}" text-anchor="end" font-size="9.5" fill="#475569" class="tnum">${ser[ser.length-1]?.date.slice(5)||''}</text>
  </svg>`;
  document.querySelectorAll('#dailySvg rect').forEach(r => {
    const show = () => {
      const s = ser[Number(r.dataset.idx)];
      document.getElementById('dailyTip').innerHTML = `<strong>${s.date}</strong>：净申赎 <strong class="${cS(s.net_flow_yi)}">${fS(s.net_flow_yi,2,'亿')}</strong> · 去单基极值 <strong class="${cS(s.ex_top1_flow_yi)}">${fS(s.ex_top1_flow_yi,2,'亿')}</strong>（最大：${s.top1_name} ${fS(s.top1_flow_yi,1,'亿')}）· 申 ${s.inflow_cnt} / 赎 ${s.outflow_cnt} 只`;
    };
    r.onclick = show; r.onmouseenter = show;
  });

  document.getElementById('dailyCatBody').innerHTML = (d.by_category || []).map(c => `
    <tr><td class="l"><strong>${c.category}</strong></td><td class="tnum">${c.count||'-'}</td><td class="tnum ${cS(c.d1_yi)}"><strong>${fS(c.d1_yi,2)}</strong></td><td class="tnum ${cS(c.d5_yi)}">${fS(c.d5_yi,2)}</td><td class="tnum">${c.aum_yi.toFixed(0)}</td></tr>`).join('');

  const renderMoverRows = (arr) => (arr || []).map(e => `
    <tr>
      <td class="l sticky-col"><strong>${e.name}</strong><div class="sub-code tnum">${e.code}</div></td>
      <td class="l"><span class="badge b-neutral">${e.category}</span></td>
      <td class="tnum ${cS(e.flow_yi)}"><strong>${fS(e.flow_yi,2)}</strong></td>
      <td class="tnum ${cS(e.delta_wan)}">${fS(e.delta_wan,1)}</td>
      <td class="tnum">${e.aum_yi.toFixed(1)}</td>
    </tr>`).join('');
  document.getElementById('dailyOutBody').innerHTML = renderMoverRows(d.top_outflows);
  document.getElementById('dailyInBody').innerHTML = renderMoverRows(d.top_inflows);
}

function renderPcf() {
  const sel = document.getElementById('pcfPairSel');
  if (!sel.options.length && DATA.pcf_pairs.length) {
    sel.innerHTML = DATA.pcf_pairs.map(k => `<option value="${k}">${k}</option>`).join('');
    sel.value = curPair;
  }
  const d = DATA.pcf_by_pair[curPair];
  if (!d || !d.ok) return;
  document.getElementById('pcfNotice').innerHTML = `<svg class="icon" style="color:var(--vis-primary);margin-top:1px;" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg><div><strong>18 罗汉 PCF 口径：</strong>${d.pairing_note}。PCF 清单盘前公布一次；下表重仓股涨跌幅直连实时刷新（停牌/未撮合标为 -），单基主导或高集中度以红标告警。</div>`;
  updateStaleBanners(LIVE_DATE_SEEN);

  const maxW = Math.max(1, ...(d.industries||[]).map(i=>i.avg_weight));
  document.getElementById('pcfIndBox').innerHTML = (d.industries||[]).slice(0,15).map(ind => {
    const wPct = (ind.avg_weight / maxW * 100).toFixed(1);
    const isDownRebal = ind.rebal_pp != null && ind.rebal_pp < -0.05;
    const dwHtml = ind.delta_w != null
      ? `<span class="tnum ${cS(ind.delta_w)}"><strong>${fS(ind.delta_w,2,'pp')}</strong></span> <span class="tnum">调仓 <strong class="${cS(ind.rebal_pp)}">${fS(ind.rebal_pp,2)}</strong> · 股价 ${fS(ind.price_pp,2)}</span>`
      : '<span>首日基线</span>';
    const divB = ind.divergence_flag ? `<span class="badge b-alert">${ICON_ALERT}${ind.divergence_flag}</span>` : '';
    return `<div class="ind-row">
      <div class="ind-top">
        <div><span class="sub-code tnum">#${ind.rank}</span> <strong>${ind.industry}</strong> ${divB}</div>
        <div class="tnum"><strong>${ind.avg_weight.toFixed(2)}%</strong></div>
      </div>
      <div class="ind-track"><div class="ind-fill ${isDownRebal?'down-fill':''}" style="width:${wPct}%"></div></div>
      <div class="ind-sub">${dwHtml}</div>
    </div>`;
  }).join('');

  renderPcfCons();
  renderPcfChips(d);
  renderPcfChg();
}

function renderPcfCons() {
  const d = DATA.pcf_by_pair[curPair];
  if (!d) return;
  const key = document.getElementById('pcfConsSort').value;
  const rows = (d.consensus||[]).map(r => ({
    ...r,
    live_pct: (r.stock_code in LIVE_STOCK_PCT) ? LIVE_STOCK_PCT[r.stock_code] : null
  })).sort((a,b)=>(b[key]??-999)-(a[key]??-999)).slice(0,30);

  document.getElementById('pcfConsBody').innerHTML = rows.map((r, i) => {
    const audit = r.dominance_flag
      ? `<span class="badge b-alert">${ICON_ALERT}${r.dominance_flag}</span> <span class="sub-code">${r.max_fund_name.slice(0,5)} ${r.max_fund_weight}%</span>`
      : `<span class="sub-code tnum">最大单基 ${r.max_fund_weight}%</span>`;
    return `<tr>
      <td class="l sticky-col"><span class="sub-code tnum">#${i+1}</span> <strong>${r.stock_name}</strong><div class="sub-code tnum">${r.stock_code}</div></td>
      <td class="l"><span class="badge b-neutral">${r.industry}</span></td>
      <td class="tnum ${cS(r.live_pct)}"><strong>${r.live_pct!=null?fS(r.live_pct,2,'%'):'-'}</strong></td>
      <td class="tnum"><strong>${r.avg_weight.toFixed(2)}%</strong></td>
      <td class="tnum">${r.median_holder_weight.toFixed(2)}%</td>
      <td class="tnum">${r.holders_curr}只${r.holders_delta?`<span class="${cS(r.holders_delta)}">(${fS(r.holders_delta,0)})</span>`:''}</td>
      <td class="tnum ${cS(r.delta_w)}">${r.delta_w!=null?fS(r.delta_w,2,'pp'):'-'}</td>
      <td class="tnum sub-code">${r.rebal_pp!=null?`${fS(r.rebal_pp,2)} / ${fS(r.price_pp,2)}`:'-'}</td>
      <td class="l">${audit}</td>
    </tr>`;
  }).join('');
}

function renderPcfChips(d) {
  const cc = d.change_counts || {};
  const acts = ['全部变动', '增持', '减持', '新增', '退出'];
  document.getElementById('pcfChips').innerHTML = acts.map(a =>
    `<button class="chip ${curAction===a?'active':''}" data-a="${a}" type="button">${a} <span class="tnum">${cc[a]??0}</span></button>`
  ).join('');
  document.querySelectorAll('#pcfChips .chip').forEach(b => b.onclick = () => {
    curAction = b.dataset.a;
    renderPcfChips(d);
    renderPcfChg();
  });
}

function renderPcfChg() {
  const d = DATA.pcf_by_pair[curPair];
  if (!d) return;
  const kw = (document.getElementById('pcfSearch').value || '').trim().toLowerCase();
  const rows = (d.changes || []).filter(r => {
    if (curAction !== '全部变动' && r.action !== curAction) return false;
    if (kw && !`${r.fund_code}${r.fund_name}${r.stock_code}${r.stock_name}${r.industry}`.toLowerCase().includes(kw)) return false;
    return true;
  });
  document.getElementById('pcfChgBody').innerHTML = rows.length ? rows.slice(0, 80).map(r => {
    const ab = (r.action==='新增'||r.action==='增持') ? 'b-up' : 'b-down';
    return `<tr>
      <td class="l sticky-col"><strong>${r.stock_name}</strong> <span class="sub-code tnum">${r.stock_code}</span><div class="sub-code">${r.fund_name}</div></td>
      <td class="l"><span class="badge b-neutral">${r.industry}</span></td>
      <td><span class="badge ${ab}">${r.action}</span></td>
      <td class="tnum">${r.pct_label}</td>
      <td class="tnum ${cS(r.delta_shares_wan)}">${fS(r.delta_shares_wan,2)}</td>
      <td class="tnum ${cS(r.weight_delta_pp)}">${fS(r.weight_delta_pp,2,'pp')}</td>
      <td class="tnum sub-code">${r.prev_shares_wan.toFixed(1)}→${r.curr_shares_wan.toFixed(1)}</td>
    </tr>`;
  }).join('') : '<tr><td colspan="7" style="text-align:center;padding:22px;" class="sec-meta">当前筛选下无主动调仓记录</td></tr>';
}

// Tab switching with Pattern 1.7 elastic pill slide
document.querySelectorAll('.seg-btn').forEach(btn => btn.onclick = () => {
  document.querySelectorAll('.seg-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  const idx = Number(btn.dataset.idx || 0);
  document.getElementById('segIndicator').style.transform = `translateX(${idx * 100}%)`;
  ['intraday', 'daily', 'pcf', 'guide'].forEach(t => document.getElementById('tab-'+t).classList.toggle('hidden', t !== btn.dataset.tab));
});

document.getElementById('intraCat').onchange = renderIntraTable;
document.getElementById('intraSort').onchange = renderIntraTable;
document.querySelectorAll('#dailyUnivChips .chip').forEach(b => b.onclick = () => {
  curDailyUniv = b.dataset.u;
  renderDaily();
});
document.getElementById('pcfPairSel').onchange = async (e) => {
  curPair = e.target.value;
  renderPcf();
  await syncPcfPairLiveStocks(curPair); // P1-7 fix: auto-fetch new pair's stocks immediately
};
document.getElementById('pcfConsSort').onchange = renderPcfCons;
document.getElementById('pcfSearch').oninput = renderPcfChg;
document.getElementById('btnLiveNow').onclick = () => refreshLiveNow(true);
document.getElementById('chkAutoPoll').onchange = resetAutoPoll;
document.getElementById('pollInterval').onchange = resetAutoPoll;
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && isInTradingWindow(getBeijingNow()) && document.getElementById('chkAutoPoll').checked) {
    refreshLiveNow(false);
  }
});

document.getElementById('footMeta').textContent = `底库基准更新于 ${DATA.generated_at} · 盘中直连腾讯HTTPS实时计算 · 升蓝降橙红仅告警 · 纯研究监测工具`;
renderIntraday(); renderDaily(); renderPcf();
refreshLiveNow(false);
resetAutoPoll();
</script>
</body>
</html>
"""


def export_html(out_path: Path = None) -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    target = Path(out_path) if out_path else (DIST_DIR / "etf_wechat_dashboard.html")
    payload = build_snapshot_payload()
    json_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = HTML_TEMPLATE.replace("__SNAPSHOT_JSON__", json_str)
    target.write_text(html, encoding="utf-8")
    return target


if __name__ == "__main__":
    p = export_html()
    print(f"Exported v3 real-time WeChat Bento dashboard: {p} ({p.stat().st_size:,} bytes)")
