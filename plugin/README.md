# 项目笔记与旧库迁移

每个项目共用一份当前笔记。页面、文本原件和附件保留稳定的 `wiki://` 引用。SQLite 记录引用、标题、说明和版本，正文和附件各存一份文件。跨会话变更提示只需要知道会话读过哪个版本，无需复制整个库。

## 已有知识库怎么升级

已经使用 `notes/<项目标识>/` 的 0.5.x 项目可沿用当前库。跨宿主传递短游标时，接收端也需要 0.5.3 或更新版本。

首次从旧存储切换时，会自动导入这个项目的旧库。**如果你有在用的库，建议先预览，再统一切换宿主。**

1. 退出使用旧代码的宿主，暂停该库的 gardener，备份原存储目录。这样复制期间不会漏掉另一个进程刚写入的修改。
2. 保持原来的项目绑定和存储目录。在新版 wiki-notes 源码根目录运行下方命令。若你的宿主单独设置了 `WIKI_NOTES_STORE`，给两条命令都加上 `--store "原存储目录"`。这里填的是整个 store，里面可能有 `engines` 和 `projects`。
3. 先运行带 `--check` 的一行，查看各项目目录标识、选中的旧库、条目数和文件字节数。再运行第二行，逐项目复制。已迁移的项目会显示 `unchanged`，你可以重复执行。

Windows PowerShell

```powershell
py -3 .\integrations\migrate.py --check
py -3 .\integrations\migrate.py
```

macOS / Linux

```sh
python3 integrations/migrate.py --check
python3 integrations/migrate.py
```

使用 npm 安装时，等价命令为 `wiki-notes migrate --check` 和 `wiki-notes migrate`。

4. 重新打开已更新的宿主。让 agent 读一条你知道的旧引用、一份附件和共享项目的 INDEX，核对内容后再恢复 gardener。迁移本身不调用模型。首次检查导入过内容的项目时，gardener 会把它视作待整理。

### 同一项目有多份旧库

按 R07、R01、R06 到 R02 的次序选择旧库。仅初始化过的空库会跳过。已发布的原件全部被删除时，保留清空后的状态，避免从更早的版本恢复失效笔记。预览中的 `other legacy stores left intact` 列出其余库。不同实验版本中相同的项目可能已有不同内容，所以不会自动合并。想选 R01 时，在第一次打开前给预览和迁移都加上 `--from-engine r01`。它会处理该 store 下所有有 R01 的项目。

可先把某一版导入独立目录，例如 `wiki-notes migrate --from-engine r01 --destination "D:\notes-r01"`。在测试宿主将 `WIKI_NOTES_STORE` 指向这个新目录即可核对。已存在的新版项目不会被另一版覆盖。

### 升级后的磁盘位置

升级前，R01 使用 `<store>/projects/<项目标识>/`，R02 至 R07 使用各自的引擎目录，例如 `<store>/engines/r07/projects/<项目标识>/`。迁移后，新版项目统一位于 `<store>/notes/<项目标识>/`。

```text
<store>/
├── config.json                  # 可选的用户级 shared_projects
├── engines/r07/projects/<id>/   # 旧库，迁移后保留
└── notes/<id>/
    ├── notes.sqlite3            # 引用、标题、版本、会话读取状态和可重建的 PDF 文本缓存
    ├── pages/                   # 页面和文本原件
    └── attachments/             # 二进制和 PDF 附件
```

Windows 新安装默认使用 `%LOCALAPPDATA%\wiki-notes`。只有旧的 `wiki-memory` 目录存在时，插件会继续使用旧目录。若宿主单独设置了 `WIKI_NOTES_STORE`，请将迁移工具的 `--store` 指向同一目录。

如果旧项目目录通过 Windows 目录联接（junction）放在其他磁盘，迁移会将内容复制到新版的 `notes/<id>/`。旧目录的联接不会自动应用到新目录。`migrate --check` 和正式迁移命令都会在复制联接目录或跨卷复制前显示真实源路径、目标路径、卷标识和待复制的字节数。警告不会暂停迁移。

要把新数据留在另一块盘，请在首次启动新版宿主之前用 `--destination` 指定那块盘上的新 store。先加 `--check` 核对，再去掉它运行。将宿主的 `WIKI_NOTES_STORE` 指向新 store，并按需复制根目录的 `config.json`。已在新版写入数据的项目应搬迁当前的 `notes/<id>/`，重新导入旧库会漏掉这些写入。

### 保留范围和回退

- 读取旧库当前发布的原件和可编辑对象，保留页面、手写 INDEX、来源标签、说明、附件文件名和媒体类型。若手写归档 INDEX 与工具编辑的 INDEX 同时存在，前者保留为单独的 `Legacy INDEX` 页面。旧项目地址和来源路径继续有效。
- 在同一存储卷的临时目录写入并逐文件回读比对，数据库关闭后整体改名发布到 `notes/<项目标识>/`。每个项目独立切换。复制失败时补齐报错的文件即可重试。预览只检查清单和大小，完整的字节比对发生在复制时。
- 不导入历史会话、已删除内容和实验引擎临时生成的阅读页。旧引用的 `?view=` 仍可解析，指向当前内容。删除后，已打开的会话也无法再通过工具读取它。
- 旧目录保持原样。回退时停用新版，切回原版代码和原来的存储设置即可。**新旧库之间没有双向同步**，回退后旧代码只看到切换前的内容。保留 `notes/` 即可在切回新版时继续使用新写入的内容。

## Python 与 JSONL

在仓库根目录运行以下示例，替换示例存储目录和项目名即可接入自己的项目。

```python
from plugin import WikiNotes

notes = WikiNotes("./example-store", "payments")
page = notes.request("create", title="退款", text="重试复用首次请求的幂等键。")
print(notes.request("search", query="退款", format="refs"))
print(notes.read(page["ref"])["text"])
preview = notes.batch([
    {"op": "edit", "ref": page["ref"], "expected_revision": page["revision"],
     "before": "首次请求", "after": "原请求"},
    {"op": "create", "kind": "source", "text": "同一笔退款应复用原请求的键。"},
], dry_run=True)
print(preview["items"])
print(notes.request("search", format="grouped", queries=["退款", "幂等键"], limit=2))
print(notes.read(page["ref"], max_chars=10))
```

也可启动 `python3 -B plugin/wiki_notes.py --store ./example-store --project payments`，每行输入一个 JSON 对象，每行返回一次结果。

```jsonl
{"op":"list","format":"details","structured":true}
{"op":"search","queries":["重试","退款"],"limit":5}
{"op":"read","ref":"INDEX.md"}
```

JSONL 的 `op="batch"`、`op="check"` 和各工具共用[同一套参数](../docs/usage.md#一次写入多页和来源)。外层 `ok` 表示请求处理成功，批量写还要检查 `result.ok`、`result.committed` 和每项状态。直接执行 Python 或 JSONL 时，附件路径相对于当前工作目录。通过宿主桥接时，相对于宿主的项目目录。

`WikiMemory` 仍为兼容导入名。旧版的 `engine=` 和 `--engine` 只在仓库的 `research/legacy` 中使用。默认字面搜索合并不同问题的命中，`format="details"` 可取首个片段。需要逐题分页时用 `format="passages"` 或 `format="grouped"`。`match="terms"` 对问题按词排序，默认返回 `passages`。INDEX 的 `text` 可以编辑，`preview` 给出最近添加的六个标题。工具和 JSONL 的目录默认每页 25 项，传 `limit` 可稳定获得 `items` 和 `next_cursor`，用 `cursor` 续读。[分页示例](../docs/usage.md#浏览大目录)。Python 的 `list_files()` 自动遍历所有页并返回引用数组。详见[工具、共享项目与媒体](../docs/usage.md)。
