#!/usr/bin/env python3
"""从 relay.db 回填原话进 journal。

relay.db 里存着每一句真实对话；journal 只在上下文被裁的时候才落一段。
12-03 之后一次都没裁过，中间那些日子一直没进记忆库。

这份按小时分段、一个字不改地抄过去。游标记在 _历史/.journal_cursor，
再跑就只抄新的。只取 user / reply，thinking 和 act 不要。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB = ROOT / "backend" / "relay.db"
CURSOR = ROOT / "_历史" / ".journal_cursor"
START_TS = "2026-12-03T03:36"


def journal_path() -> Path:
    try:
        from context_archive import _journal_path

        return _journal_path()
    except Exception:
        return ROOT / "memory_v2" / "40-归档" / "journal-2026-12.md"


def main() -> None:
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
    for _id, ts, direction, text in rows:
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
    print(f"抄了 {len(rows)} 条，{total} 字，游标到 {rows[-1][0]}")


if __name__ == "__main__":
    main()
