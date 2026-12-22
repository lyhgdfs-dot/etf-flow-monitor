"""Command-line interface for ETF Flow & 18 Active ETF PCF Monitor."""

import argparse
import json
from datetime import datetime

from etf_flow_engine import (
    backfill_daily_shares,
    build_20d_intraday_baseline,
    get_daily_flow_summary,
    get_intraday_dashboard_data,
    sample_intraday_once,
)
from pcf_tracker_engine import analyze_pcf, fetch_all_active_pcf, sync_sw_industry_cache
from export_mobile_html import export_html
from server import run_server
from storage import init_db


def cmd_init(args):
    init_db()
    print("[1/4] 同步申万行业分类缓存...")
    n_ind = sync_sw_industry_cache()
    print(f"      已缓存 {n_ind} 只A股行业映射")

    print("[2/4] 构建 36 只宽基 ETF 近 20 日同时段(15m)成交基准...")
    b = build_20d_intraday_baseline()
    print(f"      基准构建完成: {b['ok']}/36 只成功, 错误={len(b['errors'])}")

    print(f"[3/4] 回溯近 {args.days} 个交易日沪深官方日终份额与净申赎...")
    d = backfill_daily_shares(days=args.days)
    print(f"      日终份额完成: {d}")

    print("[4/4] 采集盘中快照 + 同步 18 罗汉主动 ETF 官方每日 PCF...")
    snap = sample_intraday_once()
    pcf = fetch_all_active_pcf(backfill_szse_days=args.szse_days)
    print(f"      盘中快照: {snap['trade_date']} {snap['ts']} | 全池结论={snap['pool']['signal']} | 量比={snap['pool']['vol_ratio']}x | 加权折溢价={snap['pool']['w_prem_pct']}%")
    print(f"      18罗汉PCF: 共入库 {pcf['snapshots_saved']} 条快照, 覆盖 {pcf['funds_latest_count']}/18 只, 日期={pcf['dates']}, 错误={pcf['errors']}")


def cmd_daily_sync(args):
    """增量同步（适配 GitHub Actions / 每日定时任务），容错执行并同步导出 docs/index.html。"""
    from storage import get_conn

    init_db()
    conn = get_conn()
    ind_cnt = conn.execute("SELECT COUNT(*) FROM stock_industry").fetchone()[0]
    conn.close()
    if ind_cnt < 1000:
        print("[1/5] 行业缓存为空，正在同步申万行业分类...")
        try:
            print(f"      已缓存 {sync_sw_industry_cache()} 只A股行业映射")
        except Exception as e:
            print(f"      [WARN] 行业同步跳过: {e}")
    else:
        print(f"[1/5] 行业缓存已有 {ind_cnt} 条，跳过全量同步")

    print("[2/5] 刷新 36 只宽基 ETF 近 20 日同时段成交基准...")
    try:
        b = build_20d_intraday_baseline()
        print(f"      基准完成: {b['ok']}/36, 错误={len(b['errors'])}")
    except Exception as e:
        print(f"      [WARN] 基准刷新跳过: {e}")

    print(f"[3/5] 增量拉取近 {args.days} 个交易日沪深官方日终份额...")
    try:
        d = backfill_daily_shares(days=args.days)
        print(f"      日终份额完成: {d}")
    except Exception as e:
        print(f"      [WARN] 日终份额同步跳过: {e}")

    print("[4/5] 采集实时快照 + 同步 18 罗汉主动 ETF 官方 PCF...")
    try:
        snap = sample_intraday_once()
        print(f"      快照: {snap['trade_date']} {snap['ts']} | {snap['pool']['signal']} | 量比={snap['pool']['vol_ratio']}x")
    except Exception as e:
        print(f"      [WARN] 快照采样跳过: {e}")
    try:
        pcf = fetch_all_active_pcf(backfill_szse_days=args.szse_days)
        print(f"      PCF: 入库 {pcf['snapshots_saved']} 条, 覆盖 {pcf['funds_latest_count']}/18, 日期={pcf['dates']}")
    except Exception as e:
        print(f"      [WARN] PCF 同步跳过: {e}")

    print("[5/5] 滚动清理过期缓存、刷盘 SQLite 并导出 dist/ 与 docs/index.html...")
    from storage import prune_old_data

    pruned = prune_old_data()
    if pruned["total_deleted"] > 0:
        print(f"      已滚动清理 {pruned['total_deleted']} 条过期记录并压缩数据库: {pruned['by_table']}")
    p1 = export_html(None)
    p2 = export_html("docs/index.html")
    print(f"      已导出: {p1}")
    print(f"      已导出: {p2}")


def cmd_sample(args):
    res = sample_intraday_once()
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    p = res["pool"]
    cal = p.get("calibration", {})
    print(f"[{res['trade_date']} {res['ts']} · {res['market_status']}]")
    print(f"全池结论: {p['signal']} | 量比: {p['vol_ratio']}x | 加权折溢价: {p['w_prem_pct']}% ({p['w_prem_bp']:+.1f}bp) | 成交: {p['amt_yi']}亿 (超额 {p['excess_yi']:+.1f}亿) | 主动买: {p['active_buy_pct']}%")
    if cal.get("n"):
        print(f"历史校准: N={cal['n']} | 日终增加概率={cal['inc_prob_pct']}% | 中位数={cal['median_yi']:+.1f}亿 | IQR={cal['q25_yi']:+.1f}~{cal['q75_yi']:+.1f}亿 | 置信度={cal['confidence']}")
    print("Top 8 超额成交宽基:")
    for it in res["items"][:8]:
        print(f"  {it['code']} {it['name']:<14} 现价={it['last']:.3f} IOPV={it['iopv']:.4f} 溢价={it['prem_bp']:+6.1f}bp 量比={it['vol_ratio']:.2f}x 超额={it['excess_yi']:+6.2f}亿 主买={it['active_buy_pct']:4.1f}% -> {it['signal']}")


def cmd_pcf(args):
    if args.sync:
        sync_res = fetch_all_active_pcf(backfill_szse_days=args.szse_days)
        print(f"PCF 同步完成: {sync_res['snapshots_saved']} 快照, {sync_res['funds_latest_count']}/18 只, 日期={sync_res['dates']}")
    res = analyze_pcf(curr_date=args.curr, prev_date=args.prev)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    if not res.get("ok"):
        print(res.get("message"))
        return
    print(f"=== 18 罗汉主动 ETF PCF 报告 ({res['prev_date']} -> {res['curr_date']}) ===")
    print(res["pairing_note"])
    print("变动统计:", res["change_counts"])
    print("\n--- 细分行业 TOP10 ---")
    for ind in res["industries"][:10]:
        dw = f"{ind['delta_w']:+.2f}pp (调仓{ind['rebal_pp']:+.2f} / 股价{ind['price_pp']:+.2f})" if ind["delta_w"] is not None else "首日基线"
        flag = f" [{ind['divergence_flag']}]" if ind["divergence_flag"] else ""
        print(f"  #{ind['rank']:02d} {ind['industry']:<10} 均权={ind['avg_weight']:5.2f}%  {dw}{flag}")
    print("\n--- 集体共识持仓 TOP15 (含单基主导防扭曲审计) ---")
    for st in res["consensus"][:15]:
        dw = f"{st['delta_w']:+.2f}pp (调仓{st['rebal_pp']:+.2f}/股价{st['price_pp']:+.2f})" if st["delta_w"] is not None else "-"
        flag = f" ⚠️{st['dominance_flag']}(最大单基:{st['max_fund_name']} {st['max_fund_weight']}%)" if st["dominance_flag"] else ""
        print(f"  #{st['rank']:02d} {st['stock_code']} {st['stock_name']:<6} [{st['industry']:<6}] 均权={st['avg_weight']:4.2f}% 中位={st['median_holder_weight']:4.2f}% 基金={st['holders_curr']:2d}只({st['holders_delta']:+d}) {dw}{flag}")


def cmd_report(args):
    intra = get_intraday_dashboard_data()
    daily = get_daily_flow_summary()
    pcf = analyze_pcf()
    lines = [
        f"# 宽基 ETF 申赎监测 & 18 罗汉主动 ETF PCF 日报（{datetime.now().strftime('%Y-%m-%d %H:%M')}）",
        "",
        "> 口径声明：本报告仅作数据统计与结构观察，不构成任何仓位、买点或买卖建议。",
        "",
        "## 一、宽基 ETF 盘中申赎压力监测",
        f"- 采样时间：`{intra['trade_date']} {intra['ts']}`（{intra['market_status']}）",
        f"- 全池结论：**{intra['pool']['signal']}** | 同时段量比 `{intra['pool']['vol_ratio']}x` | 成交加权折溢价 `{intra['pool']['w_prem_pct']}%` (`{intra['pool']['w_prem_bp']:+.1f}bp`) | 池内成交 `{intra['pool']['amt_yi']}亿`（超额 `{intra['pool']['excess_yi']:+.1f}亿`） | 主动买 `{intra['pool']['active_buy_pct']}%`",
    ]
    cal = intra["pool"].get("calibration", {})
    if cal.get("n"):
        lines.append(
            f"- 历史校准（实测回溯）：同类日 `N={cal['n']}`，日终份额增加概率 `{cal['inc_prob_pct']}%`，中位数 `{cal['median_yi']:+.1f}亿`，四分位 `{cal['q25_yi']:+.1f}~{cal['q75_yi']:+.1f}亿`，置信度：**{cal['confidence']}**（{cal['note']}）"
        )
    if daily.get("ok"):
        k = daily["kpi"]
        lines += [
            "",
            f"## 二、沪深交易所官方日终真实份额（截至 {daily['latest_date']}）",
            f"- 当日真实净申赎：**{k['d1_yi']:+.2f} 亿** | 5日累计：`{k['d5_yi']:+.2f} 亿` | 20日累计：`{k['d20_yi']:+.2f} 亿` | 60日累计：`{k['d60_yi']:+.2f} 亿`",
            f"- 同步净申购：`{k['sync_in']}/{k['sync_total']}`（净赎回 `{k['sync_out']}`，同步率 `{k['sync_rate_pct']}%`）",
        ]
    if pcf.get("ok"):
        lines += [
            "",
            f"## 三、18 罗汉主动 ETF PCF 透视（{pcf['prev_date']} → {pcf['curr_date']}）",
            f"- {pcf['pairing_note']}",
            f"- 主动调仓统计（±5% 阈值）：增持 `{pcf['change_counts']['增持']}` / 减持 `{pcf['change_counts']['减持']}` / 新增 `{pcf['change_counts']['新增']}` / 退出 `{pcf['change_counts']['退出']}`",
            "",
            "### 细分行业 TOP10（含调仓/股价双因子拆解）",
            "| 排名 | 细分行业 | 平均权重 | 总变化 | 调仓贡献 | 股价贡献 | 背离提示 |",
            "|---:|---|---:|---:|---:|---:|---|",
        ]
        for ind in pcf["industries"][:10]:
            dw = f"{ind['delta_w']:+.2f}pp" if ind["delta_w"] is not None else "-"
            rb = f"{ind['rebal_pp']:+.2f}pp" if ind["rebal_pp"] is not None else "-"
            pr = f"{ind['price_pp']:+.2f}pp" if ind["price_pp"] is not None else "-"
            lines.append(f"| {ind['rank']} | {ind['industry']} | {ind['avg_weight']:.2f}% | {dw} | {rb} | {pr} | {ind['divergence_flag'] or '-'} |")
        lines += [
            "",
            "### 集体共识持仓 TOP15（含单基主导防扭曲审计）",
            "| # | 代码 | 名称 | 行业 | 均权 | 持仓中位 | 基金数 | 总变化 | 调仓/股价 | 集中度审计 |",
            "|---:|---|---|---|---:|---:|---:|---:|---|---|",
        ]
        for st in pcf["consensus"][:15]:
            dw = f"{st['delta_w']:+.2f}pp" if st["delta_w"] is not None else "-"
            rp = f"{st['rebal_pp']:+.2f}/{st['price_pp']:+.2f}" if st["rebal_pp"] is not None else "-"
            audit = f"⚠️{st['dominance_flag']} ({st['max_fund_name']} {st['max_fund_weight']}%)" if st["dominance_flag"] else f"正常 (最大{st['max_fund_weight']}%)"
            lines.append(f"| {st['rank']} | {st['stock_code']} | {st['stock_name']} | {st['industry']} | {st['avg_weight']:.2f}% | {st['median_holder_weight']:.2f}% | {st['holders_curr']}只({st['holders_delta']:+d}) | {dw} | {rp} | {audit} |")

    md = "\n".join(lines)
    if args.out:
        with open(args.out, "w") as f:
            f.write(md)
        print(f"Markdown report written to {args.out}")
    else:
        print(md)


def main():
    p = argparse.ArgumentParser(description="ETF Flow & 18 Active ETF PCF Monitor CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="全量初始化（申万行业+20日分时基准+60日官方份额+盘中快照+18罗汉PCF）")
    p_init.add_argument("--days", type=int, default=65)
    p_init.add_argument("--szse-days", type=int, default=4)
    p_init.set_defaults(func=cmd_init)

    p_samp = sub.add_parser("sample", help="采集一次 36 只宽基 ETF 实时 IOPV/量比快照")
    p_samp.add_argument("--json", action="store_true")
    p_samp.set_defaults(func=cmd_sample)

    p_sync = sub.add_parser("daily-sync", help="增量同步最新官方份额/PCF并导出 dist 与 docs/index.html")
    p_sync.add_argument("--days", type=int, default=5)
    p_sync.add_argument("--szse-days", type=int, default=3)
    p_sync.set_defaults(func=cmd_daily_sync)

    p_pcf = sub.add_parser("pcf", help="同步并分析 18 罗汉主动 ETF 每日 PCF")
    p_pcf.add_argument("--sync", action="store_true", help="先从交易所拉取最新 PCF")
    p_pcf.add_argument("--szse-days", type=int, default=4)
    p_pcf.add_argument("--curr", default=None)
    p_pcf.add_argument("--prev", default=None)
    p_pcf.add_argument("--json", action="store_true")
    p_pcf.set_defaults(func=cmd_pcf)

    p_rep = sub.add_parser("report", help="导出综合 Markdown 复盘日报")
    p_rep.add_argument("--out", default=None)
    p_rep.set_defaults(func=cmd_report)

    p_exp = sub.add_parser("export-html", help="导出微信手机端自适应单文件离线看板 HTML")
    p_exp.add_argument("--out", default=None)
    p_exp.set_defaults(func=lambda a: print(f"已导出单文件看板: {export_html(a.out)}"))

    p_srv = sub.add_parser("serve", help="启动本地交互式 Web 看板")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--no-poll", action="store_true")
    p_srv.set_defaults(func=lambda a: run_server(a.host, a.port, not a.no_poll))

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
