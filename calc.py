# -*- coding: utf-8 -*-
"""
calc.py：店铺 AI 月报工具 MVP 的「计算」一步

做什么：读原始订单表和交易表，按原 notebook（02_..._CLEANED_CLV_RFM_KMEANS）
        的口径，算出指定月份和上个月的 4 个指标，以及环比变化，
        写进 report_workspace/metrics.json。
谁来跑：我自己在本机运行。Agent 不运行它，也看不到原始数据，
        只读 metrics.json。
口径（MVP 先照搬原 notebook）：
  - 退款记在「下单的那个月」，不管退款哪天发生
  - 有效订单：去掉已取消、作废（voided）、待付款（pending）；已退款的保留
  - 净收入：交易表里的成功收款（sale/capture）减去成功退款（refund）
  - 收款、退款记录对不上的订单不计入收入
用法：python calc.py            （默认 2017-10）
      python calc.py 2017-11    （换别的月份）
"""

import json
import sys
from pathlib import Path

import pandas as pd

# ------------------------------------------------------------
# 0. 设置：数据在哪、算哪个月、结果写到哪
# ------------------------------------------------------------
RAW_DATA_DIR = Path(r"C:\Users\heche\00000-project-2026\003_ecommerce_business_analysis\data\raw")
OUTPUT_DIR = Path(__file__).parent / "report_workspace"
MONTH = sys.argv[1] if len(sys.argv) > 1 else "2017-10"

# 「重点」的判断规则和阈值（业务判断，由我定；改这里就行，不用改下面的代码）
# 2026-12-16 我确认：按初稿使用（已用 2016-08 ~ 2018-03 的数据试算过，20 个月共触发 12 次）
RULES = {
    "refund_rate_up_pp": 5,   # 净收入涨了、退款订单率却比上月高出至少几个百分点
    "refund_rate_max": 18,    # 退款订单率超过多少 % 算偏高
    "aov_dev_pct": 20,        # 客单价偏离过去 3 个月平均超过多少 %
    "zero_price_max": 50,     # 0 元订单超过多少单
    "suggest": {              # 每条重点的「建议查什么」：只说查哪里，不说原因
        "refund_rate_up": "看退款集中在哪些品类、哪些订单（例如一单多规格的订单）",
        "refund_rate_high": "看退款集中在哪些品类，以及退款发生在下单后多久",
        "aov_shift": "看本月卖得多的是哪些品类、单价区间，有没有大额订单",
        "zero_price": "看这些 0 元订单是不是赠品、活动或内部订单，是否需要追查",
    },
}

# ------------------------------------------------------------
# 1. 读数据：只读订单表和交易表
#    客户表（有姓名）根本不读，从源头上不让姓名进入结果
# ------------------------------------------------------------
orders = pd.read_csv(RAW_DATA_DIR / "orders.csv")
transactions = pd.read_csv(RAW_DATA_DIR / "transactions.csv")

orders["created_at"] = pd.to_datetime(orders["created_at"], errors="coerce")
orders["cancelled_at"] = pd.to_datetime(orders["cancelled_at"], errors="coerce")
orders["order_month"] = orders["created_at"].dt.to_period("M").astype(str)

# ------------------------------------------------------------
# 2. 交易表按订单汇总：一个订单可能有多条交易记录，
#    先汇总成「一个订单一行」，再和订单表合并，避免订单被重复计算
# ------------------------------------------------------------
success = transactions["status"].eq("success")

payments = (
    transactions[success & transactions["kind"].isin(["sale", "capture"])]
    .groupby("order_id")["amount"].sum()
    .rename("payment_amount")
)
refunds = (
    transactions[success & transactions["kind"].eq("refund")]
    .groupby("order_id")["amount"].sum()
    .rename("refund_amount")
)

df = orders.rename(columns={"id": "order_id"})
df = df.merge(payments, on="order_id", how="left")
df = df.merge(refunds, on="order_id", how="left")
df[["payment_amount", "refund_amount"]] = df[["payment_amount", "refund_amount"]].fillna(0)

# ------------------------------------------------------------
# 3. 打标记（和原 notebook 相同）
# ------------------------------------------------------------
# 有效订单：不是已取消、作废、待付款
df["is_valid"] = (
    df["cancelled_at"].isna()
    & ~df["financial_status"].eq("voided")
    & ~df["financial_status"].eq("pending")
)
# 收款、退款记录对不上：有退款却没有收款，或标成已退款却找不到退款记录
df["is_mismatch"] = (
    (df["payment_amount"].eq(0) & df["refund_amount"].gt(0))
    | (df["financial_status"].eq("refunded") & df["refund_amount"].eq(0))
)

# ------------------------------------------------------------
# 4. 写成一个函数：给一个月份，算出这个月的 4 个指标
#    本月、上月用同一个函数算，保证两个月口径完全一样
# ------------------------------------------------------------
def compute_month(month):
    month_df = df[df["order_month"].eq(month)]
    valid = month_df[month_df["is_valid"]]
    revenue_orders = valid[~valid["is_mismatch"]]  # 计入收入的订单

    valid_orders = int(valid["order_id"].nunique())
    revenue_order_count = int(revenue_orders["order_id"].nunique())
    net_revenue = float((revenue_orders["payment_amount"] - revenue_orders["refund_amount"]).sum())
    aov = net_revenue / revenue_order_count if revenue_order_count else None
    refunded_orders = int(valid.loc[valid["refund_amount"].gt(0), "order_id"].nunique())
    refund_order_rate = refunded_orders / valid_orders * 100 if valid_orders else None

    def r2(x):
        return round(x, 2) if x is not None else None

    values = {
        "valid_orders": valid_orders,
        "net_revenue": r2(net_revenue),
        "aov": r2(aov),
        "refund_order_rate": r2(refund_order_rate),
    }
    counts = {
        "revenue_orders": revenue_order_count,
        "refunded_orders": refunded_orders,
        "excluded_mismatch_orders": int(valid["is_mismatch"].sum()),
        # 下面三个给「重点」和「拆来源」用
        "gross_payment": r2(float(revenue_orders["payment_amount"].sum())),  # 成功收款合计
        "refund_total": r2(float(revenue_orders["refund_amount"].sum())),    # 成功退款合计
        "zero_price_orders": int(valid["total_price"].eq(0).sum()),           # 0 元订单数
    }
    return values, counts


PREV_MONTH = str(pd.Period(MONTH, freq="M") - 1)    # 上个月，例如 2017-10 → 2017-09
YOY_MONTH = str(pd.Period(MONTH, freq="M") - 12)    # 去年同月，例如 2017-10 → 2016-10
current, current_counts = compute_month(MONTH)
previous, previous_counts = compute_month(PREV_MONTH)

# 去年同月：数据里有这个月才算同比
first_month = pd.Period(df["created_at"].min(), freq="M")  # 开店第一个月（数据最早的月份）
yoy_period = pd.Period(YOY_MONTH, freq="M")
has_yoy = yoy_period >= first_month
yearago = compute_month(YOY_MONTH)[0] if has_yoy else None

# 标注：去年同月如果是开店头 3 个月，基数小，同比只供参考（我定的规则）
yoy_note = None
if has_yoy:
    shop_month_no = (yoy_period - first_month).n + 1  # 去年同月是开店第几个月
    if shop_month_no <= 3:
        yoy_note = (f"去年同期（{YOY_MONTH}）是开店第 {shop_month_no} 个月，"
                    f"生意还在起步，基数较小，同比涨幅仅供参考")

# ------------------------------------------------------------
# 5. 环比变化也由代码算好，模型只照抄，不自己算
#    - 订单数、金额：变化量 + 变化百分比
#    - 退款订单率本身就是百分比，只给「百分点」变化
#      （17% → 20% 是上升 3 个百分点，不是上升 3%）
# ------------------------------------------------------------
LABELS = {
    "valid_orders": ("有效订单数", "单"),
    "net_revenue": ("净收入", "美元"),
    "aov": ("客单价", "美元"),
    "refund_order_rate": ("退款订单率", "%"),
}

def changes(cur, base, unit, prefix):
    """算 cur 相对 base 的变化；prefix 为 change（环比）或 yoy（同比）"""
    out = {}
    if cur is None or base is None:
        return out
    # 涨跌方向也由代码判断，模型照抄，不自己看正负号
    out[f"{prefix}_direction"] = "上升" if cur > base else ("下降" if cur < base else "持平")
    if unit == "%":
        out[f"{prefix}_pp"] = round(cur - base, 2)  # 百分点变化
    else:
        out[f"{prefix}_abs"] = round(cur - base, 2)
        out[f"{prefix}_pct"] = round((cur - base) / base * 100, 2) if base else None
    return out


metrics_out = {}
for key, (label, unit) in LABELS.items():
    cur, prev = current[key], previous[key]
    item = {"label": label, "value": cur, "unit": unit, "prev_value": prev}
    item.update(changes(cur, prev, unit, "change"))
    if yearago is not None:
        item["yoy_value"] = yearago[key]
        item.update(changes(cur, yearago[key], unit, "yoy"))
    metrics_out[key] = item

# ------------------------------------------------------------
# 6. 重点（highlights）：按规则判断哪些值得老板关注
#    判断由代码做，模型只负责把它说清楚；每条附「建议查什么」，只说查哪里、不说原因
#    规则和阈值见文件开头的 RULES（由我定）
# ------------------------------------------------------------
highlights = []

# 规则 1：收入涨了，但退款率也明显涨了（反差，最值得说）
rr = metrics_out["refund_order_rate"]
nr = metrics_out["net_revenue"]
if (nr.get("change_direction") == "上升"
        and rr.get("change_pp") is not None
        and rr["change_pp"] >= RULES["refund_rate_up_pp"]):
    highlights.append({
        "rule": f"净收入环比上升，同时退款订单率环比上升 {RULES['refund_rate_up_pp']} 个百分点以上",
        "facts": {"净收入环比变化百分比": nr["change_pct"],
                  "退款订单率环比百分点变化": rr["change_pp"],
                  "退款订单率": rr["value"]},
        "suggest_check": RULES["suggest"]["refund_rate_up"],
    })

# 规则 2：退款订单率本身超过上限
if rr["value"] is not None and rr["value"] > RULES["refund_rate_max"]:
    highlights.append({
        "rule": f"退款订单率超过 {RULES['refund_rate_max']}%",
        "facts": {"退款订单率": rr["value"]},
        "suggest_check": RULES["suggest"]["refund_rate_high"],
    })

# 规则 3：客单价偏离过去 3 个月平均超过 ±N%
past3 = [str(pd.Period(MONTH, freq="M") - k) for k in (1, 2, 3)]
past_aov = [compute_month(m)[0]["aov"] for m in past3]
if all(v is not None for v in past_aov) and current["aov"] is not None:
    aov_3m = round(sum(past_aov) / 3, 2)
    aov_dev = round((current["aov"] / aov_3m - 1) * 100, 2)
    if abs(aov_dev) > RULES["aov_dev_pct"]:
        highlights.append({
            "rule": f"客单价偏离过去 3 个月平均超过 {RULES['aov_dev_pct']}%",
            "facts": {"客单价": current["aov"], "过去3个月平均客单价": aov_3m,
                      "偏离百分比": aov_dev},
            "suggest_check": RULES["suggest"]["aov_shift"],
        })

# 规则 4：0 元订单数超过上限
zp = current_counts["zero_price_orders"]
if zp > RULES["zero_price_max"]:
    highlights.append({
        "rule": f"0 元订单超过 {RULES['zero_price_max']} 单",
        "facts": {"0元订单数": zp},
        "suggest_check": RULES["suggest"]["zero_price"],
    })

# ------------------------------------------------------------
# 7. 拆来源：净收入比上月多（少）的钱，分别来自哪里
#    净收入 = 订单数 × 每单收款 − 退款
#    变化 = 订单数变化的影响 + 每单收款变化的影响 − 退款变化
#      - 订单数影响 = （本月订单数 − 上月订单数）× 上月每单收款
#      - 每单收款影响 = 本月订单数 ×（本月每单收款 − 上月每单收款）
#      - 退款影响 = −（本月退款 − 上月退款）
#    三项加起来正好等于净收入的变化（代码会检查）
# ------------------------------------------------------------
def per_order(c):
    return c["gross_payment"] / c["revenue_orders"] if c["revenue_orders"] else 0


n1, n0 = current_counts["revenue_orders"], previous_counts["revenue_orders"]
g1, g0 = per_order(current_counts), per_order(previous_counts)
order_effect = round((n1 - n0) * g0, 2)
price_effect = round(n1 * (g1 - g0), 2)
refund_effect = round(-(current_counts["refund_total"] - previous_counts["refund_total"]), 2)
total_change = round(current["net_revenue"] - previous["net_revenue"], 2)
# 自检：三项之和应等于总变化（允许 1 美分的舍入误差）
assert abs(order_effect + price_effect + refund_effect - total_change) < 0.05, "拆解对不上"

revenue_bridge = {
    "净收入环比变化": total_change,
    "来自订单数变化": order_effect,
    "来自每单收款变化": price_effect,
    "来自退款变化": refund_effect,
    "本月每单收款": round(g1, 2),
    "上月每单收款": round(g0, 2),
    "本月退款合计": current_counts["refund_total"],
    "上月退款合计": previous_counts["refund_total"],
}

# ------------------------------------------------------------
# 8. 写出 metrics.json：只有月份、口径说明和汇总数字，没有任何客户信息
# ------------------------------------------------------------
metrics = {
    "month": MONTH,
    "prev_month": PREV_MONTH,
    "yoy_month": YOY_MONTH if has_yoy else None,
    "notes": [n for n in [yoy_note] if n],  # 必须原样写进报告的提醒
    "metrics": metrics_out,
    "highlights": highlights,
    "revenue_bridge": revenue_bridge,
    "supporting_counts": current_counts,
    "definitions": {
        "有效订单数": "当月下单、未取消、非作废、非待付款的订单；已退款的保留",
        "净收入": "计入收入的订单的成功收款减成功退款；收款与退款记录对不上的订单不计入",
        "客单价": "净收入 ÷ 计入收入的订单数",
        "退款订单率": "有成功退款的有效订单 ÷ 有效订单 × 100",
        "退款归属月份": "退款记在下单月（MVP 口径，之后改为退款月）",
        "环比": "和上个月比；退款订单率的变化用百分点表示",
        "同比": "和去年同一个月比；退款订单率的变化用百分点表示",
        "收入变化拆解": "净收入 = 订单数 × 每单收款 − 退款；变化拆成订单数、每单收款、退款三部分，三部分加起来等于总变化",
        "0元订单": "订单金额为 0 的有效订单（MVP 口径：仍计入有效订单数）",
    },
}

OUTPUT_DIR.mkdir(exist_ok=True)
out_path = OUTPUT_DIR / "metrics.json"
out_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

print(f"已写出 {out_path}")
for key, m in metrics["metrics"].items():
    change = (f"{m['change_pp']:+} 个百分点" if "change_pp" in m
              else f"{m.get('change_abs')} ({m.get('change_pct')}%)")
    yoy = (f"{m['yoy_pp']:+} 个百分点" if "yoy_pp" in m
           else f"{m.get('yoy_abs')} ({m.get('yoy_pct')}%)")
    print(f"  {m['label']}: {m['value']} {m['unit']}"
          f"（上月 {m['prev_value']}，环比 {change}；"
          f"去年同月 {m.get('yoy_value')}，同比 {yoy}）")
for n in metrics["notes"]:
    print("  提醒：", n)
print("  重点：")
for h in highlights:
    print("   -", h["rule"], h["facts"])
print("  收入变化拆解：", revenue_bridge)
