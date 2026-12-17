# -*- coding: utf-8 -*-
"""
write_report_v2.py：月报第二版的「解读」一步

分工：表格、「钱为什么多了」、提醒、下月动作、附录口径都由代码生成；
      模型只写三块结论（本月结论、品类、退货），而且必须照抄代码写好的「说法」。
输出：report_workspace/report_v2.md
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
# 2. 代码生成的部分
# ------------------------------------------------------------
def num(v, sign=False):
    if v is None:
        return "—"
    return f"+{v}" if sign and v > 0 else str(v)


def table(header, rows):
    return ("| " + " | ".join(header) + " |\n|" + "---|" * len(header) + "\n"
            + "\n".join("| " + " | ".join(r) + " |" for r in rows))


h = m["headline"]
base_name = "去年同月" if h["比较对象"].startswith("去年同月") else "上月"


def ov_change(v):
    if "变化百分点" in v:
        return f"{num(v['变化百分点'], True)}个百分点"
    return f"{num(v['变化'], True)}{v['单位']}（{num(v['变化百分比'], True)}%）"


overview_table = table(["指标", "本月", base_name, "变化"], [
    [k, f"{num(v['本月'])}{v['单位']}", f"{num(v[base_name])}{v['单位']}", ov_change(v)]
    for k, v in m["overview"].items()])

why = ""
if h.get("流量"):
    why = (f"**钱为什么多了（少了）：** {h['收款拆分']}。{h['流量']}。"
           + (f"{h['单日爆发']}。" if h.get("单日爆发") else "") + f"{h['流量推断']}。")

has_yoy = any("比去年同月（万美元）" in r for r in m["categories"])
cat_table = table(
    ["品类", "本月净收入（万美元）", "占全店", "比上月（万美元）"] + (["比去年同月（万美元）"] if has_yoy else []),
    [[r["品类"], num(r["本月净收入（万美元）"]), f"{num(r['占全店百分比'])}%", num(r["比上月（万美元）"], True)]
     + ([num(r.get("比去年同月（万美元）"), True)] if has_yoy else []) for r in m["categories"]])

rt = m["returns"]
# 模型那句已经写了本月退款、退款率和往月占比，这里只补上月退款率和往月退款的金额，不重复
refund_line = f"上月退款率是 {num(rt['上月退款率'])}%（上月退款里大部分来自更早的订单，见第一节）。" \
    if m["headline"].get("基数提醒") else f"上月退款率是 {num(rt['上月退款率'])}%。"
sub_table = table(["小类", "所属大类", "本月订单", "到月底已退（万美元）", "到月底退款率"], [
    [s["小类"], s["所属大类"], f"{s['本月订单数']}单", num(s["月底前已退（万美元）"]), f"{num(s['月底前退款率'])}%"]
    for s in rt["小类"]])
sub_intro = (f"按小类看，只算本月下单的订单（分子分母是同一批订单），到月底的退款率全店是 "
             f"{num(rt['本月订单月底前退款率'])}%；本月订单少于 {rt['小类最少订单数']} 单的小类不列，按退款率从高到低：")
mv = rt["一单多规格"]
if mv["样本够不够"]:
    multi_line = (f"一单多规格的订单本月 {mv['订单数']} 单，月底前已退款的比例 {num(mv['月底前已退款的比例'])}%，"
                  f"其他订单是 {num(mv['其他订单月底前已退款的比例'])}%（推断：数据里没有退货原因，用它当尺码问题的线索）。")
else:
    multi_line = f"一单多规格的订单本月只有 {mv['订单数']} 单，样本太少，不做判断。"

rp = m["repurchase"]
rh = rp["回购节奏"]
repurchase_line = (f"首单后 180 天内回购的客人里，{num(rh['30天内'])}% 在首单后 30 天内回来，{num(rh['60天内'])}% 在 60 天内，"
                   f"{num(rh['90天内'])}% 在 90 天内。现在首单后 30~180 天还没回来的有 {rp['未回购总人数']} 人：")
tier_table = table(["首单后天数", "还没回购", "首单平均（美元）", "建议"], [
    [t["首单后天数"], f"{t['人数']}人", num(t["首单平均收款（美元）"]), t["建议"]] for t in rp["分层"]])

parts = [f"# {m['month']} 店铺月报"]
parts += [f"> 提醒：{n}" for n in m.get("notes", [])]
parts += ["## 一、本月结论", overview_table, text["headline"]]
if why:
    parts.append(why)
alert_lines = []
if m.get("zero_alert"):
    alert_lines.append(f"> 提醒：{m['zero_alert']}")
if m.get("refund_alert"):
    alert_lines.append(f"> {'提醒' if m['refund_alert']['触发'] else '检查'}：{m['refund_alert']['说法']}")
if alert_lines:
    parts.append("\n>\n".join(alert_lines))
parts += [
    "## 二、钱从哪类衣服来", text["categories"], cat_table,
    "## 三、退货", text["returns"], refund_line,
    sub_intro, sub_table, multi_line,
    "## 四、老客回购", repurchase_line, tier_table, "名单只保存在本机，不进月报。",
    "## 下月可以做的事\n" + "\n".join(f"- {a}" for a in m["actions"]),
    "## 附录：口径说明\n" + "\n".join(f"- {k}：{v}" for k, v in m["definitions"].items())
    + f"\n- 没有的数据：{m['missing_data']}",
]
report = "\n\n".join(parts) + "\n"
(WORKSPACE / "report_v2.md").write_text(report, encoding="utf-8")
print(f"已写出 {WORKSPACE / 'report_v2.md'}")
