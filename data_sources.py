"""Verified free official & public data fetchers (zero API keys required).

Data channels verified live on 2026-12-02:
1. Tencent qt.gtimg.cn: real-time Last, IOPV (idx 78), Prem% (idx 77), Total Shares (idx 76),
   Outer/Inner Volume (idx 7/8), Turnover (idx 57).
2. Tencent ifzq m15 (320 bars = 20 trading days) & daily klines.
3. SSE official API: daily ETF scale (COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L) &
   active ETF PCF JSON (COMMON_SSE_CP_JJLB_ETFJJGK_GGSGSHQD_JBXX_C / COMPONENT_C).
4. SZSE official API: daily ETF scale (ak.fund_scale_daily_szse) &
   active ETF historical/daily PCF XML (reportdocs.static.szse.cn/files/text/ETFDown/pcf_{code}_{date}.xml).
5. Shenwan 2021 industry mapping via ak.stock_industry_clf_hist_sw + ak.sw_index_first_info.
"""

import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import akshare as ak
import requests

from config import SW_L2_REFINE

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
SSE_HEADERS = {"User-Agent": UA, "Referer": "https://www.sse.com.cn/"}
SZSE_HEADERS = {"User-Agent": UA, "Referer": "https://www.szse.cn/"}
COMMON_HEADERS = {"User-Agent": UA}


def _safe_float(v, default=0.0) -> float:
    if v is None:
        return default
    s = str(v).strip().replace(",", "").replace("￥", "").replace("%", "")
    if not s or s == "-":
        return default
    try:
        return float(s)
    except ValueError:
        return default


def stock_prefix(code: str) -> str:
    c = str(code).strip()
    if c.startswith(("6", "5", "9")):
        return "sh" + c
    if c.startswith(("0", "1", "2", "3")):
        return "sz" + c
    if c.startswith(("4", "8")):
        return "bj" + c
    return "sh" + c


def fetch_tencent_quotes(codes: List[str], batch_size: int = 50) -> Dict[str, dict]:
    """Fetch real-time quotes including IOPV, total shares, and outer/inner volume."""
    out: Dict[str, dict] = {}
    prefixed = [stock_prefix(c) for c in codes]
    for i in range(0, len(prefixed), batch_size):
        chunk = prefixed[i : i + batch_size]
        url = "https://qt.gtimg.cn/q=" + ",".join(chunk)
        r = requests.get(url, headers=COMMON_HEADERS, timeout=12)
        r.raise_for_status()
        for line in r.text.strip().splitlines():
            m = re.match(r'^v_([a-z]{2}\d{6})="(.*)";?$', line.strip())
            if not m:
                continue
            parts = m.group(2).split("~")
            if len(parts) < 40:
                continue
            code = parts[2]
            last = _safe_float(parts[3])
            pre_close = _safe_float(parts[4])
            open_px = _safe_float(parts[5])
            vol = _safe_float(parts[6])          # 手
            buy_vol = _safe_float(parts[7])      # 外盘（主动买）
            sell_vol = _safe_float(parts[8])     # 内盘（主动卖）
            ts_raw = parts[30] if len(parts) > 30 else ""
            amt_wan = _safe_float(parts[57]) if len(parts) > 57 and parts[57] else _safe_float(parts[37])
            shares = _safe_float(parts[76]) if len(parts) > 76 else 0.0
            prem_pct = _safe_float(parts[77]) if len(parts) > 77 else 0.0
            iopv = _safe_float(parts[78]) if len(parts) > 78 else 0.0
            active_buy_pct = (buy_vol / (buy_vol + sell_vol) * 100.0) if (buy_vol + sell_vol) > 0 else 50.0
            out[code] = {
                "code": code,
                "name": parts[1],
                "last": last,
                "pre_close": pre_close,
                "open": open_px,
                "vol": vol,
                "buy_vol": buy_vol,
                "sell_vol": sell_vol,
                "active_buy_pct": round(active_buy_pct, 2),
                "amt_yuan": amt_wan * 10000.0,
                "shares": shares,
                "iopv": iopv,
                "prem_pct": prem_pct,
                "ts_raw": ts_raw,
            }
    return out


def fetch_tencent_m15(code: str, ex: str, bars: int = 320) -> List[Tuple[str, str, float, float]]:
    """Return list of (YYYYMMDD, HHMM, close, amt_yuan_est) from 15-min klines (320 bars = 20 trading days)."""
    sym = f"{ex}{code}"
    r = requests.get(
        "https://ifzq.gtimg.cn/appstock/app/kline/mkline",
        params={"param": f"{sym},m15,,{bars}"},
        headers=COMMON_HEADERS,
        timeout=12,
    )
    r.raise_for_status()
    data = r.json().get("data", {}).get(sym, {}).get("m15", [])
    rows = []
    for row in data:
        # Format: ['202611050945', open, close, high, low, vol_hands, {}, amt_wan?]
        ts = str(row[0])
        if len(ts) < 12:
            continue
        day, hhmm = ts[:8], ts[8:12]
        close_px = _safe_float(row[2])
        vol_hands = _safe_float(row[5])
        # Tencent m15 bar[7] is turnover ratio or amount depending on instrument; safest universal estimate is vol_hands * 100 * vwap_est
        high_px = _safe_float(row[3], close_px)
        low_px = _safe_float(row[4], close_px)
        open_px = _safe_float(row[1], close_px)
        mid_px = (open_px + high_px + low_px + close_px) / 4.0
        amt_yuan = vol_hands * 100.0 * mid_px
        rows.append((day, hhmm, close_px, amt_yuan))
    return rows


def fetch_tencent_daily(code: str, ex: str, days: int = 90) -> Dict[str, dict]:
    """Fetch daily OHLCV for an ETF or stock from Tencent."""
    sym = f"{ex}{code}"
    r = requests.get(
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
        params={"param": f"{sym},day,,,{days},qfq"},
        headers=COMMON_HEADERS,
        timeout=12,
    )
    r.raise_for_status()
    jd = r.json().get("data", {}).get(sym, {})
    bars = jd.get("qfqday") or jd.get("day") or []
    res = {}
    prev_close = None
    for b in bars:
        dt = str(b[0])
        op, cl, hi, lo, vol_hands = (
            _safe_float(b[1]),
            _safe_float(b[2]),
            _safe_float(b[3]),
            _safe_float(b[4]),
            _safe_float(b[5]),
        )
        mid = (op + cl + hi + lo) / 4.0
        amt_yi = vol_hands * 100.0 * mid / 1e8
        ret_pct = ((cl - prev_close) / prev_close * 100.0) if prev_close and prev_close > 0 else 0.0
        intraday_pos = ((cl - lo) / (hi - lo)) if hi > lo else 0.5
        res[dt] = {
            "open": op,
            "close": cl,
            "high": hi,
            "low": lo,
            "vol_hands": vol_hands,
            "amount_yi": round(amt_yi, 4),
            "ret_pct": round(ret_pct, 3),
            "intraday_pos": round(intraday_pos, 4),
        }
        prev_close = cl
    return res


def fetch_sse_daily_shares_with_names(trade_date: str) -> Dict[str, Tuple[str, float]]:
    """Fetch SSE daily ETF (name, total_shares_units) for YYYY-MM-DD."""
    r = requests.get(
        "https://query.sse.com.cn/commonQuery.do",
        params={
            "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
            "STAT_DATE": trade_date,
            "pageHelp.pageSize": 2000,
            "pageHelp.pageNo": 1,
        },
        headers=SSE_HEADERS,
        timeout=15,
    )
    r.raise_for_status()
    rows = r.json().get("result", []) or []
    out = {}
    for row in rows:
        code = str(row.get("SEC_CODE", "")).strip()
        name = str(row.get("SEC_NAME", "")).strip()
        tot_wan = _safe_float(row.get("TOT_VOL"))
        if code and tot_wan > 0:
            out[code] = (name, tot_wan * 10000.0)
    return out


def fetch_sse_daily_shares(trade_date: str) -> Dict[str, float]:
    """Fetch SSE daily ETF total shares (in raw units = 份) for YYYY-MM-DD."""
    return {c: sh for c, (_nm, sh) in fetch_sse_daily_shares_with_names(trade_date).items()}


def fetch_szse_daily_shares_range_with_names(start_yyyymmdd: str, end_yyyymmdd: str) -> Dict[str, Dict[str, Tuple[str, float]]]:
    """Fetch SZSE daily ETF (name, shares) for a date range via official ak.fund_scale_daily_szse (with retries)."""
    last_err = None
    df = None
    for attempt in range(3):
        try:
            df = ak.fund_scale_daily_szse(start_date=start_yyyymmdd, end_date=end_yyyymmdd, symbol="ETF")
            last_err = None
            break
        except Exception as e:
            last_err = e
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    if last_err is not None:
        raise last_err
    out: Dict[str, Dict[str, Tuple[str, float]]] = {}
    if df is None or df.empty:
        return out
    for _, row in df.iterrows():
        dt = str(row["日期"]).strip()
        if len(dt) == 8 and "-" not in dt:
            dt = f"{dt[:4]}-{dt[4:6]}-{dt[6:8]}"
        code = str(row["基金代码"]).strip().zfill(6)
        name = str(row["基金简称"]).strip()
        val = _safe_float(row["基金份额"])
        out.setdefault(dt, {})[code] = (name, val)
    return out


def fetch_szse_daily_shares_range(start_yyyymmdd: str, end_yyyymmdd: str) -> Dict[str, Dict[str, float]]:
    """Fetch SZSE daily ETF shares for a date range via official ak.fund_scale_daily_szse."""
    raw = fetch_szse_daily_shares_range_with_names(start_yyyymmdd, end_yyyymmdd)
    return {dt: {c: sh for c, (_nm, sh) in cmap.items()} for dt, cmap in raw.items()}


def fetch_sse_pcf(fund_code: str) -> Optional[dict]:
    """Fetch latest official SSE PCF header & component list via SSE commonQuery JSON API."""
    r1 = requests.get(
        "https://query.sse.com.cn/commonQuery.do",
        params={"sqlId": "COMMON_SSE_CP_JJLB_ETFJJGK_GGSGSHQD_JBXX_C", "FUNDID2": fund_code},
        headers=SSE_HEADERS,
        timeout=15,
    )
    r1.raise_for_status()
    res1 = r1.json().get("result", []) or []
    if not res1:
        return None
    hdr = res1[0]
    td_raw = str(hdr.get("TRADING_DAY", "")).strip()
    trade_date = f"{td_raw[:4]}-{td_raw[4:6]}-{td_raw[6:8]}" if len(td_raw) == 8 else td_raw

    r2 = requests.get(
        "https://query.sse.com.cn/commonQuery.do",
        params={"sqlId": "COMMON_SSE_CP_JJLB_ETFJJGK_GGSGSHQD_COMPONENT_C", "FUNDID2": fund_code},
        headers=SSE_HEADERS,
        timeout=15,
    )
    r2.raise_for_status()
    comps_raw = r2.json().get("result", []) or []
    components = []
    for c in comps_raw:
        scode = str(c.get("INSTRUMENT_ID", "")).strip()
        if not scode or not scode.isdigit() or len(scode) != 6:
            continue
        qty = _safe_float(c.get("QUANTITY"))
        components.append(
            {
                "stock_code": scode,
                "stock_name": str(c.get("INSTRUMENT_NAME", "")).strip(),
                "qty_per_unit": qty,
                "sub_flag": str(c.get("SUBSTITUTION_FLAG", "")).strip(),
            }
        )
    return {
        "trade_date": trade_date,
        "fund_code": fund_code,
        "fund_name": str(hdr.get("FUND_NAME", "")).strip(),
        "ex": "sh",
        "creation_unit": _safe_float(hdr.get("CREATION_REDEMPTION_UNIT")),
        "nav": _safe_float(hdr.get("NAV")),
        "est_cash": _safe_float(hdr.get("ESTIMATED_CASH_COMPONENT")),
        "record_num": int(_safe_float(hdr.get("RECORD_NUM"), len(components))),
        "components": components,
    }


def fetch_szse_pcf(fund_code: str, yyyymmdd: str) -> Optional[dict]:
    """Fetch official SZSE PCF XML for a specific fund_code and date (YYYYMMDD)."""
    url = f"https://reportdocs.static.szse.cn/files/text/ETFDown/pcf_{fund_code}_{yyyymmdd}.xml"
    r = requests.get(url, headers=SZSE_HEADERS, timeout=15)
    if r.status_code != 200:
        return None
    root = ET.fromstring(r.content)
    # Handle default XML namespace
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    def find_text(node, tag, default=""):
        el = node.find(f"{ns}{tag}")
        return el.text.strip() if el is not None and el.text else default

    td_raw = find_text(root, "TradingDay", yyyymmdd)
    trade_date = f"{td_raw[:4]}-{td_raw[4:6]}-{td_raw[6:8]}" if len(td_raw) == 8 else td_raw
    components = []
    comp_container = root.find(f"{ns}Components")
    if comp_container is not None:
        for comp in comp_container.findall(f"{ns}Component"):
            scode = find_text(comp, "UnderlyingSecurityID")
            if not scode or not scode.isdigit() or len(scode) != 6:
                continue
            components.append(
                {
                    "stock_code": scode,
                    "stock_name": find_text(comp, "UnderlyingSymbol"),
                    "qty_per_unit": _safe_float(find_text(comp, "ComponentShare")),
                    "sub_flag": find_text(comp, "SubstituteFlag"),
                }
            )
    return {
        "trade_date": trade_date,
        "fund_code": fund_code,
        "fund_name": find_text(root, "Symbol"),
        "ex": "sz",
        "creation_unit": _safe_float(find_text(root, "CreationRedemptionUnit")),
        "nav": _safe_float(find_text(root, "NAV")),
        "est_cash": _safe_float(find_text(root, "EstimateCashComponent")),
        "record_num": int(_safe_float(find_text(root, "RecordNum"), len(components))),
        "components": components,
    }


def fetch_sw_industry_map() -> Dict[str, Tuple[str, str, str]]:
    """Build stock_code -> (sw_code, industry_l1, industry_l2) map using verified Shenwan sources."""
    # 1. Get L1 official names & constituents (31 L1 industries)
    l1_by_stock: Dict[str, str] = {}
    try:
        df_l1 = ak.sw_index_first_info()
        pairs = [(str(r["行业代码"]).split(".")[0], str(r["行业名称"]).strip()) for _, r in df_l1.iterrows()]

        def _load_l1(sym_name):
            sym, nm = sym_name
            try:
                cdf = ak.index_component_sw(symbol=sym)
                return [(str(x).strip().zfill(6), nm) for x in cdf["证券代码"].tolist()]
            except Exception:
                return []

        with ThreadPoolExecutor(max_workers=8) as ex:
            for res in ex.map(_load_l1, pairs):
                for sc, nm in res:
                    l1_by_stock[sc] = nm
    except Exception:
        pass

    # 2. Get exact SW 2021 6-digit industry codes for all A-shares
    out: Dict[str, Tuple[str, str, str]] = {}
    try:
        df_sw = ak.stock_industry_clf_hist_sw()
        df_sw = df_sw.sort_values("start_date").drop_duplicates("symbol", keep="last")
        for _, r in df_sw.iterrows():
            sc = str(r["symbol"]).strip().zfill(6)
            sw_code = str(r["industry_code"]).strip()
            l1 = l1_by_stock.get(sc, "其他")
            l2 = SW_L2_REFINE.get(sw_code[:4], l1)
            out[sc] = (sw_code, l1, l2)
    except Exception:
        for sc, l1 in l1_by_stock.items():
            out[sc] = ("", l1, l1)

    # Ensure any stock in L1 not in clf hist is still mapped
    for sc, l1 in l1_by_stock.items():
        if sc not in out:
            out[sc] = ("", l1, l1)
    return out
