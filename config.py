"""Core universe and unified institutional classification for ETF Flow & Active PCF Monitor.

Pure research & data monitoring tool — strictly no position sizing, target prices,
or automated buy/sell recommendations.
"""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "etf_monitor.db"

# 36 Pure Broad-Base A-Share ETFs for real-time intraday monitoring (removed sector ETF 588200,
# added 上证综指 / 中证2000 / 深证100 / 双创50 / 科创100 / 补齐 A500 & 300 代表产品)
BROAD_ETFS = [
    # 沪深300
    {"code": "510300", "ex": "sh", "name": "沪深300ETF华泰柏瑞", "category": "沪深300"},
    {"code": "510310", "ex": "sh", "name": "沪深300ETF易方达", "category": "沪深300"},
    {"code": "510330", "ex": "sh", "name": "沪深300ETF华夏", "category": "沪深300"},
    {"code": "159919", "ex": "sz", "name": "沪深300ETF嘉实", "category": "沪深300"},
    {"code": "159925", "ex": "sz", "name": "沪深300ETF南方", "category": "沪深300"},
    {"code": "510360", "ex": "sh", "name": "沪深300ETF广发", "category": "沪深300"},
    # 上证50 / 上证180 / 上证综指
    {"code": "510050", "ex": "sh", "name": "上证50ETF华夏", "category": "上证50"},
    {"code": "510710", "ex": "sh", "name": "上证50ETF博时", "category": "上证50"},
    {"code": "510100", "ex": "sh", "name": "上证50ETF易方达", "category": "上证50"},
    {"code": "510180", "ex": "sh", "name": "180ETF华安", "category": "上证综指/180"},
    {"code": "510210", "ex": "sh", "name": "上证综指ETF国泰", "category": "上证综指/180"},
    # 中证500
    {"code": "510500", "ex": "sh", "name": "中证500ETF南方", "category": "中证500"},
    {"code": "512500", "ex": "sh", "name": "中证500ETF华夏", "category": "中证500"},
    {"code": "159922", "ex": "sz", "name": "中证500ETF嘉实", "category": "中证500"},
    {"code": "510510", "ex": "sh", "name": "中证500ETF广发", "category": "中证500"},
    # 中证1000
    {"code": "512100", "ex": "sh", "name": "中证1000ETF南方", "category": "中证1000"},
    {"code": "159845", "ex": "sz", "name": "中证1000ETF华夏", "category": "中证1000"},
    {"code": "560010", "ex": "sh", "name": "中证1000ETF广发", "category": "中证1000"},
    {"code": "159629", "ex": "sz", "name": "中证1000ETF富国", "category": "中证1000"},
    # 中证2000
    {"code": "563300", "ex": "sh", "name": "中证2000ETF华泰柏瑞", "category": "中证2000"},
    # 中证800 / 中证A500
    {"code": "515800", "ex": "sh", "name": "中证800ETF添富", "category": "中证800"},
    {"code": "512050", "ex": "sh", "name": "A500ETF华夏", "category": "中证A500"},
    {"code": "159338", "ex": "sz", "name": "中证A500ETF国泰", "category": "中证A500"},
    {"code": "563360", "ex": "sh", "name": "A500ETF华泰柏瑞", "category": "中证A500"},
    {"code": "159352", "ex": "sz", "name": "A500ETF南方", "category": "中证A500"},
    {"code": "159361", "ex": "sz", "name": "A500ETF易方达", "category": "中证A500"},
    {"code": "159351", "ex": "sz", "name": "A500ETF嘉实", "category": "中证A500"},
    # 创业板 / 创业板50 / 深证100
    {"code": "159915", "ex": "sz", "name": "创业板ETF易方达", "category": "创业板"},
    {"code": "159949", "ex": "sz", "name": "创业板50ETF华安", "category": "创业板"},
    {"code": "159952", "ex": "sz", "name": "创业板ETF广发", "category": "创业板"},
    {"code": "159901", "ex": "sz", "name": "深证100ETF易方达", "category": "深证100"},
    # 科创50 / 科创100 / 双创50
    {"code": "588000", "ex": "sh", "name": "科创50ETF华夏", "category": "科创50"},
    {"code": "588080", "ex": "sh", "name": "科创板50ETF易方达", "category": "科创50"},
    {"code": "588050", "ex": "sh", "name": "科创50ETF工银", "category": "科创50"},
    {"code": "588190", "ex": "sh", "name": "科创100ETF银华", "category": "科创100/双创"},
    {"code": "159781", "ex": "sz", "name": "科创创业ETF易方达", "category": "科创100/双创"},
]

BROAD_ETF_MAP = {e["code"]: e for e in BROAD_ETFS}

# Unified full-market classification rules (aligned with Wind / broker daily ETF flow口径)
NON_A_EQUITY_KW = (
    "债", "短融", "货币", "添益", "日利", "保证金", "黄金", "金ETF", "上海金", "金AU",
    "豆粕", "能源化工", "有色期货",
    "纳指", "纳斯达克", "标普", "道琼斯", "日经", "德国", "法国", "沙特", "亚太", "东南亚",
    "中概", "恒生", "港股", "H股", "香港", "澳", "巴西", "印度", "海外", "全球", "美国", "美元", "跨境", "东证", "摩根日本",
)

BROAD_BASE_KW = (
    "沪深300", "300ETF", "300基金", "上证50", "50ETF", "上证180", "180ETF", "上证指数", "上证综指", "综指ETF",
    "中证500", "500ETF", "500基金", "中证1000", "1000ETF", "1000基金", "中证2000", "2000ETF", "中证800", "800ETF",
    "A500", "中证A50", "A50ETF", "A100", "中证100", "创业板", "创50", "科创50", "科创板50", "科创100", "科创200",
    "双创50", "科创创业", "深证100", "深100", "深证成指", "深证50", "MSCI中国A50", "北证50",
)

SECTOR_OR_FACTOR_EX = (
    "芯片", "医药", "新能源", "光伏", "消费", "军工", "银行", "证券", "红利", "人工智能", "AI", "算力",
    "半导体", "软件", "通信", "电池", "汽车", "机器人", "创新药", "增强", "主动", "质量", "价值", "成长",
    "现金流", "低波", "ESG", "低碳", "国企", "央企", "科技", "有色", "化工", "材料", "金融", "地产",
    "传媒", "游戏", "养殖", "农业", "电力", "煤炭", "石化", "环保", "基建", "建材", "家电", "酒", "食品",
    "电子", "计算机", "机械", "电网", "储能", "稀土", "黄金", "债", "信息", "工业", "制造", "医疗", "新材料",
)


def classify_market_etf(code: str, name: str):
    """Return (is_a_equity, is_broad_base, broad_category)."""
    c = str(code).strip()
    nm = str(name or "").strip()
    if c.startswith(("511", "513", "518")) or any(k in nm for k in NON_A_EQUITY_KW):
        return False, False, "非A股股票"
    is_broad = any(k in nm for k in BROAD_BASE_KW) and not any(ek in nm for ek in SECTOR_OR_FACTOR_EX)
    if not is_broad:
        return True, False, "行业/主题/策略"
    # Map broad-base category cleanly
    if "A500" in nm:
        cat = "中证A500"
    elif "300" in nm:
        cat = "沪深300"
    elif "500" in nm:
        cat = "中证500"
    elif "1000" in nm:
        cat = "中证1000"
    elif "2000" in nm:
        cat = "中证2000"
    elif "800" in nm:
        cat = "中证800"
    elif "科创50" in nm or "科创板50" in nm:
        cat = "科创50"
    elif "科创" in nm or "双创" in nm:
        cat = "科创100/双创"
    elif "创业板" in nm or "创50" in nm:
        cat = "创业板"
    elif "上证50" in nm or "50ETF" in nm:
        cat = "上证50"
    elif "180" in nm or "综指" in nm or "上证指数" in nm:
        cat = "上证综指/180"
    elif "深证" in nm or "深100" in nm:
        cat = "深证100/成指"
    else:
        cat = "其他宽基"
    return True, True, cat


# 18 Active Management Equity ETFs ("18罗汉": 9 SSE 581xxx + 9 SZSE 1589xx)
ACTIVE_ETFS_18 = [
    {"code": "581000", "ex": "sh", "name": "摩根大盘成长主动ETF", "manager": "摩根基金"},
    {"code": "581010", "ex": "sh", "name": "汇添富均衡智选主动ETF", "manager": "汇添富基金"},
    {"code": "581020", "ex": "sh", "name": "华安均衡慧选主动ETF", "manager": "华安基金"},
    {"code": "581030", "ex": "sh", "name": "华夏质量甄选主动ETF", "manager": "华夏基金"},
    {"code": "581050", "ex": "sh", "name": "易方达品质均衡主动ETF", "manager": "易方达基金"},
    {"code": "581060", "ex": "sh", "name": "永赢景气均衡主动ETF", "manager": "永赢基金"},
    {"code": "581070", "ex": "sh", "name": "平安红利景气主动ETF", "manager": "平安基金"},
    {"code": "581080", "ex": "sh", "name": "招商价值智选主动ETF", "manager": "招商基金"},
    {"code": "581090", "ex": "sh", "name": "华泰柏瑞价值精选主动ETF", "manager": "华泰柏瑞基金"},
    {"code": "158900", "ex": "sz", "name": "南方均衡主动ETF", "manager": "南方基金"},
    {"code": "158901", "ex": "sz", "name": "富国价值优选主动ETF", "manager": "富国基金"},
    {"code": "158902", "ex": "sz", "name": "大成红利智选主动ETF", "manager": "大成基金"},
    {"code": "158903", "ex": "sz", "name": "鹏华价值主动ETF", "manager": "鹏华基金"},
    {"code": "158905", "ex": "sz", "name": "工银红利主动ETF", "manager": "工银瑞信基金"},
    {"code": "158906", "ex": "sz", "name": "华宝均衡主动ETF", "manager": "华宝基金"},
    {"code": "158907", "ex": "sz", "name": "国泰鑫汇均衡主动ETF", "manager": "国泰基金"},
    {"code": "158908", "ex": "sz", "name": "天弘均衡量化主动ETF", "manager": "天弘基金"},
    {"code": "158909", "ex": "sz", "name": "建信均衡优选主动ETF", "manager": "建信基金"},
]

ACTIVE_ETF_MAP = {e["code"]: e for e in ACTIVE_ETFS_18}

# Signal thresholds
VOL_RATIO_SURGE = 1.50
VOL_RATIO_ELEVATED = 1.15
PREM_STRONG_BP = 8.0
PREM_MILD_BP = 3.0
PCF_ACTIVE_CHANGE_PCT = 5.0

# Verified Shenwan 2021 Level-2 sub-industry refinement map
SW_L2_REFINE = {
    "4801": "银行", "4802": "银行", "4803": "银行", "4804": "银行",
    "4901": "证券", "4902": "保险", "4903": "多元金融",
    "2701": "半导体", "2702": "元件", "2703": "光学光电子", "2704": "其他电子", "2705": "消费电子", "2706": "电子化学品",
    "7301": "通信服务", "7302": "通信设备",
    "7401": "煤炭开采", "7402": "焦炭",
    "7501": "油气开采", "7502": "油服工程", "7503": "炼化及贸易",
    "3405": "白酒", "3406": "非白酒", "3407": "饮料乳品", "3408": "休闲食品", "3409": "调味发酵品", "3410": "食品加工",
    "6301": "电机", "6302": "其他电源设备", "6303": "光伏设备", "6304": "风电设备", "6305": "电网设备", "6306": "自动化设备", "6307": "电池",
    "3701": "化学制药", "3702": "中药", "3703": "生物制品", "3704": "医药商业", "3705": "医疗器械", "3706": "医疗服务",
    "4101": "电力", "4103": "燃气",
    "3301": "白色家电", "3302": "黑色家电", "3303": "小家电", "3304": "厨卫电器", "3305": "照明设备", "3306": "家电零部件",
    "6501": "航天装备", "6502": "航空装备", "6503": "地面兵装", "6504": "航海装备", "6505": "军工电子",
    "7101": "IT服务", "7102": "软件开发", "7103": "计算机设备",
    "2402": "小金属", "2403": "工业金属", "2404": "贵金属", "2405": "能源金属",
    "2801": "乘用车", "2802": "汽车零部件", "2806": "商用车",
    "4201": "铁路公路", "4202": "航空机场", "4203": "航运港口", "4204": "物流", "4211": "航运港口",
    "6101": "水泥", "6102": "玻璃玻纤", "6103": "装修建材",
}
