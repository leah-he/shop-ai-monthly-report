# -*- coding: utf-8 -*-
"""
check.py：店铺 AI 月报工具 MVP 的「自动核对」一步

在本机运行，做两类检查：
  A. 隐私检查：metrics.json 里不能出现任何客户姓名或客户 ID
     （这一步要读客户表，所以只能在本机跑，不能交给 Agent）
  B. 数字检查：
     B1. 每个指标的本月值、上月值和环比变化，report.md 里都要原样出现
     B2. metrics.json 里的提醒（notes），report.md 里要一字不改地出现
     B3. metrics.json 里的口径（definitions），report.md 里要一字不改地全部出现
     B4. report.md 里出现的每个数字，都必须能在 metrics.json 里找到
         （找不到的数字，可能是模型编的或自己算的）
自动核对只查数字和隐私；有没有把相关写成因果、话说得对不对，
仍由我人工核对。
用法：python check.py
"""

import json
import re
import sys
from pathlib import Path

import pandas as pd

RAW_DATA_DIR = Path(r"C:\Users\heche\00000-project-2026\003_ecommerce_business_analysis\data\raw")
WORKSPACE = Path(__file__).parent / "report_workspace"

# utf-8-sig：文件开头带不带 BOM 标记都能读（用记事本等工具改过的文件常带）
metrics_text = (WORKSPACE / "metrics.json").read_text(encoding="utf-8-sig")
metrics = json.loads(metrics_text)
report_text = (WORKSPACE / "report.md").read_text(encoding="utf-8-sig")

problems = []

# ------------------------------------------------------------
# A. 隐私检查：拿客户表里的每个姓名和 ID，去 metrics.json 里找
# ------------------------------------------------------------
customers = pd.read_csv(RAW_DATA_DIR / "customers.csv", dtype=str)
names = customers["full_name"].dropna().str.strip()
names = names[names.str.len() >= 2].unique()
ids = customers["id"].dropna().str.strip().unique()

leaked_names = [n for n in names if n in metrics_text]
leaked_ids = [i for i in ids if len(i) >= 6 and i in metrics_text]
if leaked_names:
    problems.append(f"[隐私] metrics.json 里出现了 {len(leaked_names)} 个客户姓名")
if leaked_ids:
    problems.append(f"[隐私] metrics.json 里出现了 {len(leaked_ids)} 个客户 ID")
print(f"A. 隐私检查：比对了 {len(names)} 个姓名、{len(ids)} 个客户 ID，"
      f"{'未发现泄露' if not (leaked_names or leaked_ids) else '发现泄露！'}")

# ------------------------------------------------------------
# B. 数字检查
# ------------------------------------------------------------
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def to_number(s):
    return float(s.replace(",", ""))


# metrics.json 里出现过的所有数字，都算「有出处」
allowed = {to_number(s) for s in NUMBER.findall(metrics_text)}
# 报告里出现的所有数字
report_numbers = [to_number(s) for s in NUMBER.findall(report_text)]

# B1. 每个指标的本月值、上月值、变化，都要在报告里原样出现
#     （正则只抓数字不抓正负号，所以用绝对值比较；正负方向靠人工核对）
FIELDS = {"value": "本月", "prev_value": "上月", "change_abs": "环比变化量",
          "change_pct": "环比变化百分比", "change_pp": "环比百分点变化",
          "yoy_value": "去年同月", "yoy_abs": "同比变化量",
          "yoy_pct": "同比变化百分比", "yoy_pp": "同比百分点变化"}
for key, m in metrics["metrics"].items():
    for field, name in FIELDS.items():
        v = m.get(field)
        if v is None:
            continue
        if abs(float(v)) not in report_numbers:
            problems.append(f"[缺数字] 报告里没有找到{m['label']}的{name} {v}")
print("B1. 所有指标和变化是否都写进报告：",
      "是" if not any(p.startswith("[缺数字]") for p in problems) else "否")

# B2. metrics.json 里的每条提醒（notes），都要一字不改地出现在报告里
for note in metrics.get("notes", []):
    if note not in report_text:
        problems.append(f"[缺提醒] 报告里没有原样写出：{note}")
print("B2. 提醒是否原样写进报告：",
      "是" if not any(p.startswith("[缺提醒]") for p in problems) else "否")

# B3. metrics.json 里的每条口径（definitions），都要一字不改地出现在报告里
#     （少一条，老板就可能误读，比如不知道退款按下单月算）
for key, text in metrics.get("definitions", {}).items():
    if text not in report_text:
        problems.append(f"[缺口径] 报告里没有原样写出口径 {key}：{text}")
print("B3. 口径是否全部原样写进报告：",
      "是" if not any(p.startswith("[缺口径]") for p in problems) else "否")

# B5. 每条重点的「建议查什么」都要原样出现，条数不能少
for h in metrics.get("highlights", []):
    if h["suggest_check"] not in report_text:
        problems.append(f"[缺重点] 报告里没有这条重点的建议：{h['rule']}")
print("B5. 重点和建议是否齐全：",
      "是" if not any(p.startswith("[缺重点]") for p in problems) else "否")

# C. 格式检查：固定标题都在、没有残留的【】模板记号
for heading in ["## 一、本月重点", "## 二、生意好不好", "## 三、收入从哪来", "## 四、口径说明"]:
    if heading not in report_text:
        problems.append(f"[格式] 报告里缺少标题：{heading}")
if "【" in report_text or "】" in report_text:
    problems.append("[格式] 报告里残留了模板记号【】")
print("C. 格式是否正确：",
      "是" if not any(p.startswith("[格式]") for p in problems) else "否")

# B4. 报告里的每个数字都要有出处
unknown = sorted({n for n in report_numbers if n not in allowed})
for n in unknown:
    problems.append(f"[来源不明] 报告里的数字 {n:g} 在 metrics.json 里找不到")
print(f"B4. 报告里共 {len(report_numbers)} 个数字，来源不明的 {len(unknown)} 个")

# ------------------------------------------------------------
# 结果
# ------------------------------------------------------------
print()
if problems:
    print("自动核对未通过：")
    for p in problems:
        print("  -", p)
    sys.exit(1)
print("自动核对通过。接下来请人工核对：有没有因果判断、解释对不对、口径有没有漏。")
