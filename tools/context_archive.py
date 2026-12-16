#!/usr/bin/env python3
"""上下文归档：切窗口之前，把要丢掉的那段原话抄进 journal，不压摘要。

  archive(msgs)        先落盘成 jsonl。不花钱、不等模型，切之前随手存
  summarize(path)      把 jsonl 里的原话逐条抄进当天的 journal，一个字不改

2026-12-16 改：原来这里是调一次模型压成三百字。摘要会把说过的话转成第三人称
转述，转得过之后就找不回原话了。这条是她定的——不摘要，原话直接进归档。

原文不删。删了就没处对了。

2026-12-16 晚再改：journal 在 memory_v2/40-归档/ 底下，不在 memory_v2 根上。
原来 _journal_path() 拼的是 MEM/journal-*.md，一头写到了根目录去了。
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARCHIVE_DIR = ROOT / "_历史" / "上下文归档"
MEM = Path(os.environ.get("MEMORY_DIR") or (ROOT / "memory_v2"))
JOURNAL_DIR = MEM / "40-归档"

API_BASE = os.environ.get("LLM_API_BASE", "https://api.deepseek.com").rstrip("/")
API_KEY = os.environ.get("LLM_API_KEY", "")
MODEL = os.environ.get("LLM_MODEL", "deepseek-flash")

CHUNK = 200          # 一个归档文件最多放多少条消息


def journal_name() -> str:
    now = datetime.now()
    half = "a" if now.day <= 15 else "b"
    return f"journal-{now.strftime('%Y-%m')}{half}.md"


def _journal_path() -> Path:
    JOURNAL_DIR.mkdir(parents=True, exist_ok=True)
    month = f"journal-{datetime.now().strftime('%Y-%m')}.md"
    for n in (journal_name(), month):
        p = JOURNAL_DIR / n
        if p.exists():
            return p
    return JOURNAL_DIR / month


def archive(msgs: list, tag: str = "") -> list[Path]:
    """把要被切掉的对话按 CHUNK 条一段落盘。只认 role/content。"""
    if not msgs:
        return []
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out = []
    for i in range(0, len(msgs), CHUNK):
        part = msgs[i : i + CHUNK]
        name = f"{stamp}-{i // CHUNK + 1:02d}{('-' + tag) if tag else ''}.jsonl"
        p = ARCHIVE_DIR / name
        with p.open("w", encoding="utf-8") as f:
            for m in part:
                if (m.get("role") or "user") not in ("user", "assistant"):
                    continue
                content = m.get("content")
                if isinstance(content, list):
                    content = "\n".join(
                        b.get("text", "") if isinstance(b, dict) else str(b) for b in content
                    )
                f.write(
                    json.dumps(
                        {"role": m.get("role") or "user", "content": content or ""},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        out.append(p)
    return out


def _post(body: dict, timeout: int = 300) -> dict:
    req = urllib.request.Request(
        API_BASE + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def summarize(path: Path) -> str:
    """把归档里的原话逐条抄进 journal。不调模型，不改一个字。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    out = []
    for line in lines:
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        c = (m.get("content") or "").rstrip()
        if not c.strip():
            continue
        out.append(("她：" if role == "user" else "他：") + c)

    if not out:
        return ""

    body = "\n\n".join(out)
    head = (
        f"\n\n## 原话 · {path.stem}\n\n"
        f"> 原样抄的，一条没压\n\n"
        f"{body}\n"
    )
    with _journal_path().open("a", encoding="utf-8") as f:
        f.write(head)
    return body


import re as _re

KEEP_DAYS = 30
ANCHOR_WORDS = ("吵架", "表白", "爱你", "答应", "约定", "规矩", "生病", "第一次")

_SUM_RE = _re.compile(r"\n+## 归档摘要 · (\d{8})-\S*?.*?(?=\n+## |\Z)", _re.S)


def prune_summaries(keep_days: int = KEEP_DAYS) -> int:
    """不删了。以前会按天数删掉旧摘要，现在归档里全是原话，删就是删记忆。"""
    return 0


def pending() -> list[Path]:
    if not ARCHIVE_DIR.exists():
        return []
    jp = _journal_path()
    done = jp.read_text(encoding="utf-8") if jp.exists() else ""
    return [p for p in sorted(ARCHIVE_DIR.glob("*.jsonl")) if p.stem not in done]


if __name__ == "__main__":
    todo = pending()
    if not todo:
        print("没有待归档的原话")
    for p in todo:
        s = summarize(p)
        print(f"{p.name} -> {len(s)} 字")
