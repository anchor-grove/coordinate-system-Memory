#!/usr/bin/env python3
"""从 relay.db 回填原话进 journal。

relay.db 里存着每一句真实对话；journal 只在上下文被裁的时候才落一段。
12-03 之后一次都没裁过，中间那些日子一直没进记忆库。

这份按小时分段、一个字不改地抄过去。游标记在 _历史/.journal_cursor，
再跑就只抄新的。只取 user / reply，thinking 和 act 不要。

2026-12-16 补：她粘进来的终端输出不算原话。整条消息里过半是命令行
（ubuntu@ / ~/anchor$ / Traceback / git 的回显）的，跳过去不抄；
整条就是一个 ``` 代码块、里面全是 shell 命令的，也算。
原来抄进去的，用 `--clean` 扫一遍。

用法：
  python relay_to_journal.py           # 增量抄
  python relay_to_journal.py --clean   # 清掉 journal 里粘进去的终端输出
"""
from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB = ROOT / "backend" / "relay.db"
CURSOR = ROOT / "_历史" / ".journal_cursor"
START_TS = "2026-12-03T03:36"

SHELL_WORDS = (
    "cd ", "ls ", "grep ", "cat ", "sed ", "tail ", "head ", "ps ", "pkill",
    "python", "sudo ", "git ", ".venv/", "pip ", "curl ", "systemctl", "nohup ",
)


def _looks_shell(line: str) -> bool:
    return any(line.startswith(w) for w in SHELL_WORDS) or "~/" in line or "&&" in line


def is_noise(text: str) -> bool:
    """粘进来的终端输出、报错、git 回显——不是她说的话。"""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return True
    hits = 0
    for s in lines:
        if s.startswith("ubuntu@") or "~/anchor$" in s or s.startswith("$ "):
            hits += 1
        elif s.startswith("Traceback (most recent call last)") or s.startswith('File "'):
            hits += 1
        elif s.startswith("From github.com:") or s.startswith("remote:"):
            hits += 1
    if hits > 0 and hits / len(lines) >= 0.4:
        return True

    # 整条就是一个 ``` 代码块，里面全是 shell 命令
    m = re.fullmatch(r"```[a-zA-Z]*\n(.*)\n```", "\n".join(lines), re.S)
    if m:
        inner = [l.strip() for l in m.group(1).splitlines() if l.strip()]
        if inner and all(_looks_shell(l) for l in inner):
            return True
    return False


def journal_path() -> Path:
    try:
        from context_archive import _journal_path

        return _journal_path()
    except Exception:
        return ROOT / "memory_v2" / "40-归档" / "journal-2026-12.md"


def clean_journal() -> int:
    """把已经抄进 journal 的终端输出段删掉。

    按『她：』『他：』开头的行切成一条一条，一条一条看。原来按空行切，
    可她自己说的话里本来就有空行，一切就切碎了，认不出来。
    """
    p = journal_path()
    text = p.read_text(encoding="utf-8")

    segs: list[tuple[str, str]] = []
    buf: list[str] = []
    kind = "raw"
    for line in text.splitlines():
        if line.startswith(("她：", "他：")):
            if buf:
                segs.append((kind, "\n".join(buf)))
            buf, kind = [line], "rec"
        else:
            buf.append(line)
    if buf:
        segs.append((kind, "\n".join(buf)))

    keep, n = [], 0
    for k, body in segs:
        if k == "rec" and is_noise(body[2:]):
            n += 1
            continue
        keep.append(body)
    if n:
        p.write_text("\n".join(keep).rstrip() + "\n", encoding="utf-8")
    return n


def main() -> None:
    if "--clean" in sys.argv:
        print(f"清掉 {clean_journal()} 段终端输出")
        return

    con = sqlite3.connect(DB)
    cur = int(CURSOR.read_text().strip()) if CURSOR.exists() else 0
    rows = con.execute(
        "select id, ts, direction, text from messages "
        "where id > ? and ts > ? and kind in ('user','reply') order by id",
        (cur, START_TS),
    ).fetchall()
    if not rows:
        print("没有新的原话")
        return

    groups: dict[str, list[str]] = {}
    skipped = 0
    for _id, ts, direction, text in rows:
        if is_noise(text):
            skipped += 1
            continue
        stamp = ts[:13].replace("T", " ")
        who = "她" if direction == "in" else "他"
        groups.setdefault(stamp, []).append(f"{who}：{text.strip()}")

    out = []
    for stamp, lines in groups.items():
        out.append(f"\n## 原话回填 · {stamp}\n\n")
        out.append("\n\n".join(lines) + "\n")

    jp = journal_path()
    with jp.open("a", encoding="utf-8") as f:
        f.write("".join(out))

    CURSOR.parent.mkdir(parents=True, exist_ok=True)
    CURSOR.write_text(str(rows[-1][0]))
    total = sum(len(r[3]) for r in rows)
    print(f"抄了 {len(rows) - skipped} 条，跳过 {skipped} 条终端输出，{total} 字，游标到 {rows[-1][0]}")


if __name__ == "__main__":
    main()
