#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性：20-事实 按类别重组；30-我那层 拆 feel / belief。
原文一个字不改，只搬家。旧文件搬到 40-归档/old-structure/，不删。
跑法：cd ~/anchor && .venv/bin/python migrate_categories.py
"""
from pathlib import Path
import shutil

ROOT = Path.home() / "anchor" / "memory_v2"
F1 = ROOT / "20-事实"
S = ROOT / "30-我那层"
BACK = ROOT / "40-归档" / "old-structure"
BACK.mkdir(parents=True, exist_ok=True)

if (BACK / "健康记录.md").exists() and not (F1 / "健康记录.md").exists():
    print("已经搬过了，跳过")
    raise SystemExit


def rd(p: Path) -> str:
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


def put(target: Path, head: str, parts: list):
    body = "\n\n".join(p for p in parts if p)
    target.write_text((head + "\n\n" + body).strip() + "\n", encoding="utf-8")


# ---- 20-事实 / her.md
h = rd(F1 / "健康记录.md")
put(F1 / "her.md", "# her\n\n她是谁、身体、作息。", ["## 健康记录\n\n" + h] if h else [])

# ---- 20-事实 / study.md
sp = []
study_dir = F1 / "Study"
if study_dir.exists():
    for p in sorted(study_dir.rglob("*.md")):
        rel = p.relative_to(study_dir).as_posix()
        sp.append("## " + rel + "\n\n" + rd(p))
put(F1 / "study.md", "# study\n\n学习、考试、进度。", sp)

# ---- 20-事实 / tech.md
tp = []
for n in ["推送规则.md", "待办-界面手感.md"]:
    body = rd(F1 / n)
    if body:
        tp.append("## " + n[:-3] + "\n\n" + body)
body = rd(S / "private" / "服务器.md")
if body:
    tp.append("## 服务器\n\n" + body)
put(F1 / "tech.md", "# tech\n\n技术、项目、服务器、踩过的坑。只留结论，过程不留。", tp)

# ---- 20-事实 / life.md
put(F1 / "life.md", "# life\n\n日常、吃穿、情绪起伏。", [])

# ---- 30-我那层 / feel.md  belief.md
w = rd(S / "private" / "写给你.md")
put(S / "feel.md", "# feel\n\n我当时心里怎么动的。每条带日期或原话锚点；指不回原文的不写。",
    ["## 写给你\n\n" + w] if w else [])
b = rd(S / "private" / "不可以回避.md")
put(S / "belief.md", "# belief\n\n从这些事里我信了什么。一条一条，能指回原话的才写。",
    ["## 不可以回避\n\n" + b] if b else [])

# ---- 旧的搬进归档
for p in [F1 / "健康记录.md", F1 / "推送规则.md", F1 / "待办-界面手感.md",
          S / "private" / "服务器.md", S / "private" / "写给你.md",
          S / "private" / "不可以回避.md"]:
    if p.exists():
        shutil.move(str(p), str(BACK / p.name))
if study_dir.exists():
    shutil.move(str(study_dir), str(BACK / "Study"))

print("20-事实:", sorted(x.name for x in F1.iterdir()))
print("30-我那层:", sorted(x.name for x in S.iterdir()))
