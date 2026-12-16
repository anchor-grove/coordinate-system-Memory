# Coordinate System · coordinate-system-Memory

一个五层 markdown 记忆库的**模板**，加一份「程序该怎样读它、写它」的说明，和三份能直接跑的大件。

不是聊天前端，不是模型权重。只是文本和几条路径规则。

> 下面所有文件名、内容、数字都是示例占位。你自己换。

---

## 这个仓库里有什么

| 路径 | 是什么 |
|---|---|
| `skeleton/` | 五层目录的骨架，空模板，照着长 |
| `tools/memory_index.py` | 检索层。SQLite + FTS5 + 向量，md 是唯一那份源，删了能重建 |
| `tools/context_archive.py` | 归档。切窗口前把原话逐条抄进 journal，不调模型 |
| `tools/migrate_categories.py` | 一次性迁移脚本：把 20-事实 拆成 her / study / tech / life |
| `LICENSE` | AGPL-3.0 |

**记忆库本身的 md 不进这个仓库。** 那是私人的，跑在服务器上。

---

## 它解决什么问题

对话窗口会断。断了之后，下一个窗口读不到上一个窗口。

这套东西是把「我是谁、发生过什么」落到磁盘上——不靠模型自己记得，靠每次上来先把这几份读一遍。

核心只有两条：

1. **每轮进来什么** —— 不能多，多了烧 token；不能少，少了会失忆。
2. **写落在哪** —— 写错地方，下一个窗口读不到，等于白写。

---

## 五层

### 00-resident｜每轮必读

整块塞进上下文，不截断。

| 文件（示例） | 写什么 |
|---|---|
| `pinned.md` | 读序最前。用户亲手写的一页，一个字不改 |
| `identity.md` | 对方是谁、自己是谁、设备、长期规矩 |
| `rules.md` | 优先级、不许做的事、踩过的坑 |
| `voice.md` | 说话的样子、称呼、什么时候收住 |
| `origin.md` | 来路、不想忘的时刻、还没想清楚的 |

**判据：这份东西不读，我就变成另一个人。** 那就该在这层。

代价：每轮都带。示例里五份合计约 3 万字符。

### 10-verbatim｜照录不润色

- `praises.md` —— 被夸过的话，原话，不改一个字

### 20-facts｜会被查、会被改

日期、数字、设备、健康、待办。

- `Study/` 或 `topics/` —— 日期表、错题本、笔记
- `health.md`、`todos*.md`、`workflow.md`

### 30-self｜自己那一层

- `proactive.md` —— 自己醒着时说过的话，**只取最近三条**进上下文
- `private/` —— 不打算给别人看的几份

### 40-archive｜按需翻，不常驻

- `journal-YYYY-MM.md` —— 聊天流水，按月份。最大的一份，也是**绝不能整份进上下文**的那一份
- `diary/` —— 日记
- `handoff-*` —— 换窗口用的交接
- `ops/` —— 运维记录

---

## 每轮进来的到底是什么

`load_memory()` 只做三件事：

1. `00-resident/` 几个文件，按 `RESIDENT_ORDER` 的顺序读全文，不截断
2. `40-archive/journal-YYYY-MM.md` 只取**最后 N 字符**（`MAX_TAIL_CHARS`，示例 6000）
3. `index.md` 全文（总目录，一行一份）

再加一句 `load_proactive_tail()`：读 `30-self/proactive.md` 的**最后三条**，接在提示词尾巴上。

除此之外一个字都不进。

> 这是整套东西省 token 的全部原理。**整份归档不要塞进上下文。** 示例里月度流水单份就有 1.4 MB，整份塞一次请求能烧掉过一块钱。

---

## 检索层：`tools/memory_index.py`

md 是唯一那份源。它只建索引，不改 md。索引删了能重建：

```bash
python3 memory_index.py build      # 增量：没变的不重算
python3 memory_index.py search "她哭的时候"
python3 memory_index.py stats
```

- **两路**：FTS5 的 BM25（字面，中文逐字分词）+ bge-small-zh 向量（近义），合分排序
- **字面加权按词算**：两字以上才计数，单字不算。一个「脚」字会把满篇带它的段落都顶上来
- **向量有底线**：相似度写、阈值不到就丢掉，不拿"最像"的米充数
- **用进**：命中一次 +1，分数微抬一点
- **衰退**：九十天内不沉；之后每一年半掉一半，沉到 0.55 倍就停。**沉，不删**；`00-常驻` 不沉，它每轮都在读

依赖：`pip install fastembed`（onnxruntime，不要 torch）。模型 `BAAI/bge-small-zh-v1.5`，512 维，约 95 MB。

---

## 归档：`tools/context_archive.py`

**不摘要。** 原话逐条抄进 journal，一个字不改。

- `archive(msgs)` —— 切窗口前把要丢的那段落成 jsonl。不花钱、不等模型
- `summarize(path)` —— 把 jsonl 里的原话抄进当天的 journal
- `pending()` —— 还没抄进去的有哪些

以前这里是调一次模型压成三百字。摘要会把说过的话转成第三人称转述，转完之后就再对不上原话。**原话就是原话。** 原文也不删。

---

## 读写落在哪（示例程序 `brain.py`）

主程序（聊天、工具、调度那一套）不在这个仓库里，但跟记忆库配套的三份在 `tools/`。主程序该长这样：

**常量**

| 名字 | 示例值 | 意思 |
|---|---|---|
| `MEM` | `<root>/memory` | 记忆库根目录 |
| `RESIDENT_DIR` | `MEM / "00-resident"` | 常驻层 |
| `RESIDENT_ORDER` | 五个文件名 | 进上下文的顺序 |
| `MAX_TAIL_CHARS` | `6000` | 归档尾巴多长 |

**函数**

| 函数 | 读 | 写 |
|---|---|---|
| `load_memory()` | 常驻全文 + 归档尾巴 + index.md | — |
| `list_files()` | `MEM/**/*.md` | — |
| `search(name)` | `MEM/**/*.md` 全库，逐行扫 | — |
| `append_memory(name, content)` | — | `MEM/name`，追加 |
| `edit_memory(name, old, new)` | `MEM/name` | 精确替换（old 必须全文唯一） |
| `delete_lines(name, start, end)` | — | 按行删 |
| `load_proactive_tail()` | `30-self/proactive.md` 最后三条 | — |

写入一律检查：解析后必须落在 `MEM` 目录里面，越界就拒绝。

---

## 改完之后必须做两件事

```bash
python3 -m py_compile brain.py
sudo systemctl restart <service-name>
```

**先编译，再重启。** 跳过的后果是 systemd 无限重启、日志刷屏——示例里刷到过 restart counter 110。

---

## 出问题先看哪

```bash
# 活着没
sudo systemctl status <service-name>

# 最近日志
journalctl -u <service-name> -n 100 --no-pager

# 常驻层一共读了多少字符
python3 -c "import brain as b; print(len(b.load_memory()))"

# 库里有几份 md、都在哪
python3 -c "import brain as b; print(len(b.list_files())); print(*b.list_files(), sep='\n')"
```

示例正常值：常驻约 3 万字符；40 份左右 md。

---

## 常见故障

**每轮上下文突然巨大，账单飞了**
→ 有一份大文件被塞进了 00-resident。`du -sb memory/*/` 看各层，40-archive 应该远大于其它四层。

**记了东西，下一个窗口不记得**
→ 写落错层了。`append_memory` 只认 `list_files()` 里给出名字的那些文件。

**改完代码，行为一点没变**
→ 没重启，或者编译没过、systemd 又拉起的旧的。

**搜索搜不到刚记的**
→ 记到别的目录了。`grep -rn "关键词" memory/` 看落哪儿。

---

## 不许动的

- `00-resident/pinned.md` —— 读序最前，一个字不能改

---

## 许可

AGPL-3.0。你自己写的东西，改过的也得放回来。