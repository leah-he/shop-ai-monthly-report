# -*- coding: utf-8 -*-
"""
calc_v2.py：月报第二版（4 块结构）的「计算」一步

和第一版（calc.py）的区别：月报不再罗列 4 个指标，而是回答老板的 4 个问题：
  1. 一句话结论 + 金额影响最大的 3 条变化（按金额排序，默认和去年同月比）
  2. 钱从哪类衣服来：各品类收款、退款、净收入，以及对变化的贡献
  3. 退货专栏：哪类衣服退得多、「一单多规格」订单的退款率
  4. 老客回购：首单后 30~90 天还没回购的客人有多少
  最后：2~3 条下月动作，每条带金额
所有数字和判断都由这里算好，模型只写结论句。

口径（沿用第一版）：退款记在下单月；有效订单 = 未取消、非作废、非待付款；
净收入 = 成功收款 − 成功退款；收款、退款对不上的订单不计入收入。
新增口径（初稿，由我确认）：
  - 品类：按 category_map.csv 把 28 个原始品类合成 7 大类
  - 一个订单里有多个品类时，订单的收款和退款按各商品金额（单价 × 数量）的比例分到各品类
  - 一单多规格：同一个商品在一个订单里买了 2 个及以上不同规格（例如不同尺码）
  - 未回购：首单在月底前 30~90 天之间、到月底还没有第二个有效订单的客人

隐私：客户表（有姓名）不读。回购名单只含客户 ID，写在本机 local_only/ 文件夹，
      不放进 report_workspace，模型看不到。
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

# 业务规则（初稿，由我确认；改这里就行）
RULES = {
    # 结论和排序主要和谁比。2026-12-17 我定：auto
    #   auto：去年同月还在开店起步期（开店头 3 个月，会触发「仅供参考」提醒）时和上月比，否则和去年同月比
    #         （服装有季节性，正常应看同比；但起步期基数太小，同比会被放大）
    #   yoy：总是和去年同月比；prev：总是和上月比
    "main_compare": "auto",
    "top_n": 3,                  # 结论里列几条变化
    "repurchase_days": (30, 90), # 首单后多少天还没回购，算「该联系」（总人数）
    # 2026-12-17 按调研建议：没回购的客人按首单后天数分层，每层做不同的事（越晚越需要优惠）
    "repurchase_tiers": [(30, 59, "推新品"), (60, 89, "推本月卖得最好的品类"), (90, 180, "发优惠券")],
    "min_subtype_orders": 30,    # 退货专栏下钻到小类时，少于这么多单的小类不单独报
    "multi_variant_ratio": 1.5,  # 一单多规格的退款率是其他订单的几倍以上，才写进动作
    "min_sample": 30,            # 订单少于这个数，动作里注明「单数少，先当线索看」
}

# ------------------------------------------------------------
# 1. 读数据：订单、交易、订单商品、商品（不读客户表）
# ------------------------------------------------------------
orders = pd.read_csv(RAW_DATA_DIR / "orders.csv")
transactions = pd.read_csv(RAW_DATA_DIR / "transactions.csv")
items = pd.read_csv(RAW_DATA_DIR / "orders_items.csv")
products = pd.read_csv(RAW_DATA_DIR / "products.csv")
cat_map = pd.read_csv(HERE / "category_map.csv")

orders["created_at"] = pd.to_datetime(orders["created_at"], errors="coerce")
orders["cancelled_at"] = pd.to_datetime(orders["cancelled_at"], errors="coerce")
orders["order_month"] = orders["created_at"].dt.to_period("M").astype(str)

# ------------------------------------------------------------
# 2. 订单级：收款、退款、有效、对不上（和第一版完全一样）
# ------------------------------------------------------------
success = transactions["status"].eq("success")
payments = (transactions[success & transactions["kind"].isin(["sale", "capture"])]
            .groupby("order_id")["amount"].sum().rename("payment_amount"))
refunds = (transactions[success & transactions["kind"].eq("refund")]
           .groupby("order_id")["amount"].sum().rename("refund_amount"))

df = orders.rename(columns={"id": "order_id"})
df = df.merge(payments, on="order_id", how="left").merge(refunds, on="order_id", how="left")
df[["payment_amount", "refund_amount"]] = df[["payment_amount", "refund_amount"]].fillna(0)
df["is_valid"] = (df["cancelled_at"].isna()
                  & ~df["financial_status"].eq("voided")
                  & ~df["financial_status"].eq("pending"))
df["is_mismatch"] = ((df["payment_amount"].eq(0) & df["refund_amount"].gt(0))
                     | (df["financial_status"].eq("refunded") & df["refund_amount"].eq(0)))
df["is_revenue"] = df["is_valid"] & ~df["is_mismatch"]

# ------------------------------------------------------------
# 3. 商品级：每个商品属于哪个大类，每个订单里各大类占多少金额
# ------------------------------------------------------------
products = products.merge(cat_map[["product_type", "category", "subtype"]], on="product_type", how="left")
products["category"] = products["category"].fillna("其他")   # 品类为空的商品记为其他
products["subtype"] = products["subtype"].fillna("未填品类")
items = items.merge(products[["id", "category", "subtype"]].rename(columns={"id": "product_id"}),
                    on="product_id", how="left")
items["category"] = items["category"].fillna("其他")
items["subtype"] = items["subtype"].fillna("未填品类")
items["line_value"] = items["price"] * items["quantity"]

# 每个订单里各品类的金额占比（订单收款和退款按这个比例分到各品类）
line = items.groupby(["order_id", "category"])["line_value"].sum().reset_index()
line["share"] = line["line_value"] / line.groupby("order_id")["line_value"].transform("sum")
line = line[line["share"].notna()]   # 商品金额合计为 0 的订单（如 0 元订单）分不了，单独处理
CATEGORIES = list(dict.fromkeys(cat_map["category"]))

# 一单多规格：同一个商品在这个订单里有 2 个及以上不同规格
multi = (items.groupby(["order_id", "product_id"])["variant_id"].nunique()
         .groupby("order_id").max().ge(2).rename("is_multi_variant"))
df = df.merge(multi, on="order_id", how="left")
df["is_multi_variant"] = df["is_multi_variant"].fillna(False).astype(bool)


def r2(x):
    return None if x is None else round(float(x), 2)


def pct(a, b):
    return r2(a / b * 100) if b else None


# ------------------------------------------------------------
# 4. 算一个月：全店 + 各品类
# ------------------------------------------------------------
def compute_month(month):
    m = df[df["order_month"].eq(month)]
    valid = m[m["is_valid"]]
    rev = m[m["is_revenue"]]

    # 各品类收款、退款（按金额比例分摊）
    alloc = rev[["order_id", "payment_amount", "refund_amount"]].merge(line, on="order_id", how="left")
    alloc["category"] = alloc["category"].fillna("未分摊")   # 分不了的订单
    alloc["share"] = alloc["share"].fillna(1.0)
    alloc["gross"] = alloc["payment_amount"] * alloc["share"]
    alloc["refund"] = alloc["refund_amount"] * alloc["share"]
    by_cat = alloc.groupby("category")[["gross", "refund"]].sum()

    # 各品类的退款订单率：含这个品类的有效订单里，有退款的占多少
    vcat = valid[["order_id", "refund_amount"]].merge(line[["order_id", "category"]], on="order_id")
    cat_orders = vcat.groupby("category")["order_id"].nunique()
    cat_refunded = vcat[vcat["refund_amount"].gt(0)].groupby("category")["order_id"].nunique()

    cats = {}
    for c in CATEGORIES + (["未分摊"] if "未分摊" in by_cat.index else []):
        g = float(by_cat["gross"].get(c, 0.0))
        rf = float(by_cat["refund"].get(c, 0.0))
        n = int(cat_orders.get(c, 0))
        cats[c] = {"收款": r2(g), "退款": r2(rf), "净收入": r2(g - rf),
                   "订单数": n, "退款订单率": pct(int(cat_refunded.get(c, 0)), n)}

    gross, refund = float(rev["payment_amount"].sum()), float(rev["refund_amount"].sum())
    # 自检：各品类加起来 = 全店（允许几分钱舍入误差）
    assert abs(sum(v["收款"] for v in cats.values()) - gross) < 0.5, "品类收款加总对不上"

    mv = valid[valid["is_multi_variant"]]
    sv = valid[~valid["is_multi_variant"]]
    return {
        "有效订单数": int(valid["order_id"].nunique()),
        "收款": r2(gross),
        "退款": r2(refund),
        "净收入": r2(gross - refund),
        "客单价": r2((gross - refund) / rev["order_id"].nunique()) if len(rev) else None,
        "退款订单率": pct(int(valid["refund_amount"].gt(0).sum()), len(valid)),
        "品类": cats,
        "一单多规格": {"订单数": len(mv), "退款订单率": pct(int(mv["refund_amount"].gt(0).sum()), len(mv)),
                    "其他订单退款订单率": pct(int(sv["refund_amount"].gt(0).sum()), len(sv))},
    }


cur_p = pd.Period(MONTH, freq="M")
PREV, YOY = str(cur_p - 1), str(cur_p - 12)
first_month = pd.Period(df["created_at"].min(), freq="M")
has_yoy = pd.Period(YOY, freq="M") >= first_month

cur = compute_month(MONTH)
prev = compute_month(PREV)
yoy = compute_month(YOY) if has_yoy else None

notes = []
if has_yoy and (pd.Period(YOY, freq="M") - first_month).n + 1 <= 3:
    notes.append(f"去年同期（{YOY}）是开店第 {(pd.Period(YOY, freq='M') - first_month).n + 1} 个月，"
                 f"生意还在起步，基数较小，同比涨幅仅供参考")

if RULES["main_compare"] == "auto":
    compare = "yoy" if has_yoy and not notes else "prev"   # notes 非空 = 去年同月在起步期
else:
    compare = "yoy" if RULES["main_compare"] == "yoy" and has_yoy else "prev"
if compare == "prev" and notes:
    notes[0] += "；所以本月结论和上月比，和去年同月的对比放在表里做参考"
base, base_name, base_month = (yoy, "去年同月", YOY) if compare == "yoy" else (prev, "上月", PREV)

# ------------------------------------------------------------
# 5. 第 1 块：金额影响最大的几条变化
#    净收入变化 = 各品类收款变化之和 − 退款变化，所以候选就是「每个品类的收款变化」和「退款变化」，
#    它们加起来正好等于净收入变化，不会重复计算。按金额绝对值排序取前几条。
# ------------------------------------------------------------
candidates = []
for c in cur["品类"]:
    b = base["品类"].get(c, {"收款": 0.0})["收款"]
    candidates.append({"项目": f"{c}收款", "本月": cur["品类"][c]["收款"], base_name: b,
                       "对净收入的影响": r2(cur["品类"][c]["收款"] - b)})
candidates.append({"项目": "退款", "本月": cur["退款"], base_name: base["退款"],
                   "对净收入的影响": r2(-(cur["退款"] - base["退款"]))})
net_change = r2(cur["净收入"] - base["净收入"])
assert abs(sum(x["对净收入的影响"] for x in candidates) - net_change) < 0.5, "变化拆解对不上"
for x in candidates:
    x["方向"] = "增加净收入" if x["对净收入的影响"] > 0 else ("减少净收入" if x["对净收入的影响"] < 0 else "没有影响")
    x["占净收入变化的百分比"] = pct(x["对净收入的影响"], net_change)
    # 方向的说法由代码写好，模型照抄（试运行时模型写出「退款往反方向拉，少了…」，读起来像退款减少了）
    name = x["项目"].replace("收款", "")
    diff = r2(x["本月"] - x[base_name])
    more_less = "多了" if diff > 0 else "少了"
    if x["项目"] == "退款":   # 退款多了，净收入就少了，两个方向都写出来
        net_word = "少了" if x["对净收入的影响"] < 0 else "多了"
        x["说法"] = f"退款比{base_name}{more_less} {abs(diff)} 美元，净收入相应{net_word} {abs(x['对净收入的影响'])} 美元"
    else:
        x["说法"] = f"{name}的收款比{base_name}{more_less} {abs(diff)} 美元"
top_changes = sorted(candidates, key=lambda x: abs(x["对净收入的影响"]), reverse=True)[:RULES["top_n"]]

headline = {
    "比较对象": f"{base_name}（{base_month}）",
    "本月净收入": cur["净收入"], f"{base_name}净收入": base["净收入"],
    "净收入变化": net_change, "净收入变化百分比": pct(net_change, base["净收入"]),
    "方向": "上升" if net_change > 0 else ("下降" if net_change < 0 else "持平"),
    "影响最大的一项": top_changes[0]["项目"],
}

# ------------------------------------------------------------
# 6. 第 2 块：钱从哪类衣服来（按本月净收入排序）
# ------------------------------------------------------------
cat_table = []
for c, v in sorted(cur["品类"].items(), key=lambda kv: kv[1]["净收入"], reverse=True):
    row = {"品类": c, "本月净收入": v["净收入"], "占全店净收入百分比": pct(v["净收入"], cur["净收入"]),
           "比上月": r2(v["净收入"] - prev["品类"].get(c, {"净收入": 0})["净收入"])}
    if yoy:
        row["比去年同月"] = r2(v["净收入"] - yoy["品类"].get(c, {"净收入": 0})["净收入"])
    cat_table.append(row)

# 加购率：来看商品的人里，有多少加了购物车（2026-12-17 我定：只和本店上月比，不套行业数字）
traffic = pd.read_csv(RAW_DATA_DIR / "traffic.csv")
traffic["month"] = pd.to_datetime(traffic["date_day"]).dt.to_period("M").astype(str)
tm = traffic.groupby("month")[["product_detail_views", "product_adds_to_carts"]].sum()


def atc(month):
    if month not in tm.index:
        return None, None, None
    v, a = int(tm.loc[month, "product_detail_views"]), int(tm.loc[month, "product_adds_to_carts"])
    return v, a, pct(a, v)


v1, a1, r1 = atc(MONTH)
_, _, r0 = atc(PREV)
add_to_cart = {"商品浏览次数": v1, "加购次数": a1, "加购率": r1, "上月加购率": r0,
               "变化百分点": r2(r1 - r0) if r1 is not None and r0 is not None else None}
if add_to_cart["变化百分点"] is not None:
    d = add_to_cart["变化百分点"]
    add_to_cart["方向"] = "上升" if d > 0 else ("下降" if d < 0 else "持平")

# ------------------------------------------------------------
# 7. 第 3 块：退货专栏
#    先按 7 大类看退款金额，再下钻到修好拼写的小类看退款订单率
#    （小类订单太少时比例不可靠，少于 min_subtype_orders 单的不单独报）
# ------------------------------------------------------------
refund_by_cat = sorted(
    [{"品类": c, "退款金额": v["退款"], "占全店退款百分比": pct(v["退款"], cur["退款"]),
      "含该品类的订单数": v["订单数"], "退款订单率": v["退款订单率"]}
     for c, v in cur["品类"].items() if v["退款"] > 0],
    key=lambda x: x["退款金额"], reverse=True)

cur_valid = df[df["order_month"].eq(MONTH) & df["is_valid"]][["order_id", "refund_amount"]]
sub = (cur_valid.merge(items[["order_id", "category", "subtype"]].drop_duplicates(), on="order_id"))
sub_stat = sub.groupby(["category", "subtype"]).agg(
    订单数=("order_id", "nunique"),
    退款订单数=("refund_amount", lambda s: int(s.gt(0).sum())))
sub_stat = sub_stat[sub_stat["订单数"] >= RULES["min_subtype_orders"]].reset_index()
sub_stat["退款订单率"] = (sub_stat["退款订单数"] / sub_stat["订单数"] * 100).round(2)
sub_stat = sub_stat.sort_values("退款订单率", ascending=False)
refund_by_subtype = [{"小类": r.subtype, "所属大类": r.category, "含该小类的订单数": int(r.订单数),
                      "退款订单率": float(r.退款订单率)} for r in sub_stat.itertuples()]

mvs = cur["一单多规格"]
returns = {
    "本月退款合计": cur["退款"],
    "退款占收款百分比": pct(cur["退款"], cur["收款"]),
    "全店退款订单率": cur["退款订单率"],
    "上月退款订单率": prev["退款订单率"],
    "退款最多的品类": refund_by_cat[:3],
    "小类退款订单率": refund_by_subtype,
    "小类最少订单数": RULES["min_subtype_orders"],
    "一单多规格": {"订单数": mvs["订单数"], "退款订单率": mvs["退款订单率"],
                "其他订单退款订单率": mvs["其他订单退款订单率"],
                "是其他订单的几倍": r2(mvs["退款订单率"] / mvs["其他订单退款订单率"])
                if mvs["其他订单退款订单率"] else None},
}

# ------------------------------------------------------------
# 8. 第 4 块：老客回购（只输出人数和金额；名单只存在本机）
#    a. 本店的回购节奏：回头客一般在首单后多久回来（用历史数据算，给分层做依据）
#    b. 还没回购的客人按首单后天数分层，每层做不同的事
# ------------------------------------------------------------
month_end = cur_p.end_time
hist = df[df["is_valid"] & df["created_at"].le(month_end)].sort_values("created_at")
g = hist.groupby("customer_id")
first = g.agg(first_at=("created_at", "first"), n_orders=("order_id", "nunique"),
              first_value=("payment_amount", "first"))
order_no = hist.groupby("customer_id").cumcount()   # 每位客人的第几单（从 0 开始）
first["second_at"] = hist[order_no.eq(1)].set_index("customer_id")["created_at"]   # 第二单的时间
first["gap"] = (first["second_at"] - first["first_at"]).dt.days
first["days"] = (month_end - first["first_at"]).dt.days

# a. 回购节奏：只看首单在月底前 180 天以上的客人（给了他们足够长的时间回来，比例才公平）
old = first[first["days"] >= 180]
back180 = old[old["gap"].le(180)]
rhythm = {
    "统计范围": "首单在月底前 180 天以上的客人",
    "客人数": int(len(old)),
    "180天内回购的人数": int(len(back180)),
    "其中30天内回购的百分比": pct(int(back180["gap"].le(30).sum()), len(back180)),
    "其中60天内回购的百分比": pct(int(back180["gap"].le(60).sum()), len(back180)),
    "其中90天内回购的百分比": pct(int(back180["gap"].le(90).sum()), len(back180)),
}

# b. 分层
not_back = first[first["n_orders"].eq(1)]
tiers, tier_rows = [], []
for lo_d, hi_d, todo in RULES["repurchase_tiers"]:
    t = not_back[not_back["days"].between(lo_d, hi_d)]
    tiers.append({"首单后天数": f"{lo_d}~{hi_d}", "人数": int(len(t)),
                  "首单平均收款": r2(t["first_value"].mean()) if len(t) else None, "建议": todo})
    tier_rows.append(t.assign(分层=f"{lo_d}~{hi_d}天", 建议=todo))
all_lo, all_hi = RULES["repurchase_tiers"][0][0], RULES["repurchase_tiers"][-1][1]
targets = pd.concat(tier_rows)
repurchase = {
    "回购节奏": rhythm,
    "分层": tiers,
    "未回购总人数": int(len(targets)),
    "未回购客人首单平均收款": r2(targets["first_value"].mean()),
    "首单后天数范围": f"{all_lo}~{all_hi}",
}
LOCAL_DIR.mkdir(exist_ok=True)
targets.reset_index()[["customer_id", "first_at", "分层", "建议"]].to_csv(
    LOCAL_DIR / f"未回购名单_{MONTH}.csv", index=False, encoding="utf-8-sig")

# ------------------------------------------------------------
# 9. 下月动作：每条写清 对谁、做什么、什么时候、涉及金额；凡是推断，标「推断：因为……」
#    模板由我定，数字由代码填（模型不写动作）
# ------------------------------------------------------------
actions = []
best_cat = cat_table[0]["品类"]   # 本月净收入最多的品类，给「推本月卖得最好的品类」用
if targets is not None and len(targets):
    parts = "；".join(f"{t['首单后天数']} 天的 {t['人数']} 位{t['建议'].replace('本月卖得最好的品类', best_cat)}"
                      for t in tiers if t["人数"])
    actions.append(
        f"召回老客。对谁：首单后 {all_lo}~{all_hi} 天还没回购的 {repurchase['未回购总人数']} 位客人"
        f"（名单在本机 local_only 文件夹）；做什么：{parts}；什么时候：下月第一周；"
        f"涉及金额：他们首单平均 {repurchase['未回购客人首单平均收款']} 美元。"
        f"推断：因为本店回头客里有 {rhythm['其中90天内回购的百分比']}% 在首单后 90 天内回来，"
        f"过了 90 天还没回来的更可能需要优惠才会回来")
if refund_by_cat:
    t = refund_by_cat[0]
    hi_sub = [s for s in refund_by_subtype if s["所属大类"] == t["品类"]]
    sub_txt = (f"，其中 {hi_sub[0]['小类']} 的退款订单率最高（{hi_sub[0]['退款订单率']}%）" if hi_sub else "")
    actions.append(
        f"查退款。对谁：{t['品类']}{sub_txt}；做什么：看是哪几款在退、退款发生在下单后多久；"
        f"什么时候：下月第一周；涉及金额：本月{t['品类']}退了 {t['退款金额']} 美元，占全店退款的 {t['占全店退款百分比']}%")
ratio = returns["一单多规格"]["是其他订单的几倍"]
if ratio and ratio >= RULES["multi_variant_ratio"]:
    actions.append(
        f"抽查一单多规格订单。对谁：本月 {mvs['订单数']} 个同一款买了几个规格的订单；做什么：看是不是买几个尺码试穿再退；"
        f"什么时候：下月第一周；涉及数字：它们的退款订单率是 {mvs['退款订单率']}%，其他订单是 {mvs['其他订单退款订单率']}%。"
        f"推断：因为数据里没有退货原因，只能用这类订单当尺码问题的线索"
        + ("（单数少，先当线索看）" if mvs["订单数"] < RULES["min_sample"] else ""))
actions = actions[:3]

# ------------------------------------------------------------
# 10. 写出 metrics_v2.json（只有汇总数字，没有客户信息）
# ------------------------------------------------------------
metrics = {
    "month": MONTH, "prev_month": PREV, "yoy_month": YOY if has_yoy else None,
    "notes": notes,
    "headline": headline,
    "top_changes": top_changes,
    "categories": cat_table,
    "add_to_cart": add_to_cart,
    "returns": returns,
    "repurchase": repurchase,
    "actions": actions,
    # 第一节的总览表：只放 4 个核心指标（2026-12-17 我定：先给总览，不要一上来列品类）
    "overview": {k: {"本月": cur[k], base_name: base[k],
                     **({"变化": (cur[k] - base[k]) if k == "有效订单数" else r2(cur[k] - base[k]),
                         "变化百分比": pct(cur[k] - base[k], base[k])} if k != "退款订单率"
                        else {"变化百分点": r2(cur[k] - base[k])})}
                 for k in ["净收入", "有效订单数", "客单价", "退款订单率"]},
    "missing_data": "库存、成本毛利、折扣明细、退货原因数据里没有，本月报不涉及；补上后可以回答「该不该打折」「为什么退」",
    "definitions": {
        "有效订单数": "当月下单、未取消、非作废、非待付款的订单；已退款的保留",
        "客单价": "净收入 ÷ 计入收入的订单数",
        "退款订单率": "有成功退款的有效订单 ÷ 有效订单 × 100；变化用百分点表示",
        "净收入":"计入收入的订单的成功收款减成功退款；收款与退款记录对不上的订单不计入",
        "加购率": "加入购物车次数 ÷ 商品详情页浏览次数 × 100（全店每日合计）；只和本店上月比",
        "退款归属月份":"退款记在下单月（MVP 口径，之后改为退款月）",
        "品类": "把原始的 28 个品类合成 7 大类（见 category_map.csv）；连衣裙和半身裙合为裙装",
        "品类金额": "一个订单有多个品类时，订单的收款和退款按各商品金额比例分到各品类",
        "影响最大的变化": "净收入变化 = 各品类收款变化之和 − 退款变化；按金额绝对值排序",
        "一单多规格": "同一个商品在一个订单里买了 2 个及以上不同规格；因为数据里没有退货原因，用它当作「买几个尺码试穿再退」的线索，这是推断，不是确定的原因",
        "未回购": f"首单在月底前 {all_lo}~{all_hi} 天之间，到月底还没有第二个有效订单；按首单后天数分层，每层建议不同",
        "回购节奏": "只看首单在月底前 180 天以上的客人，算他们中 180 天内回购的人里，多少在 30/60/90 天内回来",
        "小类": "退货专栏下钻到修好拼写的原始小类；mini/midi/maxi 只写了长度，合为「裙（未注明连衣或半身）」；"
                f"订单少于 {RULES['min_subtype_orders']} 单的小类不单独报",
    },
}
OUTPUT_DIR.mkdir(exist_ok=True)
out = OUTPUT_DIR / "metrics_v2.json"
out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"已写出 {out}")
print(json.dumps({k: metrics[k] for k in ["headline", "top_changes", "actions"]}, ensure_ascii=False, indent=1))
