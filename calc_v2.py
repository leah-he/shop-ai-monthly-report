# -*- coding: utf-8 -*-
"""
calc_v2.py：月报第二版的「计算」一步

月报回答老板的问题：
  一、本月好不好、钱为什么多了（少了）：4 个核心指标 + 和近几个月比 + 流量和转化
  二、钱从哪类衣服来：各品类净收入和变化
  三、退货：退了多少、多少来自往月订单、哪个小类退得最狠
  四、老客回购：还没回购的客人按首单后天数分层
  最后：2~3 条下月动作（对谁、做什么、什么时候、涉及金额；推断标「推断：因为……」）
所有数字和判断都由这里算好，模型只写结论句。

口径：
  - 2026-12-17 起退款记在「退款发生的月份」（原来记在下单月，但月底时还看不到以后才发生的退款，
    老板在月初拿不到月报；见第 15 版的老板视角评价）
  - 有效订单：未取消、非作废、非待付款；收款、退款对不上的订单不计入收入
  - 净收入 = 本月下单的订单的成功收款 − 本月发生的成功退款（不管是哪个月的订单）
  - 品类：category_map.csv 把 28 个原始品类合成 7 大类；退货下钻到小类
  - 一个订单有多个品类时，收款和退款按各商品金额比例分到各品类
金额：报告里用「万美元」（保留 2 位小数）；客单价这类「每单」的数用美元。

隐私：客户表（有姓名）不读。回购名单只含客户 ID，写在本机 local_only/，不放进 report_workspace。
用法：python calc_v2.py            （默认 2017-10）
      python calc_v2.py 2017-11
"""

import json
import sys
from pathlib import Path

import pandas as pd

RAW_DATA_DIR = Path(r"C:\Users\heche\00000-project-2026\003_ecommerce_business_analysis\data\raw")
HERE = Path(__file__).parent
OUTPUT_DIR = HERE / "report_workspace"
LOCAL_DIR = HERE / "local_only"          # 只在本机用的文件（含客户 ID），不给模型
MONTH = sys.argv[1] if len(sys.argv) > 1 else "2017-10"

# 业务规则（由我定；改这里就行）
RULES = {
    # 结论和谁比。2026-12-17 我定：auto
    #   auto：去年同月还在开店起步期（开店头 3 个月）时和上月比，否则和去年同月比
    "main_compare": "auto",
    "recent_months": 3,          # 「和近几个月比」用前几个月的平均
    "top_n": 3,
    # 2026-12-17 按调研建议：没回购的客人按首单后天数分层，每层做不同的事
    "repurchase_tiers": [(30, 59, "推新品"), (60, 89, "推本月卖得最好的品类"), (90, 180, "发优惠券")],
    "coupon_value": 10,          # 每张券多少美元（初稿，待我确认），只用来估算成本
    "new_product_days": 60,      # 上架多少天内算新品
    "min_subtype_orders": 30,    # 退货下钻到小类时，少于这么多单的小类不单独报
    "min_sample": 30,            # 一单多规格少于这么多单，不做判断、不进动作
    "multi_variant_ratio": 1.5,
    "zero_price_max": 50,        # 0 元订单超过多少单要提醒（2026-12-16 我确认）
    "refund_rate_max": 25,       # 退款率（按金额、退款月口径）超过多少要提醒；MVP 暂定值，20 个月触发 3 次
}


def r2(x):
    return None if x is None else round(float(x), 2)


def pct(a, b):
    return r2(a / b * 100) if b else None


def wan(x):
    """美元 → 万美元，保留 2 位小数"""
    return None if x is None else round(float(x) / 10000, 2)


# ------------------------------------------------------------
# 1. 读数据（不读客户表）
# ------------------------------------------------------------
orders = pd.read_csv(RAW_DATA_DIR / "orders.csv")
transactions = pd.read_csv(RAW_DATA_DIR / "transactions.csv")
items = pd.read_csv(RAW_DATA_DIR / "orders_items.csv")
products = pd.read_csv(RAW_DATA_DIR / "products.csv")
traffic = pd.read_csv(RAW_DATA_DIR / "traffic.csv")
cat_map = pd.read_csv(HERE / "category_map.csv")

orders["created_at"] = pd.to_datetime(orders["created_at"], errors="coerce")
orders["cancelled_at"] = pd.to_datetime(orders["cancelled_at"], errors="coerce")
orders["order_month"] = orders["created_at"].dt.to_period("M").astype(str)
transactions["created_at"] = pd.to_datetime(transactions["created_at"], errors="coerce")
transactions["tx_month"] = transactions["created_at"].dt.to_period("M").astype(str)

cur_p = pd.Period(MONTH, freq="M")
PREV, YOY = str(cur_p - 1), str(cur_p - 12)
month_end = cur_p.end_time

# ------------------------------------------------------------
# 2. 订单级标记
#    「对不上」的判断只用月底前能看到的交易（不偷看以后的数据）
# ------------------------------------------------------------
success = transactions["status"].eq("success")
pay_tx = transactions[success & transactions["kind"].isin(["sale", "capture"])]
ref_tx = transactions[success & transactions["kind"].eq("refund")]
seen = ref_tx[ref_tx["created_at"].le(month_end)]

payments = pay_tx.groupby("order_id")["amount"].sum().rename("payment_amount")
refund_seen = seen.groupby("order_id")["amount"].sum().rename("refund_seen")

df = orders.rename(columns={"id": "order_id"})
df = df.merge(payments, on="order_id", how="left").merge(refund_seen, on="order_id", how="left")
df[["payment_amount", "refund_seen"]] = df[["payment_amount", "refund_seen"]].fillna(0)
df["is_valid"] = (df["cancelled_at"].isna()
                  & ~df["financial_status"].eq("voided")
                  & ~df["financial_status"].eq("pending"))
refund_all = ref_tx.groupby("order_id")["amount"].sum()
df["is_mismatch"] = (
    (df["payment_amount"].eq(0) & df["refund_seen"].gt(0))                                    # 有退款却没有收款
    | (df["financial_status"].eq("refunded") & df["order_id"].map(refund_all).fillna(0).eq(0))  # 标成已退款却找不到退款记录
)
df["is_revenue"] = df["is_valid"] & ~df["is_mismatch"]
revenue_ids = set(df.loc[df["is_revenue"], "order_id"])
order_month_of = df.set_index("order_id")["order_month"]

# 退款明细：只算计入收入的订单的退款，按退款发生的月份记
ref_tx = ref_tx[ref_tx["order_id"].isin(revenue_ids)].copy()
ref_tx["order_month"] = ref_tx["order_id"].map(order_month_of)

# ------------------------------------------------------------
# 3. 商品级：大类、小类，以及每个订单里各品类的金额占比
# ------------------------------------------------------------
products = products.merge(cat_map[["product_type", "category", "subtype"]], on="product_type", how="left")
products["category"] = products["category"].fillna("其他")
products["subtype"] = products["subtype"].fillna("未填品类")
products["created_at"] = pd.to_datetime(products["created_at"], errors="coerce")
items = items.merge(products[["id", "category", "subtype", "created_at"]]
                    .rename(columns={"id": "product_id", "created_at": "product_created_at"}),
                    on="product_id", how="left")
items["category"] = items["category"].fillna("其他")
items["subtype"] = items["subtype"].fillna("未填品类")
items["line_value"] = items["price"] * items["quantity"]
CATEGORIES = list(dict.fromkeys(cat_map["category"]))


def shares(level):
    s = items.groupby(["order_id", level])["line_value"].sum().reset_index()
    s["share"] = s["line_value"] / s.groupby("order_id")["line_value"].transform("sum")
    return s[s["share"].notna()]


cat_share, sub_share = shares("category"), shares("subtype")

multi = (items.groupby(["order_id", "product_id"])["variant_id"].nunique()
         .groupby("order_id").max().ge(2).rename("is_multi_variant"))
df = df.merge(multi, on="order_id", how="left")
df["is_multi_variant"] = df["is_multi_variant"].fillna(False).astype(bool)


def allocate(amounts, share, level):
    """把订单级金额（order_id, amount）按品类占比分到 level（category 或 subtype）"""
    a = amounts.merge(share[["order_id", level, "share"]], on="order_id", how="left")
    a[level] = a[level].fillna("未分摊")
    a["share"] = a["share"].fillna(1.0)
    return (a["amount"] * a["share"]).groupby(a[level]).sum()


# ------------------------------------------------------------
# 4. 算一个月
# ------------------------------------------------------------
def compute_month(month):
    m = df[df["order_month"].eq(month)]
    valid, rev = m[m["is_valid"]], m[m["is_revenue"]]
    pays = rev[["order_id", "payment_amount"]].rename(columns={"payment_amount": "amount"})
    refs = ref_tx[ref_tx["tx_month"].eq(month)][["order_id", "amount", "order_month"]]
    gross, refund = float(pays["amount"].sum()), float(refs["amount"].sum())
    n_rev = int(rev["order_id"].nunique())

    g_cat, r_cat = allocate(pays, cat_share, "category"), allocate(refs, cat_share, "category")
    cats = {}
    for c in CATEGORIES + (["未分摊"] if "未分摊" in g_cat.index or "未分摊" in r_cat.index else []):
        g, r = float(g_cat.get(c, 0.0)), float(r_cat.get(c, 0.0))
        cats[c] = {"收款": g, "退款": r, "净收入": g - r}
    assert abs(sum(v["收款"] for v in cats.values()) - gross) < 0.5, "品类收款加总对不上"
    assert abs(sum(v["退款"] for v in cats.values()) - refund) < 0.5, "品类退款加总对不上"

    return {
        "有效订单数": int(valid["order_id"].nunique()),
        "计入收入的订单数": n_rev,
        "收款": gross, "退款": refund, "净收入": gross - refund,
        "客单价": gross / n_rev if n_rev else None,     # 每单收款（不扣退款，退款可能来自往月订单）
        "退款率": gross and refund / gross * 100,        # 按金额：本月退款 ÷ 本月收款
        "往月订单的退款": float(refs.loc[refs["order_month"].ne(month), "amount"].sum()),
        "0元订单数": int(valid["total_price"].eq(0).sum()),
        "品类": cats,
        "pays": pays, "refs": refs, "valid": valid,
    }


first_month = pd.Period(df["created_at"].min(), freq="M")
has_yoy = pd.Period(YOY, freq="M") >= first_month
cur, prev = compute_month(MONTH), compute_month(PREV)
yoy = compute_month(YOY) if has_yoy else None

notes = []
if has_yoy and (pd.Period(YOY, freq="M") - first_month).n + 1 <= 3:
    notes.append(f"去年同期（{YOY}）是开店第 {(pd.Period(YOY, freq='M') - first_month).n + 1} 个月，"
                 f"生意还在起步，基数较小，同比涨幅仅供参考")
if RULES["main_compare"] == "auto":
    compare = "yoy" if has_yoy and not notes else "prev"
else:
    compare = "yoy" if RULES["main_compare"] == "yoy" and has_yoy else "prev"
if compare == "prev" and notes:
    notes[0] += "；所以本月结论和上月比，和去年同月的对比放在第二节的品类表里做参考"
base, base_name, base_month = (yoy, "去年同月", YOY) if compare == "yoy" else (prev, "上月", PREV)


def more_less(d):
    return "多了" if d > 0 else ("少了" if d < 0 else "持平，变化")


# ------------------------------------------------------------
# 5. 第一节：总览 + 好不好（和近几个月比、开店以来排第几）+ 钱为什么多了（流量和转化）
# ------------------------------------------------------------
def ov(k, unit):
    c, b = cur[k], base[k]
    fmt = wan if unit == "万美元" else (int if unit == "单" else r2)
    row = {"本月": fmt(c), base_name: fmt(b)}
    if unit == "%":
        row["变化百分点"] = r2(c - b)
    else:
        row["变化"] = (int(c - b) if unit == "单" else (wan(c - b) if unit == "万美元" else r2(c - b)))
        row["变化百分比"] = pct(c - b, b)
    row["单位"] = unit
    return row


overview = {"净收入": ov("净收入", "万美元"), "有效订单数": ov("有效订单数", "单"),
            "客单价": ov("客单价", "美元"), "退款率": ov("退款率", "%")}

# 和近几个月比、开店以来排第几（只用本月及以前的月份，不偷看以后）
all_months = [str(p) for p in pd.period_range(first_month, cur_p, freq="M")]
net_by_month = {m_: compute_month(m_)["净收入"] for m_ in all_months}
recent = [str(cur_p - k) for k in range(1, RULES["recent_months"] + 1) if str(cur_p - k) in net_by_month]
recent_avg = sum(net_by_month[m_] for m_ in recent) / len(recent) if recent else None
rank = sorted(net_by_month.values(), reverse=True).index(cur["净收入"]) + 1
reference = {
    "近几个月": RULES["recent_months"],
    "近几个月平均净收入（万美元）": wan(recent_avg),
    "比近几个月平均高出百分比": pct(cur["净收入"] - recent_avg, recent_avg) if recent_avg else None,
    "开店以来第几个月": len(all_months),
    "净收入在开店以来排第几": rank,
}
ref_dir = "高" if cur["净收入"] > recent_avg else "低"
reference["说法"] = (f"本月净收入在开店以来的 {len(all_months)} 个月里排第 {rank}，"
                     f"比前 {len(recent)} 个月的平均（{wan(recent_avg)} 万美元）{ref_dir}了 "
                     f"{abs(reference['比近几个月平均高出百分比'])}%")

# 流量和转化：订单变化 = 浏览变化带来的 + 浏览到下单比例变化带来的（算术拆分）
traffic["month"] = pd.to_datetime(traffic["date_day"]).dt.to_period("M").astype(str)
tm = traffic.groupby("month")[["product_detail_views", "product_adds_to_carts"]].sum()
funnel = None
if MONTH in tm.index and base_month in tm.index:
    V1, V0 = int(tm.loc[MONTH, "product_detail_views"]), int(tm.loc[base_month, "product_detail_views"])
    A1, A0 = int(tm.loc[MONTH, "product_adds_to_carts"]), int(tm.loc[base_month, "product_adds_to_carts"])
    N1, N0 = cur["有效订单数"], base["有效订单数"]
    c1, c0 = N1 / V1, N0 / V0
    view_eff, conv_eff = round((V1 - V0) * c0), round(V1 * (c1 - c0))
    # 单日爆发：本月浏览超过当月每日中位数 3 倍的日子，看它们占了多少浏览和订单
    td = traffic[traffic["month"].eq(MONTH)].copy()
    td["day"] = pd.to_datetime(td["date_day"]).dt.date
    dv = td.groupby("day")["product_detail_views"].sum()
    spike_days = sorted(dv[dv > 3 * dv.median()].index)
    day_orders = cur["valid"].groupby(cur["valid"]["created_at"].dt.date)["order_id"].nunique()
    spike = None
    if spike_days:
        sv_, so_ = int(dv[spike_days].sum()), int(day_orders.reindex(spike_days).fillna(0).sum())
        days_txt = "、".join(f"{d.month}/{d.day}" for d in spike_days)
        spike = {"日期": days_txt, "天数": len(spike_days), "浏览": sv_, "浏览占全月百分比": pct(sv_, V1),
                 "订单": so_, "订单占全月百分比": pct(so_, N1)}
        spike["说法"] = (f"本月有 {len(spike_days)} 天浏览特别高（{days_txt}，超过当月每日中位数的 3 倍），"
                         f"这 {len(spike_days)} 天的浏览占全月 {spike['浏览占全月百分比']}%，"
                         f"订单 {so_} 单，占全月 {spike['订单占全月百分比']}%")
    funnel = {
        "单日爆发": spike,
        "商品浏览次数": V1, f"{base_name}商品浏览次数": V0,
        "浏览变化百分比": pct(V1 - V0, V0),
        "加购率": pct(A1, V1), f"{base_name}加购率": pct(A0, V0),
        "浏览到下单比例": r2(c1 * 100), f"{base_name}浏览到下单比例": r2(c0 * 100),
        "浏览变化带来的订单": view_eff, "比例变化带来的订单": conv_eff,
    }
    funnel["说法"] = (f"商品页浏览次数从{base_name}的 {V0} 次变成 {V1} 次（{more_less(V1 - V0)} {abs(funnel['浏览变化百分比'])}%），"
                      f"浏览到下单的比例从 {funnel[base_name + '浏览到下单比例']}% 变成 {funnel['浏览到下单比例']}%，"
                      f"加购率从 {funnel[base_name + '加购率']}% 变成 {funnel['加购率']}%。"
                      f"按算术拆分，浏览变化让订单{more_less(view_eff)}约 {abs(view_eff)} 单，"
                      f"比例变化让订单{more_less(conv_eff)}约 {abs(conv_eff)} 单")
    if view_eff > 0 and conv_eff < 0 and spike and spike["订单占全月百分比"] >= 25:
        funnel["推断"] = (f"推断：因为订单增加全部来自浏览增加，而浏览集中在 {spike['日期']} 这几天，"
                          f"本月的增长更像一次活动或上新带来的集中爆发，不是平时的浏览普遍变多；"
                          f"数据里没有活动和流量来源记录，需要和运营核实那几天做了什么")
    elif view_eff > 0 and conv_eff < 0:
        funnel["推断"] = "推断：因为订单增加全部来自浏览增加，而浏览到下单的比例在下降，本月的增长主要靠浏览变多，不是买的比例变高了"
    elif view_eff < 0 and conv_eff > 0:
        funnel["推断"] = "推断：因为来看的人少了，但浏览到下单的比例在上升，订单的变化主要受流量影响"
    else:
        funnel["推断"] = "推断：浏览和浏览到下单的比例同向变化，两者都影响了订单"

# 0 元订单提醒（第一版就有，第二版改结构时丢了，2026-12-17 加回）
zero_alert = None
if cur["0元订单数"] > RULES["zero_price_max"]:
    zero_alert = (f"本月有 {cur['0元订单数']} 个 0 元订单（超过 {RULES['zero_price_max']} 单），"
                  f"看是不是赠品、活动或内部订单")

# 退款率提醒（MVP 暂定 25%）；不管有没有触发都写一行，让老板知道这项检查做过了
refund_hit = cur["退款率"] > RULES["refund_rate_max"]
refund_alert = {"触发": bool(refund_hit),
                "说法": (f"本月退款率 {r2(cur['退款率'])}%，超过 {RULES['refund_rate_max']}%（暂定标准），要查退款"
                         if refund_hit else
                         f"本月退款率 {r2(cur['退款率'])}%，没有超过 {RULES['refund_rate_max']}%（暂定标准），不用提醒")}

# 品类净收入变化（第一节和第二节用同一组数）
cat_changes = []
for c, v in cur["品类"].items():
    d = v["净收入"] - base["品类"].get(c, {"净收入": 0.0})["净收入"]
    cat_changes.append({"品类": c, "变化（万美元）": wan(d),
                        "说法": f"{c}的净收入比{base_name}{more_less(d)} {abs(wan(d))} 万美元"})
cat_changes.sort(key=lambda x: abs(x["变化（万美元）"]), reverse=True)
ref_change = cur["退款"] - base["退款"]
refund_say = (f"退款比{base_name}{more_less(ref_change)} {abs(wan(ref_change))} 万美元"
              f"（退款率从 {r2(base['退款率'])}% 变成 {r2(cur['退款率'])}%）")

net_change = cur["净收入"] - base["净收入"]

# 收款变化 = 订单数变化带来的 + 客单价变化带来的（算术拆分）
n1, n0 = cur["计入收入的订单数"], base["计入收入的订单数"]
a1, a0 = cur["客单价"], base["客单价"]
gross_split = {"订单数带来的（万美元）": wan((n1 - n0) * a0), "客单价带来的（万美元）": wan(n1 * (a1 - a0))}
gross_split["说法"] = (f"收款比{base_name}{more_less(cur['收款'] - base['收款'])} {abs(wan(cur['收款'] - base['收款']))} 万美元，"
                       f"按算术拆分，订单数变化带来 {gross_split['订单数带来的（万美元）']} 万美元，"
                       f"客单价从 {r2(a0)} 美元变成 {r2(a1)} 美元带来 {gross_split['客单价带来的（万美元）']} 万美元")

# 比较基数被往月订单的退款压低（或抬高）时提醒
base_old_share = pct(base["往月订单的退款"], base["退款"])
base_warn = None
# 条件（初稿，待我确认）：比较月的退款一半以上来自更早的订单，且比较月退款率比本月高
if base_old_share and base_old_share >= 50 and base["退款率"] > cur["退款率"]:
    base_warn = (f"{base_name}退款率 {r2(base['退款率'])}%，其中 {base_old_share}% 的退款来自更早的订单，"
                 f"{base_name}净收入被压低了，所以和{base_name}比的涨幅偏大，"
                 f"看本月好不好以和前 {len(recent)} 个月平均比为准")

headline = {
    "比较对象": f"{base_name}（{base_month}）",
    "本月净收入（万美元）": wan(cur["净收入"]),
    "净收入变化（万美元）": wan(net_change),
    "净收入变化百分比": pct(net_change, base["净收入"]),
    "方向": "上升" if net_change > 0 else ("下降" if net_change < 0 else "持平"),
    "说法": f"本月净收入 {wan(cur['净收入'])} 万美元，比{base_name}{more_less(net_change)} "
            f"{abs(wan(net_change))} 万美元（{'+' if net_change > 0 else '-'}{abs(pct(net_change, base['净收入']))}%）",
    "好不好": reference["说法"],
    "基数提醒": base_warn,
    "影响最大的品类": cat_changes[0],
    "退款": refund_say,
    "收款拆分": gross_split["说法"],
    "单日爆发": funnel["单日爆发"]["说法"] if funnel and funnel["单日爆发"] else None,
    "流量": funnel["说法"] if funnel else None,
    "流量推断": funnel["推断"] if funnel else None,
}

# ------------------------------------------------------------
# 6. 第二节：钱从哪类衣服来
# ------------------------------------------------------------
cat_table = []
for c, v in sorted(cur["品类"].items(), key=lambda kv: kv[1]["净收入"], reverse=True):
    if wan(v["净收入"]) == 0 and wan(v["净收入"] - prev["品类"].get(c, {"净收入": 0})["净收入"]) == 0:
        continue   # 金额太小（不到 50 美元）、也没变化的品类不列
    row = {"品类": c, "本月净收入（万美元）": wan(v["净收入"]),
           "占全店百分比": pct(v["净收入"], cur["净收入"]),
           "比上月（万美元）": wan(v["净收入"] - prev["品类"].get(c, {"净收入": 0})["净收入"])}
    if yoy:
        row["比去年同月（万美元）"] = wan(v["净收入"] - yoy["品类"].get(c, {"净收入": 0})["净收入"])
    cat_table.append(row)

# ------------------------------------------------------------
# 7. 第三节：退货
#    退款率（按金额）= 本月退款 ÷ 本月收款；小类同样按金额算，本月含该小类的订单少于 N 单的不报
# ------------------------------------------------------------
#    小类用「同一批订单」：本月下单的订单，到月底已经退了多少 ÷ 它们的收款
#    （全店退款率的分子里有往月订单的退款，小类如果也这样算，分子分母就不是同一批订单）
cohort_refs = (ref_tx[ref_tx["order_month"].eq(MONTH) & ref_tx["created_at"].le(month_end)]
               [["order_id", "amount"]])
g_sub = allocate(cur["pays"], sub_share, "subtype")
r_sub = allocate(cohort_refs, sub_share, "subtype")
cohort_rate = pct(float(cohort_refs["amount"].sum()), cur["收款"])
sub_orders = (cur["valid"][["order_id"]].merge(items[["order_id", "category", "subtype"]].drop_duplicates(),
                                                on="order_id").groupby(["subtype", "category"])["order_id"].nunique())
subtypes = []
for (s, c), n in sub_orders.items():
    if n >= RULES["min_subtype_orders"] and g_sub.get(s, 0) > 0:
        subtypes.append({"小类": s, "所属大类": c, "本月订单数": int(n),
                         "月底前已退（万美元）": wan(r_sub.get(s, 0.0)), "_退": float(r_sub.get(s, 0.0)),
                         "月底前退款率": pct(r_sub.get(s, 0.0), g_sub[s])})
subtypes.sort(key=lambda x: x["月底前退款率"], reverse=True)
# 查退款挑谁：退款率高于全店（同口径）的小类里，退得最多（金额）的那个
above = [s for s in subtypes if s["月底前退款率"] > cohort_rate]
refund_target = max(above, key=lambda s: s["_退"]) if above else None
for s in subtypes:
    s.pop("_退")

valid_cur = cur["valid"].merge(
    ref_tx[ref_tx["created_at"].le(month_end)].groupby("order_id")["amount"].sum().rename("ref_by_end"),
    on="order_id", how="left")
valid_cur["ref_by_end"] = valid_cur["ref_by_end"].fillna(0)
mv, sv = valid_cur[valid_cur["is_multi_variant"]], valid_cur[~valid_cur["is_multi_variant"]]
multi_variant = {"订单数": len(mv),
                 "月底前已退款的比例": pct(int(mv["ref_by_end"].gt(0).sum()), len(mv)),
                 "其他订单月底前已退款的比例": pct(int(sv["ref_by_end"].gt(0).sum()), len(sv)),
                 "样本够不够": len(mv) >= RULES["min_sample"]}

returns = {
    "本月退款（万美元）": wan(cur["退款"]),
    "退款率": r2(cur["退款率"]), "上月退款率": r2(prev["退款率"]),
    "来自往月订单的退款（万美元）": wan(cur["往月订单的退款"]),
    "来自往月订单的百分比": pct(cur["往月订单的退款"], cur["退款"]),
    "本月订单月底前退款率": cohort_rate,
    "小类": subtypes,
    "查退款的小类": refund_target["小类"] if refund_target else None,
    "小类最少订单数": RULES["min_subtype_orders"],
    "一单多规格": multi_variant,
}

# ------------------------------------------------------------
# 8. 第四节：老客回购（名单只存在本机）
# ------------------------------------------------------------
hist = df[df["is_valid"] & df["created_at"].le(month_end)].sort_values("created_at")
first = hist.groupby("customer_id").agg(first_at=("created_at", "first"), n_orders=("order_id", "nunique"),
                                        first_value=("payment_amount", "first"))
order_no = hist.groupby("customer_id").cumcount()
second = hist[order_no.eq(1)].set_index("customer_id")
first["second_at"] = second["created_at"]
first["second_value"] = second["payment_amount"]
first["gap"] = (first["second_at"] - first["first_at"]).dt.days
first["days"] = (month_end - first["first_at"]).dt.days

old = first[first["days"] >= 180]
back180 = old[old["gap"].le(180)]
rhythm = {
    "客人数": int(len(old)), "180天内回购的人数": int(len(back180)),
    "30天内": pct(int(back180["gap"].le(30).sum()), len(back180)),
    "60天内": pct(int(back180["gap"].le(60).sum()), len(back180)),
    "90天内": pct(int(back180["gap"].le(90).sum()), len(back180)),
}
# 过了 90 天还没回来的人，过去有多少会在 180 天内自己回来、第二单平均多少（估算发券效果的参照）
late_pool = old[~old["gap"].le(90)]
late_back = late_pool[late_pool["gap"].between(91, 180)]
late = {"过去90天没回来的人里180天内自己回来的百分比": pct(len(late_back), len(late_pool)),
        "他们第二单平均收款": r2(late_back["second_value"].mean()) if len(late_back) else None}

not_back = first[first["n_orders"].eq(1)]
tiers, tier_rows = [], []
for lo_d, hi_d, todo in RULES["repurchase_tiers"]:
    t = not_back[not_back["days"].between(lo_d, hi_d)]
    tiers.append({"首单后天数": f"{lo_d}~{hi_d}", "人数": int(len(t)),
                  "首单平均收款（美元）": r2(t["first_value"].mean()) if len(t) else None, "建议": todo})
    tier_rows.append(t.assign(分层=f"{lo_d}~{hi_d}天", 建议=todo))
targets = pd.concat(tier_rows)
coupon_n = tiers[-1]["人数"]
# 不发券也会回来的人：按每个人已经过了多少天算。过去的客人里，到第 d 天还没回来的，
# 有多少在第 180 天前回来了；每个人用自己的 d 算一个比例，再加起来
coupon_pool = not_back[not_back["days"].between(*RULES["repurchase_tiers"][-1][:2])]
def p_back(d):
    still = old[~old["gap"].le(d)]
    return float(still["gap"].between(d + 1, 180).sum()) / len(still) if len(still) else 0.0
p_by_day = {d: p_back(d) for d in coupon_pool["days"].unique()}
coupon = {"每张券（美元）": RULES["coupon_value"], "发券人数": coupon_n,
          "全部用掉的成本（万美元）": wan(coupon_n * RULES["coupon_value"]),
          "不发券也会回来的大约人数": round(sum(p_by_day[d] for d in coupon_pool["days"]))}

# 新品：上架 N 天内、本月有卖出的商品
new_cut = month_end - pd.Timedelta(days=RULES["new_product_days"])
sold = items[items["order_id"].isin(cur["valid"]["order_id"]) & items["product_created_at"].ge(new_cut)]
new_products = {"上架天数": RULES["new_product_days"], "本月卖出的新品款数": int(sold["product_id"].nunique()),
                "主要品类": (sold.groupby("category")["product_id"].nunique().sort_values(ascending=False)
                         .head(2).index.tolist())}

repurchase = {"回购节奏": rhythm, "分层": tiers, "未回购总人数": int(len(targets)),
              "发券估算": coupon, "过去的自然回购": late, "新品": new_products}
LOCAL_DIR.mkdir(exist_ok=True)
targets.reset_index()[["customer_id", "first_at", "分层", "建议"]].to_csv(
    LOCAL_DIR / f"未回购名单_{MONTH}.csv", index=False, encoding="utf-8-sig")

# ------------------------------------------------------------
# 9. 下月动作（模板由我定，数字由代码填）
# ------------------------------------------------------------
actions = []
best_cat = cat_table[0]["品类"]
tier_txt = "；".join(f"{t['首单后天数']} 天的 {t['人数']} 位" +
                     (f"推新品（本月卖出的上架 {RULES['new_product_days']} 天内新品有 "
                      f"{new_products['本月卖出的新品款数']} 款，主要是{'、'.join(new_products['主要品类'])}）"
                      if t["建议"] == "推新品" else t["建议"].replace("本月卖得最好的品类", best_cat))
                     for t in tiers if t["人数"])
actions.append(
    f"召回老客。对谁：首单后 30~180 天还没回购的 {repurchase['未回购总人数']} 位客人（名单在本机 local_only 文件夹）；"
    f"做什么：{tier_txt}；什么时候：下月第一周；"
    f"涉及金额：发券的 {coupon_n} 人如果每张券 {RULES['coupon_value']} 美元且全部用掉，成本 {coupon['全部用掉的成本（万美元）']} 万美元；"
    f"按过去的客人估算，其中约 {coupon['不发券也会回来的大约人数']} 人在 180 天内不发券也会回来"
    f"（按每人已过的天数算，过去这些客人有没有收到过券数据里看不出来），这类客人第二单平均 {late['他们第二单平均收款']} 美元。"
    f"推断：因为 180 天内回购的客人里有 {rhythm['90天内']}% 在 90 天内回来，过了 90 天还没回来的更可能需要优惠")
if refund_target:
    s = refund_target
    actions.append(
        f"查退款。对谁：{s['小类']}（{s['所属大类']}），本月订单到月底的退款率 {s['月底前退款率']}%，"
        f"高于全店同口径的 {cohort_rate}%，在退款率高于全店的小类里退的金额最多；"
        f"做什么：看是哪几款在退、退款发生在下单后多久；什么时候：下月第一周；"
        f"涉及金额：本月订单到月底已退 {s['月底前已退（万美元）']} 万美元")
if funnel and funnel["比例变化带来的订单"] < 0:
    actions.append(
        f"查转化。对谁：浏览最多的几款商品；做什么：看图片、尺码表和价格；什么时候：下月第二周；"
        f"涉及数字：浏览到下单的比例从 {funnel[base_name + '浏览到下单比例']}% 降到 {funnel['浏览到下单比例']}%，"
        f"如果保持{base_name}的比例，本月最多约可多 {abs(funnel['比例变化带来的订单'])} 单。"
        f"推断：因为假设新增的浏览和{base_name}的浏览一样会下单，实际可能达不到；数据里没有每款商品的流量，先从浏览最多的商品查起")
if multi_variant["样本够不够"] and len(actions) < 3:
    actions.append(f"抽查 {multi_variant['订单数']} 个一单多规格订单，看是不是买几个尺码试穿再退")
actions = actions[:3]

# ------------------------------------------------------------
# 10. 写出 metrics_v2.json（只有汇总数字，没有客户信息）
# ------------------------------------------------------------
metrics = {
    "month": MONTH, "prev_month": PREV, "yoy_month": YOY if has_yoy else None,
    "notes": notes,
    "overview": overview,
    "headline": headline,
    "zero_alert": zero_alert,
    "refund_alert": refund_alert,
    "categories": cat_table,
    # 和比较对象比，各品类的变化说法（第二节必须照抄，模型出过把同比列当成环比的错）
    "category_changes": {
        "涨得最多": next((x["说法"] for x in sorted(cat_changes, key=lambda x: -x["变化（万美元）"])
                       if x["变化（万美元）"] > 0), None),
        "下降的": [x["说法"] for x in cat_changes if x["变化（万美元）"] < 0],
    },
    "returns": returns,
    "repurchase": repurchase,
    "actions": actions,
    "missing_data": "库存、成本毛利、折扣明细、退货原因、流量来源数据里没有，本月报不涉及；补上后可以回答「该不该打折」「为什么退」「新来的人从哪来」",
    "definitions": {
        "净收入": "本月下单的订单的成功收款 − 本月发生的成功退款（不管是哪个月的订单）；收款与退款对不上的订单不计入",
        "退款归属月份": "退款记在退款发生的月份（2026-12-17 起；原来记在下单月，但月底时看不到以后才发生的退款）",
        "退款率": "按金额：本月退款 ÷ 本月收款 × 100；变化用百分点表示",
        "小类退款率": "只看本月下单的订单：到月底已退的金额 ÷ 它们的收款 × 100（分子分母是同一批订单，所以和全店退款率不是一个口径）",
        "收款拆分": "收款变化 = 订单数变化 × 上月客单价 + 本月订单数 × 客单价变化（算术拆分）",
        "提醒标准": f"0 元订单超过 {RULES['zero_price_max']} 单；退款率超过 {RULES['refund_rate_max']}%（MVP 暂定，按新口径 20 个月里有 3 个月超过）",
        "单日爆发": "某天商品页浏览次数超过当月每日中位数的 3 倍",
        "对不上的订单": "有退款却没有收款，或标成已退款却找不到退款记录；后一条用的是数据结束时的订单状态，略微用到了月底以后的信息，影响很小",
        "有效订单数": "当月下单、未取消、非作废、非待付款的订单",
        "客单价": "本月收款 ÷ 本月计入收入的订单数（不扣退款，因为退款可能来自往月订单）",
        "和近几个月比": f"和前 {RULES['recent_months']} 个月的平均净收入比；排名只用本月及以前的月份",
        "浏览到下单的比例": "有效订单数 ÷ 商品详情页浏览次数 × 100；订单变化按「浏览变化」和「比例变化」做算术拆分",
        "加购率": "加入购物车次数 ÷ 商品详情页浏览次数 × 100（全店每日合计）",
        "品类": "28 个原始品类合成 7 大类（见 category_map.csv）；退货下钻到小类，mini/midi/maxi 只写了长度，"
                "合为「裙（未注明连衣或半身）」；本月订单少于 "
                f"{RULES['min_subtype_orders']} 单的小类不单独报",
        "品类金额": "一个订单有多个品类时，收款和退款按各商品金额比例分到各品类",
        "一单多规格": "同一个商品在一个订单里买了 2 个及以上不同规格；数据里没有退货原因，用它当作尺码问题的线索，这是推断",
        "未回购": "首单在月底前 30~180 天之间，到月底还没有第二个有效订单；按首单后天数分层",
        "回购节奏": "只看首单在月底前 180 天以上的客人，算他们中 180 天内回购的人里，多少在 30/60/90 天内回来",
        "发券估算": f"每张券 {RULES['coupon_value']} 美元是假设值；「不发券也会回来」：对每位客人，用过去的客人里到同样天数还没回来、但在 180 天内回来的比例，加总得到人数",
        "金额单位": "金额用万美元，保留 2 位小数；客单价、首单平均这类「每单」的数用美元",
    },
}
OUTPUT_DIR.mkdir(exist_ok=True)
out = OUTPUT_DIR / "metrics_v2.json"
out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"已写出 {out}")
print(json.dumps({k: metrics[k] for k in ["overview", "headline", "zero_alert", "actions"]},
                 ensure_ascii=False, indent=1))
