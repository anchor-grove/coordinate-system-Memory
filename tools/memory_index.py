#!/usr/bin/env python3
"""记忆的检索层。

md 是唯一那份源。这里建一份 SQLite 索引，随时能删了重建：rm memory_index.db
两路找：FTS5 的 BM25（找字面，中文逐字分词，两个字也命得中）+ bge-small-zh 向量（找近义），合起来排序。
向量相似度不到 MIN_SIM 的不要，不拿"最像"的那个充数；字面命中的再另加一档分。
字面加权按词算：两字以上才计数，单字不算——一个「脚」字会把满篇带它的段落都顶上来。
命中那句是谁说的也算钱：她：开头算全价，我自己的话打折——调试时我会把同一个词抄。
终端输出（ubuntu@、~/anchor$、Traceback、整块代码围栏）占得多的块，排名往下压：那是回显，不是话。
命中会记数，用得多的大分数往上抬一点。

衰退：久没被碰过的往下沉，三年沉到底（0.55 倍）。沉，不删——真问到那天照样翻得上来。
00-常驻 不沉，它每轮都在读。九十天内不沉。

    python3 memory_index.py build
    python3 memory_index.py search "她哭的时候"
    python3 memory_index.py stats
"""
import hashlib
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
V2 = ROOT / "memory_v2"
DB = ROOT / "memory_index.db"
MODEL = "BAAI/bge-small-zh-v1.5"
CHUNK_MAX = 500
MIN_SIM = 0.32

GRACE_DAYS = 90      # 九十天内不沉
HALF_DAYS = 540      # 此后半衰期：一年半掉一半
FLOOR = 0.55         # 沉到底也就是这个倍数，不消失

_NOISE_MARKS = ("ubuntu@", "~/anchor$", "Traceback (most recent", "site-packages", "brain.log")

_model = None
_tok = None

_WORD = re.compile(r"[A-Za-z0-9_]+")
_CJK = re.compile(r"[\u4e00-\u9fff]+")


def _conn():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def _tok_of(con):
    global _tok
    if _tok is None:
        r = con.execute("SELECT v FROM meta WHERE k='tok'").fetchone()
        _tok = r["v"] if r else "unicode61"
    return _tok


def _fts_text_of(tok, s):
    return s if tok == "trigram" else " ".join(list(s))


def _fts_text(con, s):
    return _fts_text_of(_tok_of(con), s)


def _rebuild_fts(con, tok):
    """换分词器：FTS 整张重灌。chunks 里的文本还在，向量不用重嵌。"""
    global _tok
    con.execute("DROP TABLE IF EXISTS chunks_fts")
    con.execute("CREATE VIRTUAL TABLE chunks_fts USING fts5(text, tokenize='%s')" % tok)
    for r in con.execute("SELECT id, text FROM chunks").fetchall():
        con.execute(
            "INSERT INTO chunks_fts(rowid, text) VALUES(?,?)",
            (r["id"], _fts_text_of(tok, r["text"])),
        )
    con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('tok', ?)", (tok,))
    _tok = tok
    con.commit()


def _init(con):
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS chunks(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL,
            ord INTEGER NOT NULL,
            text TEXT NOT NULL,
            h TEXT NOT NULL UNIQUE,
            hits INTEGER NOT NULL DEFAULT 0,
            last_hit TEXT
        );
        CREATE TABLE IF NOT EXISTS vecs(
            chunk_id INTEGER PRIMARY KEY,
            vec BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS meta(
            k TEXT PRIMARY KEY, v TEXT
        );
        """
    )
    try:
        con.execute("ALTER TABLE chunks ADD COLUMN created TEXT")
    except sqlite3.OperationalError:
        pass
    r = con.execute("SELECT v FROM meta WHERE k='built'").fetchone()
    if r:
        try:
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(r["v"])))
            con.execute("UPDATE chunks SET created=? WHERE created IS NULL", (stamp,))
        except (ValueError, TypeError):
            pass
    has = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='chunks_fts'"
    ).fetchone()
    if has is not None:
        # 老库是 trigram 分词：两个字的中文词命不中，换回逐字分词的 unicode61
        if _tok_of(con) == "trigram":
            _rebuild_fts(con, "unicode61")
        # 上面那条 UPDATE 会开一个写事务。不 commit，这个连接就一直占着写锁，
        # 别的连接（包括 anchor-brain）一碰就是 database is locked
        con.commit()
        return
    for tok in ("unicode61", "trigram"):
        try:
            con.execute(
                "CREATE VIRTUAL TABLE chunks_fts USING fts5(text, tokenize='%s')" % tok
            )
            con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('tok', ?)", (tok,))
            break
        except sqlite3.OperationalError:
            continue
    con.commit()


def _fts_query(con, q):
    q = q.replace('"', "")
    if _tok_of(con) == "trigram":
        grams = [q[i : i + 3] for i in range(len(q) - 2)]
        if not grams:
            return ""
        return " OR ".join('"%s"' % g for g in grams)
    toks = [c for c in q if not c.isspace()]
    if not toks:
        return ""
    return " OR ".join('"%s"' % c for c in toks)


def _q_tokens(q):
    """查询里的词：英文数字按整词，中文按 bigram。单字不算。"""
    toks = []
    for w in _WORD.findall(q):
        if len(w) >= 2:
            toks.append(w.lower())
    for run in _CJK.findall(q):
        if len(run) == 1:
            continue
        for i in range(len(run) - 1):
            toks.append(run[i : i + 2])
    return list(dict.fromkeys(toks))


def _split(text):
    """按空行切段，短的并、长的硬切。"""
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    out, buf = [], ""
    for para in paras:
        if len(para) > CHUNK_MAX:
            if buf:
                out.append(buf)
                buf = ""
            for i in range(0, len(para), CHUNK_MAX):
                out.append(para[i : i + CHUNK_MAX])
            continue
        if buf and len(buf) + len(para) + 2 > CHUNK_MAX:
            out.append(buf)
            buf = para
        else:
            buf = (buf + "\n\n" + para) if buf else para
    if buf:
        out.append(buf)
    return out


def _model_get():
    global _model
    if _model is None:
        from fastembed import TextEmbedding

        _model = TextEmbedding(MODEL)
    return _model


def _embed(texts):
    import numpy as np

    m = _model_get()
    return [np.asarray(v, dtype="float32") for v in m.embed(list(texts))]


def _age_days(stamp):
    if not stamp:
        return 0.0
    try:
        t = datetime.strptime(str(stamp)[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return 0.0
    return max(0.0, (datetime.now() - t).total_seconds() / 86400.0)


def _decay(path, last_hit, created):
    """久没被碰的往下沉。沉，不删。常驻层不沉。"""
    if path.startswith("00-常驻"):
        return 1.0
    d = _age_days(last_hit or created)
    if d <= GRACE_DAYS:
        return 1.0
    return max(FLOOR, 0.5 ** ((d - GRACE_DAYS) / HALF_DAYS))


def _noise(text):
    """终端回显占多大比例。那是贴给我的屏，不是话。"""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines:
        return 0.0
    # 整块或半块是代码围栏：贴的屏，不是话
    if text.count("```") >= 2:
        inner = text.split("```")[1]
        inner_lines = [l for l in inner.splitlines() if l.strip()]
        if len(inner_lines) / len(lines) >= 0.5:
            return 1.0
    hits = sum(
        1 for l in lines if l.startswith("$ ") or any(m in l for m in _NOISE_MARKS)
    )
    return hits / len(lines)


def _who_said(text, needle):
    """命中那句是谁说的。她说的算全价，我自己反复念的打折。"""
    n = (needle or "").lower()
    if not n:
        return 1.0
    for line in text.splitlines():
        s = line.strip()
        if n in s.lower():
            if s.startswith("她："):
                return 1.6
            if s.startswith("他："):
                return 0.7
            return 1.0
    return 1.0


def build(quiet=False):
    """增量：没变的不重算，新加的才嵌。"""
    con = _conn()
    _init(con)

    items = []
    if V2.exists():
        for p in sorted(V2.rglob("*.md")):
            rel = str(p.relative_to(V2)).replace("\\", "/")
            try:
                text = p.read_text(encoding="utf-8")
            except OSError:
                continue
            for i, ch in enumerate(_split(text)):
                # 带上块序号：同一份文件里两段一模一样的字，也不算撞
                h = hashlib.sha1((rel + "\n" + str(i) + "\n" + ch).encode("utf-8")).hexdigest()
                items.append((rel, i, ch, h))

    known = {r["h"]: r["id"] for r in con.execute("SELECT id, h FROM chunks").fetchall()}
    keep = {it[3] for it in items}

    stale = [known[h] for h in known if h not in keep]
    for cid in stale:
        con.execute("DELETE FROM vecs WHERE chunk_id=?", (cid,))
        con.execute("DELETE FROM chunks_fts WHERE rowid=?", (cid,))
        con.execute("DELETE FROM chunks WHERE id=?", (cid,))

    fresh = []
    new_stamp = time.strftime("%Y-%m-%d %H:%M")
    for rel, i, ch, h in items:
        if h in known:
            continue
        cur = con.execute(
            "INSERT INTO chunks(path, ord, text, h, created) VALUES(?,?,?,?,?)",
            (rel, i, ch, h, new_stamp),
        )
        cid = cur.lastrowid
        con.execute("INSERT INTO chunks_fts(rowid, text) VALUES(?,?)", (cid, _fts_text(con, ch)))
        fresh.append((cid, ch))

    if fresh:
        vecs = _embed([ch for _, ch in fresh])
        for (cid, _), v in zip(fresh, vecs):
            con.execute(
                "INSERT OR REPLACE INTO vecs(chunk_id, vec) VALUES(?,?)", (cid, v.tobytes())
            )

    con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES('built', ?)", (str(time.time()),))
    con.commit()
    total = con.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()["n"]
    if not quiet:
        print("chunks=%d 新增=%d 删=%d" % (total, len(fresh), len(stale)))
    return total


def _newest():
    newest = 0.0
    if not V2.exists():
        return 0.0
    for p in V2.rglob("*.md"):
        try:
            newest = max(newest, p.stat().st_mtime)
        except OSError:
            pass
    return newest


def is_stale():
    if not DB.exists():
        return True
    con = _conn()
    _init(con)
    r = con.execute("SELECT v FROM meta WHERE k='built'").fetchone()
    if not r:
        return True
    return _newest() > float(r["v"])


def search(query, k=8):
    q = (query or "").strip()
    if not q:
        return []
    con = _conn()
    _init(con)
    if is_stale():
        build(quiet=True)

    bm = {}
    fq = _fts_query(con, q)
    if fq:
        try:
            for r in con.execute(
                "SELECT rowid AS cid, bm25(chunks_fts) AS s FROM chunks_fts "
                "WHERE chunks_fts MATCH ? ORDER BY s LIMIT 80",
                (fq,),
            ):
                bm[r["cid"]] = -r["s"]
        except sqlite3.OperationalError:
            bm = {}

    sims = {}
    rows = con.execute("SELECT chunk_id, vec FROM vecs").fetchall()
    if rows:
        import numpy as np

        qv = _embed([q])[0]
        mat = np.stack([np.frombuffer(r["vec"], dtype="float32") for r in rows])
        sc = mat @ qv
        ids = [r["chunk_id"] for r in rows]
        for i in np.argsort(-sc)[:80]:
            s = float(sc[int(i)])
            if s < MIN_SIM:
                continue
            sims[int(ids[int(i)])] = s

    cand = set(bm) | set(sims)
    if not cand:
        return []

    def _n(d):
        if not d:
            return {}
        lo, hi = min(d.values()), max(d.values())
        span = (hi - lo) or 1.0
        return {kk: (vv - lo) / span for kk, vv in d.items()}

    nb, ns = _n(bm), _n(sims)

    # 字面加权：整串原样出现最重，其次看查询里的词覆盖了多少（单字不算）
    toks = _q_tokens(q)
    qlow = q.lower()
    lit = {}
    for c in cand:
        row = con.execute("SELECT text FROM chunks WHERE id=?", (c,)).fetchone()
        if not row:
            continue
        text = row["text"]
        low = text.lower()
        sc = 0.55 if (len(q) >= 2 and qlow in low) else 0.0
        if toks:
            sc += 0.30 * (sum(1 for t in toks if t in low) / len(toks))
        if sc:
            # 落在她的话里算全价，落在我自己反复念的话里打折
            needle = qlow if qlow in low else (toks[0] if toks else qlow)
            sc *= _who_said(text, needle)
        lit[c] = sc

    ranked = [
        (
            0.40 * nb.get(c, 0.0)
            + 0.45 * ns.get(c, 0.0)
            + (0.12 if c in bm else 0.0)
            + lit.get(c, 0.0),
            c,
        )
        for c in cand
    ]
    ranked.sort(reverse=True)

    out = []
    for s, cid in ranked[: k * 3]:
        r = con.execute(
            "SELECT id, path, ord, text, hits, last_hit, created FROM chunks WHERE id=?", (cid,)
        ).fetchone()
        if not r:
            continue
        score = (
            s
            * (1.0 + min(int(r["hits"] or 0), 10) * 0.01)
            * _decay(r["path"], r["last_hit"], r["created"])
            * (1.0 - 0.6 * _noise(r["text"]))
        )
        out.append((score, r))
    out.sort(key=lambda x: -x[0])
    picked = out[:k]

    now = time.strftime("%Y-%m-%d %H:%M")
    for _, r in picked:
        con.execute(
            "UPDATE chunks SET hits = hits + 1, last_hit = ? WHERE id = ?", (now, r["id"])
        )
    con.commit()
    return picked


def format_hits(picked):
    if not picked:
        return ""
    blocks = []
    for s, r in picked:
        blocks.append("[%s #%d]  (%.2f)\n%s" % (r["path"], r["ord"], s, r["text"][:700]))
    return "\n---\n".join(blocks)


def stats():
    con = _conn()
    _init(con)
    total = con.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()["n"]
    v = con.execute("SELECT COUNT(*) AS n FROM vecs").fetchone()["n"]
    top = con.execute("SELECT path, hits FROM chunks ORDER BY hits DESC LIMIT 5").fetchall()
    print("chunks=%d vecs=%d db=%.0fKB" % (total, v, DB.stat().st_size / 1024))
    for r in top:
        print("  %3d  %s" % (r["hits"], r["path"]))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "stats"
    if cmd == "build":
        build()
    elif cmd == "search":
        print(format_hits(search(" ".join(sys.argv[2:]), 8)))
    else:
        stats()
