"""SQLite persistence layer for ETF Flow & 18 Active ETF PCF Monitor."""

import sqlite3
from pathlib import Path
from typing import Optional
from config import DATA_DIR, DB_PATH


def get_conn(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db(db_path: Optional[Path] = None) -> None:
    conn = get_conn(db_path)
    with conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS daily_shares (
                trade_date TEXT NOT NULL,
                code TEXT NOT NULL,
                name TEXT,
                category TEXT,
                shares REAL,              -- 总份额（份）
                close REAL,               -- 收盘价
                amount_yi REAL,           -- 成交额（亿元）
                delta_shares REAL,        -- 份额变化（份）
                net_flow_yi REAL,         -- 估算日终净申赎（亿元）= delta_shares * close / 1e8
                vol_ratio_20d REAL,       -- 当日成交额 / 近20日均值
                ret_pct REAL,             -- 日涨跌幅 (%)
                intraday_pos REAL,        -- 收盘位置 (close-low)/(high-low) 代理盘中强弱
                PRIMARY KEY (trade_date, code)
            );

            CREATE TABLE IF NOT EXISTS intraday_baseline (
                code TEXT NOT NULL,
                hhmm TEXT NOT NULL,       -- 15分钟刻度如 '0945','1000',...,'1500'
                avg_cum_amt_yuan REAL,    -- 近20日该时刻累计成交额均值（元）
                days_count INTEGER,
                updated_at TEXT,
                PRIMARY KEY (code, hhmm)
            );

            CREATE TABLE IF NOT EXISTS intraday_ticks (
                trade_date TEXT NOT NULL,
                ts TEXT NOT NULL,         -- 'HH:MM:SS'
                code TEXT NOT NULL,
                last REAL,
                iopv REAL,
                prem_bp REAL,             -- 即时折溢价(bp)
                w_prem_bp REAL,           -- 成交加权折溢价(bp)
                cum_amt_yuan REAL,        -- 当日累计成交额（元）
                delta_amt_yuan REAL,      -- 本次采样新增成交额（元）
                buy_vol REAL,
                sell_vol REAL,
                active_buy_pct REAL,
                vol_ratio REAL,
                excess_amt_yi REAL,
                signal TEXT,
                PRIMARY KEY (trade_date, ts, code)
            );

            CREATE TABLE IF NOT EXISTS pcf_header (
                trade_date TEXT NOT NULL,
                fund_code TEXT NOT NULL,
                fund_name TEXT,
                ex TEXT,
                creation_unit REAL,       -- 最小申赎单位份额
                total_shares REAL,        -- 当日/最新基金总份额
                nav REAL,                 -- 单位净值
                est_cash REAL,
                record_num INTEGER,
                fetched_at TEXT,
                PRIMARY KEY (trade_date, fund_code)
            );

            CREATE TABLE IF NOT EXISTS pcf_components (
                trade_date TEXT NOT NULL,
                fund_code TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT,
                qty_per_unit REAL,        -- 每最小申赎单位股数
                sub_flag TEXT,            -- 现金替代标志
                est_total_shares REAL,    -- 还原估算总持股数
                PRIMARY KEY (trade_date, fund_code, stock_code)
            );

            CREATE TABLE IF NOT EXISTS stock_industry (
                stock_code TEXT PRIMARY KEY,
                sw_code TEXT,
                industry_l1 TEXT,
                industry_l2 TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS stock_prices (
                trade_date TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                close REAL,
                pre_close REAL,
                PRIMARY KEY (trade_date, stock_code)
            );

            CREATE TABLE IF NOT EXISTS market_daily_flow (
                trade_date TEXT NOT NULL,
                universe TEXT NOT NULL,      -- 'a_equity' (~1400) or 'broad_all' (~207)
                total_funds INTEGER,
                active_funds INTEGER,        -- 份额有变动只数
                inflow_cnt INTEGER,
                outflow_cnt INTEGER,
                net_flow_yi REAL,            -- 原始官方合计净申赎(亿)
                ex_top1_flow_yi REAL,        -- 剔除单日最大异动单基后净申赎(亿)
                top1_code TEXT,
                top1_name TEXT,
                top1_flow_yi REAL,
                cat_breakdown_json TEXT,     -- 按类别汇总 JSON
                top_inflows_json TEXT,       -- Top15 净申购 JSON
                top_outflows_json TEXT,      -- Top15 净赎回 JSON
                PRIMARY KEY (trade_date, universe)
            );

            CREATE TABLE IF NOT EXISTS market_etf_shares (
                trade_date TEXT NOT NULL,
                code TEXT NOT NULL,
                name TEXT,
                ex TEXT,
                is_broad INTEGER,
                category TEXT,
                shares REAL,                 -- 官方总份额（份，与腾讯 p[76] 逐份一致）
                PRIMARY KEY (trade_date, code)
            );
            """
        )
    conn.close()


def prune_old_data(
    db_path: Optional[Path] = None,
    keep_daily_days: int = 90,
    keep_pcf_days: int = 45,
    keep_tick_days: int = 10,
    keep_share_snap_days: int = 10,
) -> dict:
    """Keep SQLite DB permanently bounded so Git repo & daily sync never bloat."""
    conn = get_conn(db_path)
    rules = [
        ("daily_shares", keep_daily_days),
        ("market_daily_flow", keep_daily_days),
        ("pcf_header", keep_pcf_days),
        ("pcf_components", keep_pcf_days),
        ("stock_prices", keep_pcf_days),
        ("intraday_ticks", keep_tick_days),
        ("market_etf_shares", keep_share_snap_days),
    ]
    deleted = {}
    with conn:
        for table, keep_n in rules:
            cur = conn.execute(
                f"""
                DELETE FROM {table}
                WHERE trade_date NOT IN (
                    SELECT DISTINCT trade_date FROM {table}
                    ORDER BY trade_date DESC LIMIT ?
                )
                """,
                (keep_n,),
            )
            deleted[table] = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    total_deleted = sum(deleted.values())
    if total_deleted > 0:
        conn.execute("VACUUM")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    return {"total_deleted": total_deleted, "by_table": deleted}
