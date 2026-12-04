"""Module 1: Unified Broad-Base Intraday Flow Monitor + 60-Day Full-Market Official Exchange Flow.

Unified Methodology (aligned with Wind / institutional daily reports & Bingge breadth/anti-distortion rules):
- Tab 1 (Intraday Proxy): Clean 36 Pure Broad-Base A-Share ETFs (sector ETFs removed), real-time IOPV x
  trading-minute-clamped 20D volume ratio, calibrated against full-market official daily flows.
- Tab 2 (Official Exchange Post-Close Truth):
  1. Primary Universe (`a_equity`, ~1,400 A-share equity ETFs, ex bond/money/gold/QDII): directly aligns
     with mainstream daily ETF flow reports.
  2. Broad-Base Universe (`broad_all`, ~207 standard broad-base ETFs): displays both raw official sum AND
     `ex_top1_flow_yi` (excluding single largest single-ETF distortion) alongside inflow/outflow breadth.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import numpy as np

from config import (
    BROAD_ETF_MAP,
    BROAD_ETFS,
    PREM_MILD_BP,
    PREM_STRONG_BP,
    VOL_RATIO_ELEVATED,
    VOL_RATIO_SURGE,
    classify_market_etf,
)
from data_sources import (
    fetch_sse_daily_shares_with_names,
    fetch_szse_daily_shares_range_with_names,
    fetch_tencent_daily,
    fetch_tencent_m15,
    fetch_tencent_quotes,
)
from storage import get_conn, init_db


def build_20d_intraday_baseline() -> dict:
    """Fetch 20-day 15-min bars for all 36 pure broad-base ETFs and store cumulative turnover baselines."""
    init_db()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_yyyymmdd = datetime.now().strftime("%Y%m%d")

    def _work(etf):
        try:
            bars = fetch_tencent_m15(etf["code"], etf["ex"], bars=320)
            by_day: Dict[str, List[Tuple[str, float]]] = {}
            for day, hhmm, _cl, amt in bars:
                if day == today_yyyymmdd:
                    continue
                by_day.setdefault(day, []).append((hhmm, amt))
            cum_by_hhmm: Dict[str, List[float]] = {}
            for day, seq in by_day.items():
                seq.sort(key=lambda x: x[0])
                running = 0.0
                for hhmm, amt in seq:
                    running += amt
                    cum_by_hhmm.setdefault(hhmm, []).append(running)
            rows = []
            for hhmm, vals in sorted(cum_by_hhmm.items()):
                rows.append((etf["code"], hhmm, float(np.mean(vals)), len(vals), now_str))
            return etf["code"], rows
        except Exception as e:
            return etf["code"], f"ERR:{e}"

    conn = get_conn()
    valid_codes = {e["code"] for e in BROAD_ETFS}
    with conn:
        # Remove baselines for retired/non-broad-base ETFs (e.g. 588200)
        placeholders = ",".join("?" for _ in valid_codes)
        conn.execute(f"DELETE FROM intraday_baseline WHERE code NOT IN ({placeholders})", list(valid_codes))

    ok_codes, errors = [], []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for code, res in ex.map(_work, BROAD_ETFS):
            if isinstance(res, list) and res:
                with conn:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO intraday_baseline
                        (code, hhmm, avg_cum_amt_yuan, days_count, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        res,
                    )
                ok_codes.append(code)
            else:
                errors.append((code, res))
    conn.close()
    return {"ok": len(ok_codes), "total": len(BROAD_ETFS), "errors": errors}


def backfill_daily_shares(days: int = 65) -> dict:
    """Backfill ~60 trading days of BOTH:
    1. 36 core broad-base ETFs (`daily_shares`), AND
    2. Full-market A-share Equity ETF (~1,400) & Standard Broad-Base (~207) daily flows (`market_daily_flow`).
    """
    init_db()
    # 1. Fetch daily OHLCV for all 36 core broad-base ETFs (gives exact A-share trading calendar!)
    daily_kline: Dict[str, Dict[str, dict]] = {}

    def _kline(code_ex):
        code, ex = code_ex
        try:
            return code, fetch_tencent_daily(code, ex, days=days + 25)
        except Exception:
            return code, {}

    with ThreadPoolExecutor(max_workers=10) as ex:
        for code, kd in ex.map(_kline, [(e["code"], e["ex"]) for e in BROAD_ETFS]):
            daily_kline[code] = kd

    all_dates = sorted(daily_kline.get("510300", {}).keys())
    target_dates = all_dates[-days:] if len(all_dates) > days else all_dates
    if not target_dates:
        return {"ok": False, "error": "No trading dates returned from Tencent daily kline"}

    # 2. Fetch ALL SSE ETFs (name, shares) for each trading date in parallel (~4s for 65 days!)
    sse_by_date: Dict[str, Dict[str, Tuple[str, float]]] = {}

    def _sse_day(dt):
        try:
            return dt, fetch_sse_daily_shares_with_names(dt)
        except Exception:
            return dt, {}

    with ThreadPoolExecutor(max_workers=8) as ex:
        for dt, m in ex.map(_sse_day, target_dates):
            if m:
                sse_by_date[dt] = m

    # 3. Fetch ALL SZSE ETFs (name, shares) across the full date range in ONE call (~2s!)
    live_ref = fetch_tencent_quotes(["159915"])
    ref_159915 = live_ref.get("159915", {}).get("shares", 0.0)
    try:
        szse_raw = fetch_szse_daily_shares_range_with_names(
            target_dates[0].replace("-", ""), target_dates[-1].replace("-", "")
        )
    except Exception:
        szse_raw = {}
    scale_mult = 1.0
    if ref_159915 > 0:
        for dt_chk in sorted(szse_raw.keys(), reverse=True):
            if "159915" in szse_raw[dt_chk] and szse_raw[dt_chk]["159915"][1] > 0:
                ratio = ref_159915 / szse_raw[dt_chk]["159915"][1]
                if 5000 < ratio < 20000:
                    scale_mult = 10000.0
                elif 5e7 < ratio < 2e8:
                    scale_mult = 1e8
                break
    szse_by_date: Dict[str, Dict[str, Tuple[str, float]]] = {
        dt: {c: (nm, sh * scale_mult) for c, (nm, sh) in cmap.items()}
        for dt, cmap in szse_raw.items()
    }

    # Combine valid exchange dates where both SSE and SZSE have data
    valid_ex_dates = sorted(set(sse_by_date.keys()) & set(szse_by_date.keys()))
    if not valid_ex_dates:
        # Overseas-safe fallback: use Tencent qt.gtimg.cn p[76] exact official shares + DB prior snapshot
        return sync_latest_closed_via_tencent_p76(daily_kline=daily_kline, all_dates=all_dates)

    latest_ex_date = valid_ex_dates[-1]
    latest_all_etfs = {**sse_by_date[latest_ex_date], **szse_by_date[latest_ex_date]}

    # 4. Classify ALL A-share Equity ETFs & fetch live quotes (gives exact latest/pre_close for ALL ~1,400 ETFs in ~1s!)
    a_eq_meta: Dict[str, Tuple[str, bool, str, str]] = {}  # code -> (name, is_broad, broad_cat, ex)
    for dt in valid_ex_dates:
        for c, (nm, _sh) in sse_by_date[dt].items():
            if c not in a_eq_meta:
                is_eq, is_br, bcat = classify_market_etf(c, nm)
                if is_eq:
                    a_eq_meta[c] = (nm, is_br, bcat, "sh")
        for c, (nm, _sh) in szse_by_date[dt].items():
            if c not in a_eq_meta:
                is_eq, is_br, bcat = classify_market_etf(c, nm)
                if is_eq:
                    a_eq_meta[c] = (nm, is_br, bcat, "sz")

    all_eq_codes = sorted(a_eq_meta.keys())
    eq_quotes = fetch_tencent_quotes(all_eq_codes, batch_size=60)

    # Fetch exact 65-day historical closes for Top 180 ETFs by AUM (covers >93% of market AUM & virtually all broad-base)
    aum_ranked = []
    for c in all_eq_codes:
        sh_latest = latest_all_etfs.get(c, ("", 0.0))[1]
        px = eq_quotes.get(c, {}).get("pre_close") or eq_quotes.get(c, {}).get("last") or 0.0
        aum_ranked.append((sh_latest * px, c))
    aum_ranked.sort(reverse=True)
    need_kline = [
        (c, a_eq_meta[c][3])
        for (_aum, c) in aum_ranked[:180]
        if c not in daily_kline
    ]
    with ThreadPoolExecutor(max_workers=12) as ex:
        for code, kd in ex.map(_kline, need_kline):
            if kd:
                daily_kline[code] = kd

    def _get_price(code: str, dt: str) -> float:
        kd = daily_kline.get(code)
        if kd and dt in kd and kd[dt]["close"] > 0:
            return kd[dt]["close"]
        q = eq_quotes.get(code)
        if q:
            if dt == latest_ex_date and q["pre_close"] > 0:
                return q["pre_close"]
            return q["last"] or q["pre_close"] or 0.0
        return 0.0

    # 5. Populate `daily_shares` for 36 core broad-base ETFs
    conn = get_conn()
    valid_36 = {e["code"] for e in BROAD_ETFS}
    with conn:
        placeholders = ",".join("?" for _ in valid_36)
        conn.execute(f"DELETE FROM daily_shares WHERE code NOT IN ({placeholders})", list(valid_36))

    inserted_36 = 0
    first_dt = valid_ex_dates[0]
    for etf in BROAD_ETFS:
        code, ex = etf["code"], etf["ex"]
        kd = daily_kline.get(code, {})
        # Seed prior shares & 20D amount history from DB so incremental sync never zeroes day-0 delta
        prior_rows = conn.execute(
            """
            SELECT shares, amount_yi FROM daily_shares
            WHERE code = ? AND trade_date < ?
            ORDER BY trade_date DESC LIMIT 20
            """,
            (code, first_dt),
        ).fetchall()
        prior_rows = list(reversed(prior_rows))
        prev_shares = prior_rows[-1]["shares"] if (prior_rows and prior_rows[-1]["shares"] > 0) else None
        amt_hist: List[float] = [float(r["amount_yi"]) for r in prior_rows if r["amount_yi"] is not None]
        rows_to_insert = []
        for dt in valid_ex_dates:
            k = kd.get(dt)
            if not k:
                continue
            src = sse_by_date if ex == "sh" else szse_by_date
            entry = src.get(dt, {}).get(code)
            shares = entry[1] if entry else 0.0
            if shares <= 0:
                amt_hist.append(k["amount_yi"])
                continue
            delta_shares = (shares - prev_shares) if (prev_shares is not None and prev_shares > 0) else 0.0
            net_flow_yi = delta_shares * k["close"] / 1e8
            vol_ratio_20d = (
                (k["amount_yi"] / float(np.mean(amt_hist[-20:])))
                if len(amt_hist) >= 5 and np.mean(amt_hist[-20:]) > 0
                else 1.0
            )
            rows_to_insert.append(
                (
                    dt, code, etf["name"], etf["category"], shares, k["close"], k["amount_yi"],
                    delta_shares, round(net_flow_yi, 4), round(vol_ratio_20d, 3),
                    k["ret_pct"], k["intraday_pos"],
                )
            )
            prev_shares = shares
            amt_hist.append(k["amount_yi"])
        if rows_to_insert:
            with conn:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO daily_shares
                    (trade_date, code, name, category, shares, close, amount_yi,
                     delta_shares, net_flow_yi, vol_ratio_20d, ret_pct, intraday_pos)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_to_insert,
                )
            inserted_36 += len(rows_to_insert)

    # 6. Compute & persist FULL-MARKET daily flows (`a_equity` + `broad_all`) for every consecutive pair of valid_ex_dates!
    mkt_rows = []
    for i in range(1, len(valid_ex_dates)):
        dt_prev, dt_curr = valid_ex_dates[i - 1], valid_ex_dates[i]
        map_prev = {**sse_by_date[dt_prev], **szse_by_date[dt_prev]}
        map_curr = {**sse_by_date[dt_curr], **szse_by_date[dt_curr]}
        common = set(map_prev.keys()) & set(map_curr.keys())

        eq_items = []
        br_items = []
        for c in common:
            meta = a_eq_meta.get(c)
            if not meta:
                continue
            nm, is_br, bcat, _ex = meta
            sh0, sh1 = map_prev[c][1], map_curr[c][1]
            px = _get_price(c, dt_curr)
            if px <= 0:
                continue
            fl = (sh1 - sh0) * px / 1e8
            aum = sh1 * px / 1e8
            rec = {
                "code": c,
                "name": BROAD_ETF_MAP[c]["name"] if c in BROAD_ETF_MAP else nm,
                "category": bcat,
                "flow_yi": round(fl, 2),
                "delta_wan": round((sh1 - sh0) / 1e4, 1),
                "aum_yi": round(aum, 1),
                "close": round(px, 3),
            }
            eq_items.append(rec)
            if is_br:
                br_items.append(rec)

        for univ, items in (("a_equity", eq_items), ("broad_all", br_items)):
            tot_flow = sum(x["flow_yi"] for x in items)
            inflow_cnt = sum(1 for x in items if x["flow_yi"] > 0.01)
            outflow_cnt = sum(1 for x in items if x["flow_yi"] < -0.01)
            active_cnt = inflow_cnt + outflow_cnt
            top1 = max(items, key=lambda x: abs(x["flow_yi"])) if items else None
            ex_top1 = (tot_flow - top1["flow_yi"]) if top1 else tot_flow

            # Category breakdown
            cat_agg: Dict[str, dict] = {}
            for x in items:
                cat = x["category"]
                if cat not in cat_agg:
                    cat_agg[cat] = {"category": cat, "d1_yi": 0.0, "aum_yi": 0.0, "count": 0, "in_cnt": 0, "out_cnt": 0}
                cat_agg[cat]["d1_yi"] += x["flow_yi"]
                cat_agg[cat]["aum_yi"] += x["aum_yi"]
                cat_agg[cat]["count"] += 1
                if x["flow_yi"] > 0.01:
                    cat_agg[cat]["in_cnt"] += 1
                elif x["flow_yi"] < -0.01:
                    cat_agg[cat]["out_cnt"] += 1
            cat_list = sorted(
                [
                    {**v, "d1_yi": round(v["d1_yi"], 2), "aum_yi": round(v["aum_yi"], 1)}
                    for v in cat_agg.values()
                ],
                key=lambda x: x["d1_yi"],
            )

            sorted_by_flow = sorted(items, key=lambda x: x["flow_yi"])
            top_out = sorted_by_flow[:15]
            top_in = sorted_by_flow[-15:][::-1]

            mkt_rows.append(
                (
                    dt_curr,
                    univ,
                    len(items),
                    active_cnt,
                    inflow_cnt,
                    outflow_cnt,
                    round(tot_flow, 2),
                    round(ex_top1, 2),
                    top1["code"] if top1 else "",
                    top1["name"] if top1 else "",
                    round(top1["flow_yi"], 2) if top1 else 0.0,
                    json.dumps(cat_list, ensure_ascii=False),
                    json.dumps(top_in, ensure_ascii=False),
                    json.dumps(top_out, ensure_ascii=False),
                )
            )

    if mkt_rows:
        with conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO market_daily_flow
                (trade_date, universe, total_funds, active_funds, inflow_cnt, outflow_cnt,
                 net_flow_yi, ex_top1_flow_yi, top1_code, top1_name, top1_flow_yi,
                 cat_breakdown_json, top_inflows_json, top_outflows_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                mkt_rows,
            )

    # Persist recent 5 trading days of per-ETF official shares for overseas Tencent p[76] fallback
    snap_rows = []
    for dt in valid_ex_dates[-5:]:
        m_dt = {**sse_by_date[dt], **szse_by_date[dt]}
        for c, meta in a_eq_meta.items():
            if c in m_dt and m_dt[c][1] > 0:
                nm, is_br, bcat, ex = meta
                snap_rows.append((dt, c, nm, ex, 1 if is_br else 0, bcat, m_dt[c][1]))
    if snap_rows:
        with conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO market_etf_shares
                (trade_date, code, name, ex, is_broad, category, shares)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                snap_rows,
            )
            # Keep only latest 10 snapshot dates to keep SQLite compact
            conn.execute(
                """
                DELETE FROM market_etf_shares
                WHERE trade_date NOT IN (
                    SELECT DISTINCT trade_date FROM market_etf_shares
                    ORDER BY trade_date DESC LIMIT 10
                )
                """
            )
    conn.close()
    return {
        "ok": True,
        "source": "official_sse_szse",
        "dates_checked": len(target_dates),
        "valid_exchange_days": len(valid_ex_dates),
        "latest_date": latest_ex_date,
        "core36_rows": inserted_36,
        "market_flow_days": len(mkt_rows) // 2,
        "a_equity_universe": len(all_eq_codes),
        "broad_all_universe": sum(1 for v in a_eq_meta.values() if v[1]),
    }


def sync_latest_closed_via_tencent_p76(
    daily_kline: Optional[Dict[str, Dict[str, dict]]] = None,
    all_dates: Optional[List[str]] = None,
) -> dict:
    """Overseas-safe fallback when SSE/SZSE direct APIs are blocked from cloud runners.
    Uses Tencent qt.gtimg.cn field p[76] (verified 1.000000 exact match against official SSE/SZSE
    daily shares across all ~1,419 A-share equity ETFs) compared against the prior trading day
    stored in `market_etf_shares`.
    """
    init_db()
    if daily_kline is None:
        daily_kline = {}
        def _kline(code_ex):
            code, ex = code_ex
            try:
                return code, fetch_tencent_daily(code, ex, days=40)
            except Exception:
                return code, {}
        with ThreadPoolExecutor(max_workers=10) as ex:
            for code, kd in ex.map(_kline, [(e["code"], e["ex"]) for e in BROAD_ETFS]):
                daily_kline[code] = kd
    if not all_dates:
        all_dates = sorted(daily_kline.get("510300", {}).keys())
    if len(all_dates) < 2:
        return {"ok": False, "source": "tencent_p76", "error": "Insufficient trading calendar from Tencent"}

    conn = get_conn()
    r_prev = conn.execute("SELECT MAX(trade_date) AS d FROM market_etf_shares").fetchone()
    prev_dt = r_prev["d"] if r_prev and r_prev["d"] else None
    if not prev_dt:
        conn.close()
        return {"ok": False, "source": "tencent_p76", "error": "No baseline snapshot in market_etf_shares"}

    prev_rows = conn.execute(
        "SELECT code, name, ex, is_broad, category, shares FROM market_etf_shares WHERE trade_date = ?",
        (prev_dt,),
    ).fetchall()
    prev_map = {r["code"]: dict(r) for r in prev_rows}
    if len(prev_map) < 500:
        conn.close()
        return {"ok": False, "source": "tencent_p76", "error": f"Incomplete baseline snapshot ({len(prev_map)})"}

    # Determine expected latest closed official-share date from live quote date & trading calendar
    probe_codes = ["510300", "510500", "588000", "159915", "159919", "159949"]
    probe_q = fetch_tencent_quotes(probe_codes)
    ts_raw = probe_q.get("510300", {}).get("ts_raw", "")
    live_date = f"{ts_raw[:4]}-{ts_raw[4:6]}-{ts_raw[6:8]}" if len(ts_raw) >= 8 else datetime.now().strftime("%Y-%m-%d")

    # Latest fully closed day whose official shares p[76] can reflect:
    # During live trading of day T (live_date == all_dates[-1]), p[76] reflects T-1 (all_dates[-2]).
    # After close (>= 19:00 CST) or next morning, p[76] may reflect the next closed date.
    changed_probes = 0
    for pc in probe_codes:
        old_sh = prev_map.get(pc, {}).get("shares", 0.0)
        new_sh = probe_q.get(pc, {}).get("shares", 0.0)
        if old_sh > 0 and new_sh > 0 and abs(new_sh - old_sh) >= 1.0:
            changed_probes += 1

    if changed_probes < 4:
        conn.close()
        return {
            "ok": True,
            "source": "tencent_p76",
            "status": "up_to_date",
            "latest_date": prev_dt,
            "changed_probes": changed_probes,
        }

    # Resolve target_dt: strictly advance to the expected closed trading date after prev_dt
    future_dates = [d for d in all_dates if d > prev_dt]
    if not future_dates:
        conn.close()
        return {"ok": False, "source": "tencent_p76", "error": f"No trading date after {prev_dt}"}

    # If live_date is today's ongoing session (in future_dates and < 18:00 CST), official shares are for the day before live_date
    now_hhmm = datetime.now().strftime("%H%M")
    if live_date in future_dates and now_hhmm < "1800":
        closed_candidates = [d for d in future_dates if d < live_date]
        if not closed_candidates:
            conn.close()
            return {"ok": True, "source": "tencent_p76", "status": "waiting_close", "latest_date": prev_dt}
        target_dt = closed_candidates[-1]
    else:
        target_dt = future_dates[-1]

    # Fetch live quotes (p[76] exact official shares + pre_close/close) for all ~1,419 A-share equity ETFs
    all_codes = sorted(prev_map.keys())
    quotes = fetch_tencent_quotes(all_codes, batch_size=60)
    hit_cnt = sum(1 for c in all_codes if quotes.get(c, {}).get("shares", 0.0) > 0)
    if hit_cnt < int(len(all_codes) * 0.90):
        conn.close()
        return {"ok": False, "source": "tencent_p76", "error": f"Low quote coverage {hit_cnt}/{len(all_codes)}"}

    def _px_for(c: str) -> float:
        kd = daily_kline.get(c, {})
        if target_dt in kd and kd[target_dt]["close"] > 0:
            return kd[target_dt]["close"]
        q = quotes.get(c)
        if not q:
            return 0.0
        # When live_date > target_dt (e.g. next trading morning), pre_close IS target_dt's exact official close!
        if live_date > target_dt and q["pre_close"] > 0:
            return q["pre_close"]
        return q["last"] or q["pre_close"] or 0.0

    eq_items = []
    br_items = []
    new_snap_rows = []
    for c in all_codes:
        meta = prev_map[c]
        q = quotes.get(c)
        if not q or q["shares"] <= 0:
            continue
        sh0 = meta["shares"]
        sh1 = q["shares"]
        px = _px_for(c)
        new_snap_rows.append((target_dt, c, meta["name"], meta["ex"], meta["is_broad"], meta["category"], sh1))
        if px <= 0:
            continue
        fl = (sh1 - sh0) * px / 1e8
        aum = sh1 * px / 1e8
        rec = {
            "code": c,
            "name": BROAD_ETF_MAP[c]["name"] if c in BROAD_ETF_MAP else meta["name"],
            "category": meta["category"],
            "flow_yi": round(fl, 2),
            "delta_wan": round((sh1 - sh0) / 1e4, 1),
            "aum_yi": round(aum, 1),
            "close": round(px, 3),
        }
        eq_items.append(rec)
        if meta["is_broad"]:
            br_items.append(rec)

    # Update daily_shares for 36 core broad-base ETFs
    rows_36 = []
    for etf in BROAD_ETFS:
        code = etf["code"]
        k = daily_kline.get(code, {}).get(target_dt)
        q = quotes.get(code)
        if not k or not q or q["shares"] <= 0:
            continue
        prior_rows = conn.execute(
            "SELECT shares, amount_yi FROM daily_shares WHERE code = ? AND trade_date < ? ORDER BY trade_date DESC LIMIT 20",
            (code, target_dt),
        ).fetchall()
        prior_rows = list(reversed(prior_rows))
        prev_sh = prior_rows[-1]["shares"] if (prior_rows and prior_rows[-1]["shares"] > 0) else prev_map.get(code, {}).get("shares", 0.0)
        amt_hist = [float(r["amount_yi"]) for r in prior_rows if r["amount_yi"] is not None]
        delta_sh = (q["shares"] - prev_sh) if prev_sh and prev_sh > 0 else 0.0
        net_fl = delta_sh * k["close"] / 1e8
        vr20 = (k["amount_yi"] / float(np.mean(amt_hist[-20:]))) if len(amt_hist) >= 5 and np.mean(amt_hist[-20:]) > 0 else 1.0
        rows_36.append(
            (
                target_dt, code, etf["name"], etf["category"], q["shares"], k["close"], k["amount_yi"],
                delta_sh, round(net_fl, 4), round(vr20, 3), k["ret_pct"], k["intraday_pos"],
            )
        )

    # Build market_daily_flow rows for a_equity + broad_all
    mkt_rows = []
    for univ, items in (("a_equity", eq_items), ("broad_all", br_items)):
        tot_flow = sum(x["flow_yi"] for x in items)
        inflow_cnt = sum(1 for x in items if x["flow_yi"] > 0.01)
        outflow_cnt = sum(1 for x in items if x["flow_yi"] < -0.01)
        active_cnt = inflow_cnt + outflow_cnt
        top1 = max(items, key=lambda x: abs(x["flow_yi"])) if items else None
        ex_top1 = (tot_flow - top1["flow_yi"]) if top1 else tot_flow

        cat_agg: Dict[str, dict] = {}
        for x in items:
            cat = x["category"]
            if cat not in cat_agg:
                cat_agg[cat] = {"category": cat, "d1_yi": 0.0, "aum_yi": 0.0, "count": 0, "in_cnt": 0, "out_cnt": 0}
            cat_agg[cat]["d1_yi"] += x["flow_yi"]
            cat_agg[cat]["aum_yi"] += x["aum_yi"]
            cat_agg[cat]["count"] += 1
            if x["flow_yi"] > 0.01:
                cat_agg[cat]["in_cnt"] += 1
            elif x["flow_yi"] < -0.01:
                cat_agg[cat]["out_cnt"] += 1
        cat_list = sorted(
            [{**v, "d1_yi": round(v["d1_yi"], 2), "aum_yi": round(v["aum_yi"], 1)} for v in cat_agg.values()],
            key=lambda x: x["d1_yi"],
        )
        sorted_by_flow = sorted(items, key=lambda x: x["flow_yi"])
        mkt_rows.append(
            (
                target_dt, univ, len(items), active_cnt, inflow_cnt, outflow_cnt,
                round(tot_flow, 2), round(ex_top1, 2),
                top1["code"] if top1 else "", top1["name"] if top1 else "",
                round(top1["flow_yi"], 2) if top1 else 0.0,
                json.dumps(cat_list, ensure_ascii=False),
                json.dumps(sorted_by_flow[-15:][::-1], ensure_ascii=False),
                json.dumps(sorted_by_flow[:15], ensure_ascii=False),
            )
        )

    with conn:
        if rows_36:
            conn.executemany(
                """
                INSERT OR REPLACE INTO daily_shares
                (trade_date, code, name, category, shares, close, amount_yi,
                 delta_shares, net_flow_yi, vol_ratio_20d, ret_pct, intraday_pos)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows_36,
            )
        conn.executemany(
            """
            INSERT OR REPLACE INTO market_daily_flow
            (trade_date, universe, total_funds, active_funds, inflow_cnt, outflow_cnt,
             net_flow_yi, ex_top1_flow_yi, top1_code, top1_name, top1_flow_yi,
             cat_breakdown_json, top_inflows_json, top_outflows_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            mkt_rows,
        )
        conn.executemany(
            """
            INSERT OR REPLACE INTO market_etf_shares
            (trade_date, code, name, ex, is_broad, category, shares)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            new_snap_rows,
        )
        conn.execute(
            """
            DELETE FROM market_etf_shares
            WHERE trade_date NOT IN (
                SELECT DISTINCT trade_date FROM market_etf_shares
                ORDER BY trade_date DESC LIMIT 10
            )
            """
        )
    conn.close()
    return {
        "ok": True,
        "source": "tencent_p76_fallback",
        "prev_date": prev_dt,
        "latest_date": target_dt,
        "core36_rows": len(rows_36),
        "a_equity_universe": len(eq_items),
        "broad_all_universe": len(br_items),
    }


def _classify_regime(vol_ratio: float, prem_bp: float, active_buy_pct: float = 50.0) -> str:
    if vol_ratio >= VOL_RATIO_SURGE:
        if prem_bp >= PREM_STRONG_BP or (prem_bp >= PREM_MILD_BP and active_buy_pct >= 55.0):
            return "放量·申购压力"
        if prem_bp <= -PREM_STRONG_BP or (prem_bp <= -PREM_MILD_BP and active_buy_pct <= 45.0):
            return "放量·赎回压力"
        return "放量·方向不明"
    if vol_ratio >= VOL_RATIO_ELEVATED:
        if prem_bp >= PREM_MILD_BP:
            return "偏申购(弱)"
        if prem_bp <= -PREM_MILD_BP:
            return "偏赎回(弱)"
        return "常态"
    if prem_bp >= PREM_STRONG_BP:
        return "偏申购(弱)"
    if prem_bp <= -PREM_STRONG_BP:
        return "偏赎回(弱)"
    return "常态"


def _historical_regime_bucket(vol_ratio: float, proxy_dir: float) -> str:
    if vol_ratio >= VOL_RATIO_SURGE:
        if proxy_dir >= 0.25:
            return "放量·申购压力"
        if proxy_dir <= -0.25:
            return "放量·赎回压力"
        return "放量·方向不明"
    if proxy_dir >= 0.20:
        return "偏申购(弱)"
    if proxy_dir <= -0.20:
        return "偏赎回(弱)"
    return "常态"


def compute_calibration_table() -> Dict[str, dict]:
    """Calibrate intraday broad-base regimes against UNIFIED full-market A-share Equity ETF official flows."""
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT d.trade_date,
               SUM(d.vol_ratio_20d * d.amount_yi) / NULLIF(SUM(d.amount_yi), 0) AS w_vr,
               SUM((d.intraday_pos - 0.5) * 2.0 * d.amount_yi) / NULLIF(SUM(d.amount_yi), 0) AS w_dir,
               COALESCE(m.net_flow_yi, SUM(d.net_flow_yi)) AS tot_flow
        FROM daily_shares d
        LEFT JOIN market_daily_flow m
          ON d.trade_date = m.trade_date AND m.universe = 'a_equity'
        WHERE d.delta_shares != 0
        GROUP BY d.trade_date
        HAVING COUNT(*) >= 18
        ORDER BY d.trade_date ASC
        """
    ).fetchall()
    conn.close()

    buckets: Dict[str, List[float]] = {
        "放量·申购压力": [],
        "放量·赎回压力": [],
        "放量·方向不明": [],
        "偏申购(弱)": [],
        "偏赎回(弱)": [],
        "常态": [],
    }
    for r in rows:
        vr = r["w_vr"] or 1.0
        w_dir = r["w_dir"] or 0.0
        b = _historical_regime_bucket(vr, w_dir)
        buckets[b].append(float(r["tot_flow"] or 0.0))

    table = {}
    for bname, vals in buckets.items():
        n = len(vals)
        if n == 0:
            table[bname] = {
                "n": 0, "inc_prob_pct": None, "median_yi": None,
                "q25_yi": None, "q75_yi": None, "confidence": "无样本",
                "note": "历史回溯样本不足",
            }
            continue
        arr = np.array(vals, dtype=float)
        inc_prob = float(np.mean(arr > 0) * 100.0)
        med = float(np.median(arr))
        q25 = float(np.percentile(arr, 25))
        q75 = float(np.percentile(arr, 75))
        if n < 8:
            conf = "低(样本少)"
            note = f"仅 {n} 个历史同类日，统计不稳定"
        elif (q25 < 0 < q75) and (40.0 <= inc_prob <= 60.0):
            conf = "低(方向离散)"
            note = f"四分位跨零 ({q25:+.1f}~{q75:+.1f}亿)，无明确方向指向"
        elif (q25 > 0 and inc_prob >= 65.0) or (q75 < 0 and inc_prob <= 35.0):
            conf = "较高"
            note = "四分位同向且胜率偏离中性显著"
        else:
            conf = "中"
            note = "存在一定统计倾向但仍有反例"
        table[bname] = {
            "n": n,
            "inc_prob_pct": round(inc_prob, 1),
            "median_yi": round(med, 2),
            "q25_yi": round(q25, 2),
            "q75_yi": round(q75, 2),
            "confidence": conf,
            "note": note,
        }
    return table


def _hhmm_to_trading_min(hhmm: str) -> int:
    m = int(hhmm[:2]) * 60 + int(hhmm[2:])
    if m <= 570:
        return 0
    if m <= 690:
        return m - 570
    if m < 780:
        return 120
    if m <= 900:
        return 120 + (m - 780)
    return 240


def _interpolate_baseline(baseline_map: Dict[str, float], hhmm_now: str) -> float:
    if not baseline_map:
        return 0.0
    dedup: Dict[int, float] = {}
    for k, v in baseline_map.items():
        dedup[_hhmm_to_trading_min(k)] = float(v)
    pts = sorted(dedup.items())
    tn = _hhmm_to_trading_min(hhmm_now)
    if tn <= 0:
        return pts[0][1] * (1.0 / max(1, pts[0][0]))
    if tn >= pts[-1][0]:
        return pts[-1][1]
    if tn <= pts[0][0]:
        return pts[0][1] * (tn / max(1, pts[0][0]))
    for i in range(len(pts) - 1):
        t0, v0 = pts[i]
        t1, v1 = pts[i + 1]
        if t0 <= tn <= t1:
            frac = (tn - t0) / max(1, t1 - t0)
            return v0 + frac * (v1 - v0)
    return pts[-1][1]


def sample_intraday_once() -> dict:
    """Take one real-time snapshot across all 36 pure broad-base ETFs and persist to SQLite."""
    init_db()
    codes = [e["code"] for e in BROAD_ETFS]
    quotes = fetch_tencent_quotes(codes)

    sample_ts_raw = ""
    for c in codes:
        t = quotes.get(c, {}).get("ts_raw", "")
        if len(t) >= 14 and t > sample_ts_raw:
            sample_ts_raw = t
    if len(sample_ts_raw) >= 14:
        trade_date = f"{sample_ts_raw[:4]}-{sample_ts_raw[4:6]}-{sample_ts_raw[6:8]}"
        ts_str = f"{sample_ts_raw[8:10]}:{sample_ts_raw[10:12]}:{sample_ts_raw[12:14]}"
        hhmm = sample_ts_raw[8:12]
    else:
        now = datetime.now()
        trade_date = now.strftime("%Y-%m-%d")
        ts_str = now.strftime("%H:%M:%S")
        hhmm = now.strftime("%H%M")
    hhmm_eff = "1500" if hhmm >= "1500" else ("0931" if hhmm < "0931" else hhmm)

    conn = get_conn()
    # Clean retired ETF ticks from today
    placeholders = ",".join("?" for _ in codes)
    with conn:
        conn.execute(f"DELETE FROM intraday_ticks WHERE code NOT IN ({placeholders})", codes)

    bl_rows = conn.execute("SELECT code, hhmm, avg_cum_amt_yuan FROM intraday_baseline").fetchall()
    baselines: Dict[str, Dict[str, float]] = {}
    for r in bl_rows:
        baselines.setdefault(r["code"], {})[r["hhmm"]] = float(r["avg_cum_amt_yuan"])

    prev_ticks = conn.execute(
        "SELECT code, cum_amt_yuan, w_prem_bp FROM intraday_ticks WHERE trade_date = ? ORDER BY ts ASC",
        (trade_date,),
    ).fetchall()
    last_tick_by_code = {r["code"]: (float(r["cum_amt_yuan"]), float(r["w_prem_bp"])) for r in prev_ticks}

    tick_rows = []
    etf_results = []
    tot_amt = tot_base = tot_wprem_num = tot_buy = tot_sell = 0.0
    sig_counts = {"申购": 0, "赎回": 0, "放量不明": 0, "常态": 0}

    for etf in BROAD_ETFS:
        code = etf["code"]
        q = quotes.get(code)
        if not q or q["last"] <= 0:
            continue
        iopv = q["iopv"] if q["iopv"] > 0 else q["last"]
        prem_bp = (q["last"] - iopv) / iopv * 10000.0 if iopv > 0 else 0.0
        cum_amt = q["amt_yuan"]
        prev_amt, prev_wprem = last_tick_by_code.get(code, (0.0, prem_bp))
        delta_amt = max(0.0, cum_amt - prev_amt)
        if cum_amt > 0 and prev_amt > 0 and delta_amt > 0:
            w_prem_bp = (prev_wprem * prev_amt + prem_bp * delta_amt) / cum_amt
        elif prev_amt > 0:
            w_prem_bp = prev_wprem
        else:
            w_prem_bp = prem_bp

        base_amt = _interpolate_baseline(baselines.get(code, {}), hhmm_eff)
        vol_ratio = (cum_amt / base_amt) if base_amt > 0 else 1.0
        excess_yi = (cum_amt - base_amt) / 1e8 if base_amt > 0 else 0.0
        sig = _classify_regime(vol_ratio, w_prem_bp, q["active_buy_pct"])

        if "申购" in sig:
            sig_counts["申购"] += 1
        elif "赎回" in sig:
            sig_counts["赎回"] += 1
        elif "方向不明" in sig:
            sig_counts["放量不明"] += 1
        else:
            sig_counts["常态"] += 1

        tot_amt += cum_amt
        tot_base += base_amt
        tot_wprem_num += w_prem_bp * cum_amt
        tot_buy += q["buy_vol"]
        tot_sell += q["sell_vol"]

        tick_rows.append(
            (
                trade_date, ts_str, code, q["last"], iopv, round(prem_bp, 2), round(w_prem_bp, 2),
                round(cum_amt, 2), round(delta_amt, 2), q["buy_vol"], q["sell_vol"],
                q["active_buy_pct"], round(vol_ratio, 3), round(excess_yi, 3), sig,
            )
        )
        etf_results.append(
            {
                "code": code, "name": etf["name"], "category": etf["category"],
                "last": q["last"], "iopv": round(iopv, 4), "prem_bp": round(prem_bp, 1),
                "w_prem_bp": round(w_prem_bp, 1), "vol_ratio": round(vol_ratio, 2),
                "amt_yi": round(cum_amt / 1e8, 2), "excess_yi": round(excess_yi, 2),
                "active_buy_pct": round(q["active_buy_pct"], 1), "signal": sig,
                "shares_yi": round(q["shares"] / 1e8, 2),
            }
        )

    if tick_rows:
        with conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO intraday_ticks
                (trade_date, ts, code, last, iopv, prem_bp, w_prem_bp,
                 cum_amt_yuan, delta_amt_yuan, buy_vol, sell_vol, active_buy_pct,
                 vol_ratio, excess_amt_yi, signal)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tick_rows,
            )
    conn.close()

    pool_vr = (tot_amt / tot_base) if tot_base > 0 else 1.0
    pool_wprem_bp = (tot_wprem_num / tot_amt) if tot_amt > 0 else 0.0
    pool_active_buy = (tot_buy / (tot_buy + tot_sell) * 100.0) if (tot_buy + tot_sell) > 0 else 50.0
    pool_signal = _classify_regime(pool_vr, pool_wprem_bp, pool_active_buy)
    cal_table = compute_calibration_table()

    etf_results.sort(key=lambda x: x["excess_yi"], reverse=True)
    return {
        "trade_date": trade_date,
        "ts": ts_str,
        "market_status": "盘中" if ("09:30:00" <= ts_str <= "15:00:30") else "已收盘快照",
        "pool": {
            "signal": pool_signal,
            "vol_ratio": round(pool_vr, 2),
            "w_prem_pct": round(pool_wprem_bp / 100.0, 3),
            "w_prem_bp": round(pool_wprem_bp, 2),
            "amt_yi": round(tot_amt / 1e8, 1),
            "excess_yi": round((tot_amt - tot_base) / 1e8, 1),
            "active_buy_pct": round(pool_active_buy, 1),
            "sig_counts": sig_counts,
            "calibration": cal_table.get(pool_signal, {}),
        },
        "calibration_table": cal_table,
        "items": etf_results,
    }


def get_intraday_dashboard_data(trade_date: Optional[str] = None) -> dict:
    init_db()
    conn = get_conn()
    if not trade_date:
        r = conn.execute("SELECT MAX(trade_date) AS d FROM intraday_ticks").fetchone()
        trade_date = r["d"] if r and r["d"] else None
    if not trade_date:
        conn.close()
        return sample_intraday_once()

    r_ts = conn.execute("SELECT MAX(ts) AS t FROM intraday_ticks WHERE trade_date = ?", (trade_date,)).fetchone()
    latest_ts = r_ts["t"]

    curve_rows = conn.execute(
        """
        SELECT ts,
               SUM(cum_amt_yuan) AS tot_amt,
               SUM(cum_amt_yuan / NULLIF(vol_ratio, 0)) AS tot_base,
               SUM(w_prem_bp * cum_amt_yuan) / NULLIF(SUM(cum_amt_yuan), 0) AS pool_wprem_bp
        FROM intraday_ticks
        WHERE trade_date = ?
        GROUP BY ts
        ORDER BY ts ASC
        """,
        (trade_date,),
    ).fetchall()

    series = []
    for cr in curve_rows:
        vr = (cr["tot_amt"] / cr["tot_base"]) if cr["tot_base"] and cr["tot_base"] > 0 else 1.0
        series.append(
            {
                "ts": cr["ts"][:5],
                "vol_ratio": round(vr, 3),
                "w_prem_bp": round(float(cr["pool_wprem_bp"] or 0.0), 2),
                "amt_yi": round(float(cr["tot_amt"] or 0.0) / 1e8, 1),
            }
        )

    latest_rows = conn.execute(
        "SELECT * FROM intraday_ticks WHERE trade_date = ? AND ts = ? ORDER BY excess_amt_yi DESC",
        (trade_date, latest_ts),
    ).fetchall()
    conn.close()

    tot_amt = sum(float(r["cum_amt_yuan"]) for r in latest_rows)
    tot_base = sum(float(r["cum_amt_yuan"]) / float(r["vol_ratio"]) for r in latest_rows if float(r["vol_ratio"]) > 0)
    tot_wprem_num = sum(float(r["w_prem_bp"]) * float(r["cum_amt_yuan"]) for r in latest_rows)
    tot_buy = sum(float(r["buy_vol"]) for r in latest_rows)
    tot_sell = sum(float(r["sell_vol"]) for r in latest_rows)
    sig_counts = {"申购": 0, "赎回": 0, "放量不明": 0, "常态": 0}

    items = []
    for r in latest_rows:
        meta = BROAD_ETF_MAP.get(r["code"])
        if not meta:
            continue
        sig = r["signal"]
        if "申购" in sig:
            sig_counts["申购"] += 1
        elif "赎回" in sig:
            sig_counts["赎回"] += 1
        elif "方向不明" in sig:
            sig_counts["放量不明"] += 1
        else:
            sig_counts["常态"] += 1
        items.append(
            {
                "code": r["code"], "name": meta["name"], "category": meta["category"],
                "last": round(float(r["last"]), 3), "iopv": round(float(r["iopv"]), 4),
                "prem_bp": round(float(r["prem_bp"]), 1), "w_prem_bp": round(float(r["w_prem_bp"]), 1),
                "vol_ratio": round(float(r["vol_ratio"]), 2), "amt_yi": round(float(r["cum_amt_yuan"]) / 1e8, 2),
                "excess_yi": round(float(r["excess_amt_yi"]), 2), "active_buy_pct": round(float(r["active_buy_pct"]), 1),
                "signal": sig,
            }
        )

    pool_vr = (tot_amt / tot_base) if tot_base > 0 else 1.0
    pool_wprem_bp = (tot_wprem_num / tot_amt) if tot_amt > 0 else 0.0
    pool_active_buy = (tot_buy / (tot_buy + tot_sell) * 100.0) if (tot_buy + tot_sell) > 0 else 50.0
    pool_signal = _classify_regime(pool_vr, pool_wprem_bp, pool_active_buy)
    cal_table = compute_calibration_table()

    return {
        "trade_date": trade_date,
        "ts": latest_ts,
        "market_status": "盘中" if ("09:30:00" <= latest_ts <= "15:00:30") else "已收盘快照",
        "pool": {
            "signal": pool_signal,
            "vol_ratio": round(pool_vr, 2),
            "w_prem_pct": round(pool_wprem_bp / 100.0, 3),
            "w_prem_bp": round(pool_wprem_bp, 2),
            "amt_yi": round(tot_amt / 1e8, 1),
            "excess_yi": round((tot_amt - tot_base) / 1e8, 1),
            "active_buy_pct": round(pool_active_buy, 1),
            "sig_counts": sig_counts,
            "calibration": cal_table.get(pool_signal, {}),
        },
        "calibration_table": cal_table,
        "series": series,
        "items": items,
    }


def _load_universe_daily(conn, universe: str) -> Optional[dict]:
    rows = conn.execute(
        "SELECT * FROM market_daily_flow WHERE universe = ? ORDER BY trade_date ASC",
        (universe,),
    ).fetchall()
    if not rows:
        return None
    latest = rows[-1]
    series = [
        {
            "date": r["trade_date"],
            "net_flow_yi": round(float(r["net_flow_yi"]), 2),
            "ex_top1_flow_yi": round(float(r["ex_top1_flow_yi"]), 2),
            "top1_name": r["top1_name"],
            "top1_code": r["top1_code"],
            "top1_flow_yi": round(float(r["top1_flow_yi"]), 2),
            "inflow_cnt": int(r["inflow_cnt"]),
            "outflow_cnt": int(r["outflow_cnt"]),
            "total_funds": int(r["total_funds"]),
            "active_funds": int(r["active_funds"]),
        }
        for r in rows
    ]
    d1 = series[-1]["net_flow_yi"]
    d1_ex = series[-1]["ex_top1_flow_yi"]
    d5 = round(sum(x["net_flow_yi"] for x in series[-5:]), 2)
    d20 = round(sum(x["net_flow_yi"] for x in series[-20:]), 2)
    d60 = round(sum(x["net_flow_yi"] for x in series[-60:]), 2)
    in_c, out_c = series[-1]["inflow_cnt"], series[-1]["outflow_cnt"]
    act_c = max(1, in_c + out_c)
    sign_flipped = (d1 > 0 and d1_ex < 0) or (d1 < 0 and d1_ex > 0)

    # Compute 5D category totals from last 5 rows
    cat_5d: Dict[str, float] = {}
    for r in rows[-5:]:
        for cobj in json.loads(r["cat_breakdown_json"] or "[]"):
            cat_5d[cobj["category"]] = cat_5d.get(cobj["category"], 0.0) + float(cobj["d1_yi"])
    by_cat = []
    for cobj in json.loads(latest["cat_breakdown_json"] or "[]"):
        by_cat.append({**cobj, "d5_yi": round(cat_5d.get(cobj["category"], cobj["d1_yi"]), 2)})

    return {
        "universe": universe,
        "label": "全市场A股股票型ETF" if universe == "a_equity" else "全市场标准宽基ETF",
        "latest_date": latest["trade_date"],
        "total_funds": int(latest["total_funds"]),
        "kpi": {
            "d1_yi": d1,
            "d1_ex_top1_yi": d1_ex,
            "top1_code": latest["top1_code"],
            "top1_name": latest["top1_name"],
            "top1_flow_yi": round(float(latest["top1_flow_yi"]), 2),
            "sign_flipped": sign_flipped,
            "d5_yi": d5,
            "d20_yi": d20,
            "d60_yi": d60,
            "inflow_cnt": in_c,
            "outflow_cnt": out_c,
            "active_cnt": in_c + out_c,
            "sync_rate_pct": round(in_c / act_c * 100.0, 1),
        },
        "by_category": by_cat,
        "daily_series": series[-60:],
        "top_inflows": json.loads(latest["top_inflows_json"] or "[]"),
        "top_outflows": json.loads(latest["top_outflows_json"] or "[]"),
    }


def get_daily_flow_summary() -> dict:
    """Return unified full-market official exchange daily flows (`a_equity` primary + `broad_all` toggle)."""
    init_db()
    conn = get_conn()
    a_eq = _load_universe_daily(conn, "a_equity")
    broad = _load_universe_daily(conn, "broad_all")
    conn.close()

    if not a_eq:
        return {"ok": False, "message": "尚无全市场官方日终份额数据，请先运行 cli.py init"}

    return {
        "ok": True,
        "latest_date": a_eq["latest_date"],
        "default_universe": "a_equity",
        "universes": {
            "a_equity": a_eq,
            "broad_all": broad,
        },
        # Backward-compatible top-level aliases pointing to unified primary (`a_equity`)
        "kpi": {
            "d1_yi": a_eq["kpi"]["d1_yi"],
            "d5_yi": a_eq["kpi"]["d5_yi"],
            "d20_yi": a_eq["kpi"]["d20_yi"],
            "d60_yi": a_eq["kpi"]["d60_yi"],
            "sync_in": a_eq["kpi"]["inflow_cnt"],
            "sync_out": a_eq["kpi"]["outflow_cnt"],
            "sync_total": a_eq["kpi"]["active_cnt"],
            "sync_rate_pct": a_eq["kpi"]["sync_rate_pct"],
        },
        "by_category": a_eq["by_category"],
        "daily_series": a_eq["daily_series"],
    }
