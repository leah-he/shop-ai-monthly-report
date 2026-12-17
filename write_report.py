# -*- coding: utf-8 -*-
"""
write_report.py：店铺 AI 月报工具 MVP 的「解读」一步

分工：
  - 代码生成：标题、数字表格、提醒、「建议查什么」、收入拆解表、口径说明。
    这些都是固定内容，照抄 metrics.json 就行。
  - 模型生成：三块文字（重点各一句、收入从哪来、整体情况）。只有这里需要「写」。
做法：把写作要求（prompt_report.md）和 metrics.json 拼成一条消息交给 Hermes，
      Hermes 把那段文字直接回复出来，代码再把各部分拼成 report_workspace/report.md。
为什么这样分：试运行时，让模型写整份报告，它会改错固定标题、残留模板里的【】、
      漏掉后几条口径，有时还不保存文件。能由代码确定的部分就不交给模型，
      模型只做它擅长、也必须由它做的事：把数字说成老板听得懂的话。
用法：python write_report.py
"""

import json
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
WORKSPACE = HERE / "report_workspace"
HERMES = Path.home() / "AppData" / "Local" / "hermes" / "bin" / "hermes.exe"

prompt = (HERE / "prompt_report.md").read_text(encoding="utf-8-sig")
metrics_text = (WORKSPACE / "metrics.json").read_text(encoding="utf-8-sig")
metrics = json.loads(metrics_text)

# ------------------------------------------------------------
# 1. 让 Hermes 写解读段落
#    -Q --oneshot：只问一次，只输出最终回复
#    -t file：只给读写文件的工具，不给终端，它没法自己运行代码
#    --in report_workspace：工作目录是只放了 metrics.json 的文件夹
# ------------------------------------------------------------
message = f"{prompt}\n\n下面是 metrics.json 的全部内容：\n```json\n{metrics_text}\n```\n"
result = subprocess.run(
    [str(HERMES), "chat", "-Q", "--oneshot", "-t", "file",
     "--in", str(WORKSPACE), "-q", message],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
if result.returncode != 0:
    raise SystemExit(f"Hermes 运行失败：\n{result.stdout}\n{result.stderr}")

# 去掉 Hermes 自己附带的 session_id 行和空行，再按三个分隔标记切成三块
lines = [ln.strip() for ln in result.stdout.splitlines()
         if ln.strip() and not ln.startswith("session_id:")]
MARKERS = {"===重点===": "highlights", "===收入从哪来===": "bridge", "===整体情况===": "overall"}
blocks, current_block = {v: [] for v in MARKERS.values()}, None
for ln in lines:
    if ln in MARKERS:
        current_block = MARKERS[ln]
    elif current_block:
        blocks[current_block].append(ln)
missing = [k for k, v in MARKERS.items() if not blocks[v]]
if missing:
    raise SystemExit(f"模型的回复缺少这几块：{missing}\n原样输出如下：\n{result.stdout}")

# 重点：模型写的每一句，后面由代码接上「建议查什么」（照抄 metrics.json，模型不碰）
hl = metrics.get("highlights", [])
if hl and len(blocks["highlights"]) != len(hl):
    raise SystemExit(f"重点条数对不上：metrics.json 有 {len(hl)} 条，模型写了 "
                     f"{len(blocks['highlights'])} 句\n原样输出如下：\n{result.stdout}")
if hl:
    # 用「-」列表，不用「1. 2.」编号：编号里的数字会被 check.py 当成来源不明的数字
    highlights_md = "\n".join(
        # 只去掉模型自己加的列表记号（如「1. 」「- 」），不能用 lstrip 去数字：
        # 那样会把「0 元订单」开头的 0 也删掉（试运行时出过这个错）
        f"- {re.sub(r'^(\d+[.、)]\s*|[-*]\s+)', '', sentence)}\n  - 建议查：{h['suggest_check']}"
        for sentence, h in zip(blocks["highlights"], hl)
    )
else:
    highlights_md = blocks["highlights"][0]

# ------------------------------------------------------------
# 2. 代码生成固定部分，再把段落拼进去
# ------------------------------------------------------------
def num(v, sign=False):
    """数字原样写出，不做任何舍入；sign=True 时正数前加 +
    （注意：不能用 :g 格式，它会把 79236.65 截成 79236.6，check.py 抓出过这个错）"""
    s = str(v)
    return f"+{s}" if sign and v > 0 else s


def fmt_change(m, prefix):
    """把变化写成表格里的一格，例如 +313单（+47.64%）"""
    if f"{prefix}_pp" in m:
        return f"{num(m[prefix + '_pp'], True)}个百分点"
    if f"{prefix}_abs" in m:
        return f"{num(m[prefix + '_abs'], True)}{m['unit']}（{num(m[prefix + '_pct'], True)}%）"
    return "—"


def fmt_value(v, unit):
    return "—" if v is None else f"{num(v)}{unit}"


rows = []
for m in metrics["metrics"].values():
    rows.append(
        f"| {m['label']} | {fmt_value(m['value'], m['unit'])} "
        f"| {fmt_value(m['prev_value'], m['unit'])} | {fmt_change(m, 'change')} "
        f"| {fmt_value(m.get('yoy_value'), m['unit'])} | {fmt_change(m, 'yoy')} |"
    )

b = metrics["revenue_bridge"]
bridge_table = (
    "| 净收入环比变化 | 来自订单数变化 | 来自每单收款变化 | 来自退款变化 |\n|---|---|---|---|\n"
    f"| {num(b['净收入环比变化'], True)}美元 | {num(b['来自订单数变化'], True)}美元 "
    f"| {num(b['来自每单收款变化'], True)}美元 | {num(b['来自退款变化'], True)}美元 |"
)

parts = [
    f"# {metrics['month']} 店铺月报",
    "## 一、本月重点",
    highlights_md,
    "## 二、生意好不好",
    "| 指标 | 本月 | 上月 | 环比 | 去年同月 | 同比 |\n|---|---|---|---|---|---|\n" + "\n".join(rows),
]
parts += [f"> 提醒：{note}" for note in metrics.get("notes", [])]
parts.append("\n".join(blocks["overall"]))
parts += ["## 三、收入从哪来", bridge_table, "\n".join(blocks["bridge"])]
parts.append(
    "## 四、口径说明\n"
    + "\n".join(f"- {name}：{text}" for name, text in metrics["definitions"].items())
)

report = "\n\n".join(parts) + "\n"
(WORKSPACE / "report.md").write_text(report, encoding="utf-8")
print(f"已写出 {WORKSPACE / 'report.md'}")
