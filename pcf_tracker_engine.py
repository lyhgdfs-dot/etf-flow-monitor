"""Module 2: 18 Active Management Equity ETFs ("18罗汉") Daily PCF Decomposition Engine.

Improvements over the blogger's prototype:
1. Covers all 18 active equity ETFs (9 SSE 581xxx via official SSE JSON + 9 SZSE 1589xx via official SZSE XML).
2. Auto-backfills recent trading days of SZSE PCF XMLs so T-1 active rebalance tracking works immediately on day 1,
   while persisting daily SSE snapshots to build continuous 18-fund time series automatically.
3. Exact additive Dual-Factor Weight Attribution:
     delta_weight = rebalance_pp + price_pp
   using counterfactual midpoint weights so industry/stock moves cleanly separate active buying from price drift.
4. Anti-Distortion Concentration Audit (directly fixing the "1 fund skews the 18-fund mean" trap):
   - Exposes both Mean Weight and Holder Median Weight, Holder Count, Max Single-Fund Weight & Name,
     and raises a "单基主导" badge whenever <= 2 funds hold a stock or 1 fund accounts for > 60% of total weight.
   - Flags industry-level "市值拖累/逆势加仓" or "涨价虚增/暗中减仓" divergences when total weight sign disagrees
     with active rebalance sign (fixing the "bank looks down but rebalance was positive" misread).
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import numpy as np

from config import ACTIVE_ETF_MAP, ACTIVE_ETFS_18, PCF_ACTIVE_CHANGE_PCT
from data_sources import (
    fetch_sse_pcf,
    fetch_sw_industry_map,
    fetch_szse_pcf,
    fetch_tencent_daily,
    fetch_tencent_quotes,
)
from storage import get_conn, init_db


def sync_sw_industry_cache(force: bool = False) -> int:
    """Populate stock_industry table once (cached in SQLite)."""
    init_db()
    conn = get_conn()
    cnt = conn.execute("SELECT COUNT(*) AS c FROM stock_industry").fetchone()["c"]
    if cnt > 3000 and not force:
        conn.close()
        return cnt
    mapping = fetch_sw_industry_map()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = [(sc, sw_c, l1, l2, now_str) for sc, (sw_c, l1, l2) in mapping.items()]
    with conn:
        conn.executemany(
            """
            INSERT OR REPLACE INTO stock_industry (stock_code, sw_code, industry_l1, industry_l2, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            rows,
        )
    conn.close()
    return len(rows)


def _save_pcf_record(conn, pcf: dict, total_shares: float) -> None:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cu = pcf["creation_unit"] if pcf["creation_unit"] > 0 else 1.0
    mult = (total_shares / cu) if total_shares > 0 else 0.0
    meta = ACTIVE_ETF_MAP.get(pcf["fund_code"], {})
    short_name = meta.get("name") or pcf["fund_name"]

    with conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO pcf_header
            (trade_date, fund_code, fund_name, ex, creation_unit, total_shares, nav, est_cash, record_num, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pcf["trade_date"],
                pcf["fund_code"],
                short_name,
                pcf["ex"],
                cu,
                total_shares,
                pcf["nav"],
                pcf["est_cash"],
                len(pcf["components"]),
                now_str,
            ),
        )
        conn.execute(
            "DELETE FROM pcf_components WHERE trade_date = ? AND fund_code = ?",
            (pcf["trade_date"], pcf["fund_code"]),
        )
        comp_rows = [
            (
                pcf["trade_date"],
                pcf["fund_code"],
                c["stock_code"],
                c["stock_name"],
                c["qty_per_unit"],
                c["sub_flag"],
                round(c["qty_per_unit"] * mult, 2),
            )
            for c in pcf["components"]
        ]
        conn.executemany(
            """
            INSERT INTO pcf_components
            (trade_date, fund_code, stock_code, stock_name, qty_per_unit, sub_flag, est_total_shares)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            comp_rows,
        )


def fetch_all_active_pcf(backfill_szse_days: int = 4) -> dict:
    """Fetch latest PCF for all 18 active ETFs, plus recent historical trading days for SZSE 9 ETFs."""
    init_db()
    # Live total shares for all 18 ETFs from Tencent
    all_codes = [e["code"] for e in ACTIVE_ETFS_18]
    quotes = fetch_tencent_quotes(all_codes)
    shares_map = {c: quotes.get(c, {}).get("shares", 0.0) for c in all_codes}

    # Candidate recent weekday YYYYMMDD strings for SZSE historical PCF XMLs
    today = datetime.now().date()
    recent_days = []
    for i in range(12):
        d = today - timedelta(days=i)
        if d.weekday() < 5:
            recent_days.append(d.strftime("%Y%m%d"))
        if len(recent_days) >= max(5, backfill_szse_days + 2):
            break

    sse_funds = [e for e in ACTIVE_ETFS_18 if e["ex"] == "sh"]
    szse_funds = [e for e in ACTIVE_ETFS_18 if e["ex"] == "sz"]

    results = []
    errors = []

    def _fetch_sse(e):
        try:
            pcf = fetch_sse_pcf(e["code"])
            return (e["code"], [pcf] if pcf else [])
        except Exception as exc:
            return (e["code"], f"ERR:{exc}")

    def _fetch_szse(e):
        got = []
        for ymd in recent_days:
            if len(got) >= backfill_szse_days:
                break
            try:
                pcf = fetch_szse_pcf(e["code"], ymd)
                if pcf and pcf["components"]:
                    got.append(pcf)
            except Exception:
                continue
        return (e["code"], got)

    with ThreadPoolExecutor(max_workers=8) as ex:
        for code, res in ex.map(_fetch_sse, sse_funds):
            if isinstance(res, list) and res:
                results.extend(res)
            else:
                errors.append((code, res))
        for code, res in ex.map(_fetch_szse, szse_funds):
            if isinstance(res, list) and res:
                results.extend(res)
            else:
                errors.append((code, res))

    conn = get_conn()
    for pcf in results:
        _save_pcf_record(conn, pcf, shares_map.get(pcf["fund_code"], 0.0))
    conn.close()

    # Ensure stock prices for all constituent stocks are cached for attribution
    _sync_constituent_prices()
    return {
        "ok": True,
        "snapshots_saved": len(results),
        "dates": sorted(set(r["trade_date"] for r in results)),
        "funds_latest_count": len(set(r["fund_code"] for r in results)),
        "errors": errors,
    }


def _sync_constituent_prices() -> int:
    """Fetch recent daily close prices for all stocks appearing in pcf_components."""
    conn = get_conn()
    scodes = [r["stock_code"] for r in conn.execute("SELECT DISTINCT stock_code FROM pcf_components").fetchall()]
    if not scodes:
        conn.close()
        return 0
    # Batch real-time quotes give both latest close and pre_close in <0.5s!
    quotes = fetch_tencent_quotes(scodes, batch_size=60)
    dates = [r["trade_date"] for r in conn.execute("SELECT DISTINCT trade_date FROM pcf_header ORDER BY trade_date DESC LIMIT 2").fetchall()]
    latest_d = dates[0] if dates else datetime.now().strftime("%Y-%m-%d")
    prev_d = dates[1] if len(dates) > 1 else None

    rows = []
    for sc, q in quotes.items():
        if q["last"] > 0:
            rows.append((latest_d, sc, q["last"], q["pre_close"]))
            if prev_d and q["pre_close"] > 0:
                rows.append((prev_d, sc, q["pre_close"], q["pre_close"]))

    with conn:
        conn.executemany(
            """
            INSERT OR REPLACE INTO stock_prices (trade_date, stock_code, close, pre_close)
            VALUES (?, ?, ?, ?)
            """,
            rows,
        )
    conn.close()
    return len(rows)


def _get_price_map(conn, target_date: str, fallback_latest: Dict[str, float]) -> Dict[str, float]:
    rows = conn.execute("SELECT stock_code, close FROM stock_prices WHERE trade_date = ?", (target_date,)).fetchall()
    m = {r["stock_code"]: float(r["close"]) for r in rows if r["close"] and r["close"] > 0}
    for k, v in fallback_latest.items():
        if k not in m:
            m[k] = v
    return m


def analyze_pcf(curr_date: Optional[str] = None, prev_date: Optional[str] = None) -> dict:
    """Run full 18-Active-ETF analysis:
    1. Active rebalance log (增持/减持/新增/退出) using ±5% qty_per_unit threshold (excludes passive creations/redemptions).
    2. Industry TOP15 with exact additive Dual-Factor Decomposition (调仓 vs 股价) + Divergence Badges.
    3. Consensus Holdings TOP30 with Dual-Factor Decomposition + Single-Fund Dominance Anti-Distortion Audit.
    """
    init_db()
    sync_sw_industry_cache()
    conn = get_conn()
    avail_dates = [
        r["trade_date"]
        for r in conn.execute("SELECT DISTINCT trade_date FROM pcf_header ORDER BY trade_date DESC").fetchall()
    ]
    if not avail_dates:
        conn.close()
        return {"ok": False, "message": "尚无 18 罗汉 PCF 数据，请先运行 pcf 同步"}

    if not curr_date or curr_date not in avail_dates:
        curr_date = avail_dates[0]
    if not prev_date:
        older = [d for d in avail_dates if d < curr_date]
        prev_date = older[0] if older else None

    # Load headers
    curr_hdrs = {
        r["fund_code"]: dict(r)
        for r in conn.execute("SELECT * FROM pcf_header WHERE trade_date = ?", (curr_date,)).fetchall()
    }
    prev_hdrs = (
        {
            r["fund_code"]: dict(r)
            for r in conn.execute("SELECT * FROM pcf_header WHERE trade_date = ?", (prev_date,)).fetchall()
        }
        if prev_date
        else {}
    )

    # Load components (exclude qty_per_unit <= 0 as cleared/cash-only placeholders!)
    def _load_comps(dt):
        rows = conn.execute(
            "SELECT * FROM pcf_components WHERE trade_date = ?", (dt,)
        ).fetchall()
        by_fund: Dict[str, Dict[str, dict]] = {}
        for r in rows:
            by_fund.setdefault(r["fund_code"], {})[r["stock_code"]] = dict(r)
        return by_fund

    curr_comps = _load_comps(curr_date)
    prev_comps = _load_comps(prev_date) if prev_date else {}

    # Load prices (latest & prev) + industry map
    latest_p_rows = conn.execute(
        "SELECT stock_code, close, pre_close FROM stock_prices WHERE trade_date = (SELECT MAX(trade_date) FROM stock_prices)"
    ).fetchall()
    fallback_curr_p = {r["stock_code"]: float(r["close"]) for r in latest_p_rows if r["close"]}
    fallback_prev_p = {r["stock_code"]: float(r["pre_close"] or r["close"]) for r in latest_p_rows if r["close"]}
    price_curr = _get_price_map(conn, curr_date, fallback_curr_p)
    price_prev = _get_price_map(conn, prev_date, fallback_prev_p) if prev_date else dict(price_curr)

    ind_rows = conn.execute("SELECT stock_code, industry_l1, industry_l2 FROM stock_industry").fetchall()
    ind_map = {r["stock_code"]: (r["industry_l1"], r["industry_l2"]) for r in ind_rows}
    conn.close()

    # Compute per-fund weights on curr_date (all available funds) & dual-factor attribution on paired funds
    all_funds_curr = sorted(curr_hdrs.keys())
    paired_funds = sorted(set(curr_hdrs.keys()) & set(prev_hdrs.keys()))
    n_funds_curr = max(1, len(all_funds_curr))
    n_funds_paired = len(paired_funds)

    def _fund_weights(fcomps: Dict[str, dict], pmap: Dict[str, float]) -> Tuple[Dict[str, float], float]:
        mvs = {}
        tot = 0.0
        for sc, c in fcomps.items():
            qty = float(c["qty_per_unit"])
            if qty <= 0:
                continue
            mv = qty * pmap.get(sc, 0.0)
            if mv > 0:
                mvs[sc] = mv
                tot += mv
        if tot <= 0:
            return {}, 0.0
        return {sc: (mv / tot * 100.0) for sc, mv in mvs.items()}, tot

    # 1. Per-fund weights & stock metadata
    stock_names: Dict[str, str] = {}
    fund_w_curr: Dict[str, Dict[str, float]] = {}
    fund_w_prev: Dict[str, Dict[str, float]] = {}
    fund_w_mid: Dict[str, Dict[str, float]] = {}  # Counterfactual: curr qty @ prev price

    for fc in all_funds_curr:
        for sc, c in curr_comps.get(fc, {}).items():
            if c["stock_name"]:
                stock_names[sc] = c["stock_name"]
        fund_w_curr[fc], _ = _fund_weights(curr_comps.get(fc, {}), price_curr)

    for fc in paired_funds:
        for sc, c in prev_comps.get(fc, {}).items():
            if c["stock_name"] and sc not in stock_names:
                stock_names[sc] = c["stock_name"]
        fund_w_prev[fc], _ = _fund_weights(prev_comps.get(fc, {}), price_prev)
        fund_w_mid[fc], _ = _fund_weights(curr_comps.get(fc, {}), price_prev)

    # 2. Active Rebalance Records (paired funds only, ±5% qty_per_unit threshold)
    changes = []
    change_counts = {"增持": 0, "减持": 0, "新增": 0, "退出": 0}
    for fc in paired_funds:
        fname = curr_hdrs[fc]["fund_name"]
        c_map = curr_comps.get(fc, {})
        p_map = prev_comps.get(fc, {})
        all_sc = set(c_map.keys()) | set(p_map.keys())
        for sc in all_sc:
            q_curr = float(c_map[sc]["qty_per_unit"]) if sc in c_map else 0.0
            q_prev = float(p_map[sc]["qty_per_unit"]) if sc in p_map else 0.0
            if q_curr <= 0 and q_prev <= 0:
                continue
            est_curr = float(c_map[sc]["est_total_shares"]) if sc in c_map else 0.0
            est_prev = float(p_map[sc]["est_total_shares"]) if sc in p_map else 0.0
            w_c = fund_w_curr.get(fc, {}).get(sc, 0.0)
            w_p = fund_w_prev.get(fc, {}).get(sc, 0.0)
            w_diff = round(w_c - w_p, 2)

            action = None
            pct_str = ""
            if q_prev <= 0 and q_curr > 0:
                action = "新增"
                pct_str = "建仓"
            elif q_prev > 0 and q_curr <= 0:
                action = "退出"
                pct_str = "清仓"
            else:
                pct = (q_curr - q_prev) / q_prev * 100.0
                if pct >= PCF_ACTIVE_CHANGE_PCT:
                    action = "增持"
                    pct_str = f"+{pct:.1f}%"
                elif pct <= -PCF_ACTIVE_CHANGE_PCT:
                    action = "减持"
                    pct_str = f"{pct:.1f}%"

            if action:
                change_counts[action] += 1
                changes.append(
                    {
                        "fund_code": fc,
                        "fund_name": fname,
                        "stock_code": sc,
                        "stock_name": stock_names.get(sc, sc),
                        "industry": ind_map.get(sc, ("其他", "其他"))[1],
                        "action": action,
                        "pct_label": pct_str,
                        "delta_shares_wan": round((est_curr - est_prev) / 1e4, 2),
                        "prev_shares_wan": round(est_prev / 1e4, 2),
                        "curr_shares_wan": round(est_curr / 1e4, 2),
                        "weight_delta_pp": w_diff,
                    }
                )
    changes.sort(key=lambda x: abs(x["weight_delta_pp"]), reverse=True)

    # 3. Consensus Holdings (all funds on curr_date; dual-factor attribution over paired_funds!)
    all_stocks = set()
    for fc in all_funds_curr:
        all_stocks |= set(fund_w_curr.get(fc, {}).keys())
    for fc in paired_funds:
        all_stocks |= set(fund_w_prev.get(fc, {}).keys())

    # Pre-compute paired ranks for rank_delta
    prev_avg_by_stock = {}
    if n_funds_paired > 0:
        for sc in all_stocks:
            prev_avg_by_stock[sc] = sum(fund_w_prev.get(fc, {}).get(sc, 0.0) for fc in paired_funds) / n_funds_paired
    prev_rank = {
        sc: idx + 1
        for idx, (sc, _) in enumerate(sorted(prev_avg_by_stock.items(), key=lambda x: x[1], reverse=True))
    }

    consensus = []
    for sc in all_stocks:
        # Cross-sectional across ALL curr funds
        w_list = [(fc, fund_w_curr.get(fc, {}).get(sc, 0.0)) for fc in all_funds_curr]
        pos_holders = [(fc, w) for fc, w in w_list if w > 0]
        sum_w = sum(w for _, w in pos_holders)
        avg_w = sum_w / n_funds_curr
        if avg_w <= 0.001 and n_funds_paired == 0:
            continue
        med_holder_w = float(np.median([w for _, w in pos_holders])) if pos_holders else 0.0
        holders_curr = len(pos_holders)
        max_fc, max_w = max(pos_holders, key=lambda x: x[1]) if pos_holders else ("", 0.0)
        max_share_of_total = (max_w / sum_w) if sum_w > 0 else 0.0

        # Total estimated shares across all curr funds
        tot_est_shares = sum(
            float(curr_comps.get(fc, {}).get(sc, {}).get("est_total_shares", 0.0))
            for fc in all_funds_curr
        )

        # Dual-factor attribution across paired_funds (apples-to-apples!)
        if n_funds_paired > 0:
            w_c_p = sum(fund_w_curr.get(fc, {}).get(sc, 0.0) for fc in paired_funds) / n_funds_paired
            w_p_p = sum(fund_w_prev.get(fc, {}).get(sc, 0.0) for fc in paired_funds) / n_funds_paired
            w_m_p = sum(fund_w_mid.get(fc, {}).get(sc, 0.0) for fc in paired_funds) / n_funds_paired
            delta_w = round(w_c_p - w_p_p, 2)
            rebal_pp = round(w_m_p - w_p_p, 2)
            price_pp = round(w_c_p - w_m_p, 2)
            holders_prev_paired = sum(1 for fc in paired_funds if fund_w_prev.get(fc, {}).get(sc, 0.0) > 0)
            holders_curr_paired = sum(1 for fc in paired_funds if fund_w_curr.get(fc, {}).get(sc, 0.0) > 0)
            holders_delta = holders_curr_paired - holders_prev_paired
        else:
            delta_w = None
            rebal_pp = None
            price_pp = None
            holders_delta = 0

        # Anti-distortion concentration audit!
        dominance_flag = ""
        if holders_curr > 0:
            if holders_curr <= 2:
                dominance_flag = "单基主导"
            elif max_share_of_total >= 0.55:
                dominance_flag = "高集中度"

        consensus.append(
            {
                "stock_code": sc,
                "stock_name": stock_names.get(sc, sc),
                "industry": ind_map.get(sc, ("其他", "其他"))[1],
                "avg_weight": round(avg_w, 2),
                "median_holder_weight": round(med_holder_w, 2),
                "tot_shares_wan": round(tot_est_shares / 1e4, 2),
                "holders_curr": holders_curr,
                "holders_delta": holders_delta,
                "delta_w": delta_w,
                "rebal_pp": rebal_pp,
                "price_pp": price_pp,
                "max_fund_code": max_fc,
                "max_fund_name": curr_hdrs.get(max_fc, {}).get("fund_name", max_fc),
                "max_fund_weight": round(max_w, 2),
                "max_fund_share_pct": round(max_share_of_total * 100.0, 1),
                "dominance_flag": dominance_flag,
            }
        )

    consensus.sort(key=lambda x: x["avg_weight"], reverse=True)
    for idx, item in enumerate(consensus):
        item["rank"] = idx + 1
        if n_funds_paired > 0 and item["stock_code"] in prev_rank:
            item["rank_delta"] = prev_rank[item["stock_code"]] - (idx + 1)
        else:
            item["rank_delta"] = None

    # 4. Industry Aggregation (L2 refined) + Dual-Factor + Divergence Flag!
    ind_curr: Dict[str, float] = {}
    ind_c_p: Dict[str, float] = {}
    ind_p_p: Dict[str, float] = {}
    ind_m_p: Dict[str, float] = {}

    for fc in all_funds_curr:
        for sc, w in fund_w_curr.get(fc, {}).items():
            ind = ind_map.get(sc, ("其他", "其他"))[1]
            ind_curr[ind] = ind_curr.get(ind, 0.0) + w / n_funds_curr

    if n_funds_paired > 0:
        for fc in paired_funds:
            for sc, w in fund_w_curr.get(fc, {}).items():
                ind = ind_map.get(sc, ("其他", "其他"))[1]
                ind_c_p[ind] = ind_c_p.get(ind, 0.0) + w / n_funds_paired
            for sc, w in fund_w_prev.get(fc, {}).items():
                ind = ind_map.get(sc, ("其他", "其他"))[1]
                ind_p_p[ind] = ind_p_p.get(ind, 0.0) + w / n_funds_paired
            for sc, w in fund_w_mid.get(fc, {}).items():
                ind = ind_map.get(sc, ("其他", "其他"))[1]
                ind_m_p[ind] = ind_m_p.get(ind, 0.0) + w / n_funds_paired

    prev_ind_rank = {
        ind: idx + 1
        for idx, (ind, _) in enumerate(sorted(ind_p_p.items(), key=lambda x: x[1], reverse=True))
    }

    industries = []
    for ind, avg_w in sorted(ind_curr.items(), key=lambda x: x[1], reverse=True):
        if n_funds_paired > 0:
            dw = round(ind_c_p.get(ind, 0.0) - ind_p_p.get(ind, 0.0), 2)
            rb = round(ind_m_p.get(ind, 0.0) - ind_p_p.get(ind, 0.0), 2)
            pr = round(ind_c_p.get(ind, 0.0) - ind_m_p.get(ind, 0.0), 2)
            # Flag divergence when total weight moves opposite to active rebalance!
            div_flag = ""
            if dw <= -0.10 and rb >= 0.08:
                div_flag = "市值拖累·逆势加仓"
            elif dw >= 0.10 and rb <= -0.08:
                div_flag = "涨价虚增·暗中减仓"
        else:
            dw = rb = pr = None
            div_flag = ""
        industries.append(
            {
                "industry": ind,
                "avg_weight": round(avg_w, 2),
                "delta_w": dw,
                "rebal_pp": rb,
                "price_pp": pr,
                "divergence_flag": div_flag,
            }
        )
    for idx, item in enumerate(industries):
        item["rank"] = idx + 1
        if n_funds_paired > 0 and item["industry"] in prev_ind_rank:
            item["rank_delta"] = prev_ind_rank[item["industry"]] - (idx + 1)
        else:
            item["rank_delta"] = None

    return {
        "ok": True,
        "curr_date": curr_date,
        "prev_date": prev_date,
        "avail_dates": avail_dates,
        "funds_curr_count": len(all_funds_curr),
        "funds_paired_count": n_funds_paired,
        "pairing_note": (
            f"当前快照覆盖 {len(all_funds_curr)}/18 只主动ETF；其中 {n_funds_paired} 只具备 {prev_date}→{curr_date} 连续PCF对比"
            + ("（沪市9只仅披露当日PCF，次日自动落盘后即全量18只连续对比）" if n_funds_paired < len(all_funds_curr) else "")
        ),
        "change_counts": {**change_counts, "全部变动": sum(change_counts.values())},
        "changes": changes[:150],
        "industries": industries[:20],
        "consensus": consensus[:40],
        "funds": [
            {
                "code": fc,
                "name": curr_hdrs[fc]["fund_name"],
                "ex": curr_hdrs[fc]["ex"],
                "nav": round(float(curr_hdrs[fc]["nav"] or 0.0), 4),
                "total_shares_yi": round(float(curr_hdrs[fc]["total_shares"] or 0.0) / 1e8, 2),
                "record_num": int(curr_hdrs[fc]["record_num"] or 0),
                "has_prev": fc in prev_hdrs,
            }
            for fc in all_funds_curr
        ],
    }
