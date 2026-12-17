# -*- coding: utf-8 -*-
"""
write_report_v2.py：月报第二版（4 块结构）的「解读」一步

分工和第一版一样：表格、下月动作、口径由代码生成；模型只写三块结论（本月结论、品类、退货）。
老客回购只有人数和金额，代码直接写成一句话，不交给模型。
输出：report_workspace/report_v2.md（第一版的 report.md 保留，方便对比）
用法：python write_report_v2.py
"""

import json
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
WORKSPACE = HERE / "report_workspace"
HERMES = Path.home() / "AppData" / "Local" / "hermes" / "bin" / "hermes.exe"

prompt = (HERE / "prompt_report_v2.md").read_text(encoding="utf-8-sig")
metrics_text = (WORKSPACE / "metrics_v2.json").read_text(encoding="utf-8-sig")
m = json.loads(metrics_text)

# ------------------------------------------------------------
# 1. 让模型写三块结论
# ------------------------------------------------------------
message = f"{prompt}\n\n下面是 metrics_v2.json 的全部内容：\n```json\n{metrics_text}\n```\n"
result = subprocess.run(
    [str(HERMES), "chat", "-Q", "--oneshot", "-t", "file", "--in", str(WORKSPACE), "-q", message],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
if result.returncode != 0:
    raise SystemExit(f"Hermes 运行失败：\n{result.stdout}\n{result.stderr}")

lines = [ln.strip() for ln in result.stdout.splitlines()
         if ln.strip() and not ln.startswith("session_id:")]
MARKERS = {"===结论===": "headline", "===品类===": "categories", "===退货===": "returns"}
blocks, current = {v: [] for v in MARKERS.values()}, None
for ln in lines:
    if ln in MARKERS:
        current = MARKERS[ln]
    elif current:
        blocks[current].append(ln)
missing = [k for k, v in MARKERS.items() if not blocks[v]]
if missing:
    raise SystemExit(f"模型的回复缺少这几块：{missing}\n原样输出如下：\n{result.stdout}")
text = {k: "".join(v) for k, v in blocks.items()}

# ------------------------------------------------------------
# 2. 代码生成表格和固定句子
# ------------------------------------------------------------
def num(v, sign=False):
    """数字原样写出，不舍入；sign=True 时正数前加 +"""
    if v is None:
        return "—"
    return f"+{v}" if sign and v > 0 else str(v)


def table(header, rows):
    return ("| " + " | ".join(header) + " |\n|" + "---|" * len(header) + "\n"
            + "\n".join("| " + " | ".join(r) + " |" for r in rows))


h = m["headline"]
base_name = "去年同月" if h["比较对象"].startswith("去年同月") else "上月"

top_table = table(
    ["项目", "本月（美元）", f"{base_name}（美元）", "对净收入的影响（美元）", "占净收入变化"],
    [[x["项目"], num(x["本月"]), num(x[base_name]), num(x["对净收入的影响"], True),
      f"{num(x['占净收入变化的百分比'])}%"] for x in m["top_changes"]])

has_yoy = any("比去年同月" in r for r in m["categories"])
cat_header = ["品类", "本月净收入（美元）", "占全店", "比上月（美元）"] + (["比去年同月（美元）"] if has_yoy else [])
cat_table = table(cat_header, [
    [r["品类"], num(r["本月净收入"]), f"{num(r['占全店净收入百分比'])}%", num(r["比上月"], True)]
    + ([num(r.get("比去年同月"), True)] if has_yoy else []) for r in m["categories"]])

rt = m["returns"]
refund_table = table(
    ["品类", "退款（美元）", "占全店退款", "含该品类的订单", "退款订单率"],
    [[r["品类"], num(r["退款金额"]), f"{num(r['占全店退款百分比'])}%", f"{r['含该品类的订单数']}单",
      f"{num(r['退款订单率'])}%"] for r in rt["退款最多的品类"]])
mv = rt["一单多规格"]
multi_line = (f"一单多规格的订单本月有 {mv['订单数']} 单，退款订单率 {num(mv['退款订单率'])}%；"
              f"其他订单是 {num(mv['其他订单退款订单率'])}%。"
              "（推断依据：数据里没有退货原因，所以用「同一款买了几个不同规格」当作尺码问题的线索；"
              "这是推断，不是确定的原因。）")

subtype_table = table(
    ["小类", "所属大类", "含该小类的订单", "退款订单率"],
    [[s["小类"], s["所属大类"], f"{s['含该小类的订单数']}单", f"{num(s['退款订单率'])}%"]
     for s in rt["小类退款订单率"]])

rp = m["repurchase"]
rh = rp["回购节奏"]
repurchase_line = (f"本店的回购节奏：{rh['统计范围']}有 {rh['客人数']} 位，其中 {rh['180天内回购的人数']} 位在 180 天内回购；"
                   f"这些回头客里，{num(rh['其中30天内回购的百分比'])}% 在 30 天内回来，"
                   f"{num(rh['其中60天内回购的百分比'])}% 在 60 天内，{num(rh['其中90天内回购的百分比'])}% 在 90 天内。")
tier_table = table(
    ["首单后天数", "还没回购的人数", "首单平均收款（美元）", "建议"],
    [[t["首单后天数"], f"{t['人数']}人", num(t["首单平均收款"]), t["建议"]] for t in rp["分层"]])
tier_note = f"一共 {rp['未回购总人数']} 人，名单只保存在本机，不进月报。"

basic = m["basic"]
basic_header = ["指标", "本月", "上月"] + (["去年同月"] if "去年同月" in basic["净收入"] else [])
units = {"有效订单数": "单", "净收入": "美元", "退款订单率": "%"}
basic_table = table(basic_header, [
    [k, *[f"{num(v[c])}{units[k]}" for c in basic_header[1:]]] for k, v in basic.items()])

parts = [f"# {m['month']} 店铺月报"]
parts += [f"> 提醒：{n}" for n in m.get("notes", [])]
parts += [
    "## 一、本月结论", text["headline"], top_table,
    "## 二、钱从哪类衣服来", text["categories"], cat_table,
    "## 三、退货", text["returns"],
    f"退款订单率 {num(rt['全店退款订单率'])}%，上月是 {num(rt['上月退款订单率'])}%。退款最多的三类：",
    refund_table,
    f"往下细分到小类（订单少于 {rt['小类最少订单数']} 单的小类不单独列），按退款订单率从高到低：",
    subtype_table, multi_line,
    "## 四、老客回购", repurchase_line, tier_table, tier_note,
    "## 下月可以做的事\n" + "\n".join(f"- {a}" for a in m["actions"]),
    "## 附：基础指标\n" + basic_table,
    "## 口径说明\n" + "\n".join(f"- {k}：{v}" for k, v in m["definitions"].items())
    + f"\n- 没有的数据：{m['missing_data']}",
]
report = "\n\n".join(parts) + "\n"
(WORKSPACE / "report_v2.md").write_text(report, encoding="utf-8")
print(f"已写出 {WORKSPACE / 'report_v2.md'}")
