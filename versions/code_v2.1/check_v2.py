# -*- coding: utf-8 -*-
"""
check_v2.py：月报第二版的自动核对（逻辑和 check.py 相同，换成第二版的文件和结构）

  A. 隐私：metrics_v2.json 和 report_v2.md 里都不能出现客户姓名或客户 ID；
     回购名单（含客户 ID）不能出现在模型能读到的 report_workspace 文件夹里
  B. 数字：报告里每个数字都必须能在 metrics_v2.json 里找到；
     提醒、下月动作、口径必须原样出现
  C. 格式：固定标题都在，没有残留的【】
自动核对之后，仍要我人工核对：有没有因果判断、结论挑得对不对。
用法：python check_v2.py
"""

import json
import re
import sys
from pathlib import Path

import pandas as pd

RAW_DATA_DIR = Path(r"C:\Users\heche\00000-project-2026\003_ecommerce_business_analysis\data\raw")
WORKSPACE = Path(__file__).parent / "report_workspace"

metrics_text = (WORKSPACE / "metrics_v2.json").read_text(encoding="utf-8-sig")
m = json.loads(metrics_text)
report = (WORKSPACE / "report_v2.md").read_text(encoding="utf-8-sig")
problems = []

# A. 隐私
customers = pd.read_csv(RAW_DATA_DIR / "customers.csv", dtype=str)
names = [n for n in customers["full_name"].dropna().str.strip().unique() if len(n) >= 2]
ids = [i for i in customers["id"].dropna().str.strip().unique() if len(i) >= 6]
for label, txt in [("metrics_v2.json", metrics_text), ("report_v2.md", report)]:
    if any(n in txt for n in names):
        problems.append(f"[隐私] {label} 里出现了客户姓名")
    if any(i in txt for i in ids):
        problems.append(f"[隐私] {label} 里出现了客户 ID")
if list(WORKSPACE.glob("*名单*")):
    problems.append("[隐私] 回购名单出现在 report_workspace 里，模型能读到")
print(f"A. 隐私检查：比对了 {len(names)} 个姓名、{len(ids)} 个客户 ID：",
      "未发现泄露" if not any(p.startswith("[隐私]") for p in problems) else "发现问题！")

# B. 数字和原样内容
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
allowed = {float(s.replace(",", "")) for s in NUMBER.findall(metrics_text)}
report_numbers = [float(s.replace(",", "")) for s in NUMBER.findall(report)]
for label, items in [("提醒", m.get("notes", [])), ("下月动作", m["actions"]),
                     ("口径", list(m["definitions"].values()))]:
    for t in items:
        if t not in report:
            problems.append(f"[缺{label}] 报告里没有原样写出：{t}")
for x in m["top_changes"]:
    if abs(x["对净收入的影响"]) not in report_numbers:
        problems.append(f"[缺数字] 报告里没有 {x['项目']} 的影响 {x['对净收入的影响']}")
unknown = sorted({n for n in report_numbers if n not in allowed})
for n in unknown:
    problems.append(f"[来源不明] 报告里的数字 {n} 在 metrics_v2.json 里找不到")
print("B. 提醒、动作、口径原样写入：",
      "是" if not any(p.startswith("[缺") for p in problems) else "否")
print(f"B. 报告里共 {len(report_numbers)} 个数字，来源不明的 {len(unknown)} 个")

# C. 格式
for heading in ["## 一、本月结论", "## 二、钱从哪类衣服来", "## 三、退货", "## 四、老客回购",
                "## 下月可以做的事", "## 口径说明"]:
    if heading not in report:
        problems.append(f"[格式] 缺少标题：{heading}")
if "【" in report or "】" in report:
    problems.append("[格式] 残留了模板记号【】")
print("C. 格式是否正确：", "是" if not any(p.startswith("[格式]") for p in problems) else "否")

print()
if problems:
    print("自动核对未通过：")
    for p in problems:
        print("  -", p)
    sys.exit(1)
print("自动核对通过。接下来请人工核对：有没有因果判断、结论挑得对不对。")
