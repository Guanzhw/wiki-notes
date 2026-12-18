# wiki-notes 使用指南

项目内子目录和同一 Git 仓库的 worktree 默认共享记忆，独立克隆各自保存。非 Git 项目按宿主绑定的项目目录区分。要让多个克隆有意共享记忆，可以为它们设置相同的 `WIKI_NOTES_PROJECT`。设置 `WIKI_NOTES_STORE` 为同一个绝对目录可指定本地存储位置。如果已用 Python 示例写过记忆，把这两个变量分别设为当时的 `--project` 值和 `--store` 路径即可读回。默认使用当前用户的数据目录，不需要另行启动服务或为记忆引擎配置模型。

宿主具体版本、索引何时重新注入、安装验证与卸载方式见 [OpenCode](../integrations/opencode/README.md)、[Codex CLI](../integrations/codex/README.md)、[Pi](../integrations/pi/README.md)。引擎接口见 [Python 与 JSONL](../plugin/README.md)，评测依据见 [七轮实验结果](https://github.com/Guanzhw/wiki-notes/blob/main/RESULTS.md)。

升级旧库前可[预览迁移和回退步骤](../plugin/README.md)。页面、原件和附件共用当前状态。调用 `wiki_delete(ref)` 删除条目后，所有会话的下一次工具读取都反映删除结果。已经进入模型上下文的文字仍然存在。读写逻辑引用可以使用反斜杠以及库内的 `.`、`..`。

### Agent 工具

三个宿主都提供 `wiki_list`、`wiki_search`、`wiki_read`、`wiki_create`、`wiki_edit` 和 `wiki_delete`。宿主在会话启动及压缩后自动准备 INDEX，并在后续请求中提供已变更的可编辑 INDEX。

用 `wiki_create(text=...)` 建立可持续修订的知识页，用 `wiki_create(kind="source", text=...)` 原样归档依据。相同字节的文本原件复用已有引用。旧来源链接可以继续读取、编辑和删除。附件通过同一个创建工具保存。

### 从目录到原文

会话开始时先显示本项目的导航和最近添加的六个条目标题。`Shared projects` 单独列出共享项目的名称、用途和模式，随后展开设为 `index` 的项目导航。

- `wiki_list()` 默认按创建顺序列出最多 25 项，首页第一项为 INDEX。默认的 `details` 提供标题、说明、类型和引用，`format="refs"` 只列引用。大型库优先用 INDEX 和 `wiki_search` 定位内容。
- `wiki_read(ref="INDEX.md")` 返回可编辑的 `text` 和自动生成的标题预览 `preview`。行号引用如 `INDEX.md#L2` 只针对手写正文。旧接口中的 `directory` 和 `archive_index` 已移除，浏览完整目录请用 `wiki_list` 翻页。
- `wiki_search(queries=["残差分支", "Peri-LN", "Mix-LN"])` 按字面内容匹配任一关键词，忽略大小写。同一引用只返回一次，默认列出全部命中的 `ref`、`title` 和 `matched_queries`。命中附件正文时，用 `wiki_read(ref=hit.match_ref)` 直达首个匹配页或行。原件引用仍为 `hit.ref`。
- `wiki_search(queries=["BF16", "loss spike"], limit=5, format="details")` 只看前五条，附带元数据和首个匹配片段。批量检索先按命中的不同词数降序排列。覆盖词数相同时，优先看标题或文件名是否精确匹配，再看标题或文件名、说明各命中多少词。重复关键词、大小写变体和正文中重复出现的词都不会提高排名。
- `wiki_search(queries=["Peri-LN"], format="refs")` 只返回引用数组，可直接交给 `wiki_read(refs=...)`。不传 `limit` 就不截断。单词检索 `wiki_search(query="Peri-LN")` 和多词检索使用相同的排序、去重和输出格式。默认 `compact`，需要片段和元数据可用 `details`。
- `wiki_read(refs=[ref1, ref2, ref3])` 按给定顺序返回各篇内容。失效引用在对应位置返回 `error`，其他有效条目仍可读取。可以混用不同项目的完整引用。

### 浏览大目录

先调用 `wiki_list(project="payments", limit=25)`。响应中的 `items` 是本页条目。把 `next_cursor` 原样传给下一次调用的 `cursor`，保持项目和格式不变，直到 `next_cursor` 为 `null`。可按需调大或调小 `limit`。

指定 `limit` 或 `cursor` 时始终返回上述对象，适合脚本使用。两个参数都省略时，能在一页内列完的小库仍返回原数组，大库返回分页对象。翻页读取当前目录，改名不会改变顺序，删除已读条目不会跳过下一条。

### 自动整理

在 Codex CLI、OpenCode 或 Pi 中，直接告诉当前 agent「整理退款重试相关的笔记」。如果它在处理别的任务时碰到相互矛盾、重复或需要合起来理解的页面，也可以围绕那个问题整理。首次索引和压缩后的索引都附有一个说明入口，agent 通过 `wiki_read(ref="wiki-notes://guides/gardener")` 按需展开。也可以启用独立时钟。先在目标项目装好一个宿主集成，再运行下面的命令。示例选择每 60 分钟检查一次；启动时也会检查一次。开启后即使所有交互会话都已关闭，也能自己触发。

```sh
python3 "$HOME/wiki-notes/integrations/gardener.py" --project "$PWD" --host pi --every-minutes 60
```

保持这个进程运行，或把去掉 `--every-minutes 60` 的单次命令交给系统定时器。用于无人值守时采用绝对路径，并提供同一用户的宿主登录、工具授权、项目和存储配置。可选 `--host codex`、`--host opencode`，以及 `--executable`、`--model`。本地检查已更改的项目才启动新的宿主会话，模型调用使用该宿主的账户；无变化时仅做本地查询。同一库同时只运行一个 gardener。保留上次成功检查时的输入版本，整理期间的并发写入和园丁自己的修改会在下一次检查时复核；宿主失败则下个周期再试。停止时钟会阻止新的检查，已经启动的整理会话持锁直至结束。宿主退出后，调度器还会核对 wiki 查询和写入回执，再推进检查点。任何写入失败或冲突都会让本轮留待下次复核。常驻进程退出后停止检查，需要跨重启运行时交给系统服务。

使用无人值守的 Codex 时，需要先信任该项目并为 wiki 工具配置非交互式批准。若希望自动批准该 MCP 服务的所有笔记工具，可在项目 `.codex/config.toml` 已有的 `[mcp_servers.wiki_notes]` 段内设置 `default_tools_approval_mode = "approve"`。重新运行安装器会重建该段。若同一用户希望所有使用此服务名的项目信任这些工具，也可将该选项放在用户的 Codex 配置中。

例如两页分别说明重试沿用旧键、独立补偿生成新键。核对依据后，可以在现有主题页补上区分两者的条件，保留各服务的例外，让索引链接到该页。若现有页面已经足够，整理可以直接结束。详见[给 agent 的整理说明](../plugin/gardener.md)。

### 维护页面和媒体

模型可以把经常变化的项目约定写成页面，再把入口写入 INDEX。比如在 OpenCode、Codex 或 Pi 中依次调用：

1. `wiki_create(title="退款约定", text="重试复用幂等键。")` 返回稳定的 `ref`。
2. `wiki_edit(ref=ref, before="复用幂等键", after="复用首次请求的幂等键")` 修改唯一匹配的文字。传 `field="title"` 可改名，已有链接仍有效。并发修改碰到同一处时，工具返回当前内容，供 agent 重读并决定如何合并。
3. 需要组织主题时，读取 `INDEX.md`，再用 `wiki_edit(ref="INDEX.md", before=..., after=...)` 修改 `text` 中的唯一片段。初次写入空导航时使用 `before=""`。目录跟随页面的增删、改名和说明变更，清空导航后仍可使用。读过的本项目对象有新版本或被删除时，宿主会给出提示。
4. `wiki_create(attachment_path="docs/退款时序.png", description="客户端与网关的重试顺序")` 将原始文件存入本地库。另一个会话可用 `wiki_search(media_type="image/*", query="网关")` 找到引用，然后用 `wiki_read(ref=ref)` 取回。图片、音视频按标题、文件名和说明搜索。文本附件和 PDF 还可搜索正文。
5. `wiki_read(ref=ref+"#xywh=0,0,100,80")` 返回原图与区域坐标。音视频可用 `#t=1,3` 标注时间范围。插件不执行裁剪或转录。

通用 MCP 可传图片、音频及二进制资源。Codex CLI 和 Pi 支持图片，音视频返回说明。OpenCode 2 交付文件块，实测 OpenAI-compatible 路径对 WAV 与 MP4 只送达文本。OpenCode 1 只交付文字。模型能否理解图片取决于宿主和模型。

### 阅读 PDF 和文本附件

已有附件沿用原来的 `ref`。无需重新导入或把提取结果另存成笔记。Codex 安装器的 `--image-only-media` 可以保留。

| 传给 agent 的调用示例 | 结果 |
|---|---|
| `wiki_read(ref=pdf_ref)` | 提取整份 PDF 的文字，保留页面分隔，不渲染图片 |
| `wiki_read(ref=pdf_ref+"#page=14")` | 仅物理第 14 页的文字和 PNG。页码从 1 开始，可能与印刷页码不同。OpenCode 1 仅返回文字 |
| `wiki_read(ref=csv_ref+"#L2-L4")` | 读取第 2 到 4 行。TXT、Markdown、JSON、常见代码文件等也可以按行读取 |
| `wiki_read(refs=[pdf_ref+"#page=14", csv_ref+"#L2"])` | 按引用顺序交付各项结果。无效页码只影响该项 |

**只有 PDF 需要外部工具。** 提取文字可以用 Xpdf 或 Poppler 的 `pdftotext`，页面图片使用 Poppler 的 `pdftoppm`。两者可以来自不同安装目录。插件直接读取已归档的文件，兼容只接受文件名输入的 Xpdf 4.00。

在运行插件的机器上用 `pdftotext -v` 和 `pdftoppm -v` 检查版本。Windows 可在 PowerShell 用 `Get-Command pdftotext,pdftoppm` 查看路径。缺少工具时可安装 Poppler，确保宿主的 PATH 包含程序所在目录后重启宿主。macOS 可用 `brew install poppler`，Debian 或 Ubuntu 可用 `apt install poppler-utils`。

只有 `pdftotext` 时可以提取文字，只有 `pdftoppm` 时可指定页码看图。部分成功会说明缺少的工具。扫描件可按页看图，插件不做 OCR。文本附件默认按 UTF-8 解码，也识别 UTF-16/32 的 BOM 和媒体类型声明的字符集。需要原始字节时，Python 的 `WikiNotes.read(ref)` 和未指定 `delivery` 的 JSONL 读取仍返回原件。

### 中文 PDF 缺字与乱码

在运行插件的 Python 环境中安装可选的 PyMuPDF，可启用本地文字恢复。Codex 使用配置中 `[mcp_servers.wiki_notes]` 的 `command` 指定的解释器。若用 `py -3` 安装了插件且仍使用同一个 Python，运行 `py -3 -m pip install PyMuPDF` 后重启宿主。开发测试使用 PyMuPDF 1.26.6。

提取器报告字体映射异常时，插件会尝试用内置 CMap 补回漏掉的中文。若缺少 ToUnicode 映射且文档内嵌了字体，插件会尝试从字形编号还原字符。结果保留 `warnings`，方便核对。已有 `pdffonts` 时，插件还会检查所读范围的字体映射。缺少显式 ToUnicode 表的标准字体仍可能正常提取。

纯扫描件、缺少字形对应关系或映射冲突的文档仍可能漏字。可用 `wiki_read(refs=[pdf_ref+"#page=1", pdf_ref+"#page=2"])` 对照原图。把核对过的结论写在主题页，链接到原件页码。搜索与阅读共用恢复逻辑，原 PDF 不变。

### 从附件正文定位原页

- `wiki_search(query="幂等键", project="payments", format="details")` 返回首个命中片段。PDF 的 `pages` 列出所有命中的物理页码，包括前面有空白页的情况。第 3 页的引用形如 `wiki://payments/objects/…#page=3`。
- `wiki_search(query="幂等键", format="report")` 用 `items` 返回详细结果，用 `warnings` 列出有提取异常或恢复提示的附件，包括未命中的附件。结果为空时先检查这些提示。
- 初次搜索会提取当前项目中符合过滤条件的 PDF。大库如只想查笔记正文与附件元数据，可传 `attachments="metadata"`。不带关键词的目录查询不会提取 PDF。
- 后续查询复用本项目的 SQLite 文本缓存。删除附件也会删除其缓存。更新字体映射或想重试失败的文件时，使用 `wiki_search(query="幂等键", attachments="refresh", format="report")` 重新提取匹配过滤条件的 PDF。不会创建额外来源或触发笔记更新通知。

### 一次修改同一页的多处文字

`wiki_edit` 的 `edits` 参数可以把相关修改一次提交。下面的调用同时更新正文和示例：

```json
{"ref":"wiki://payments/objects/example","edits":[
  {"before":"服务端口：8317","after":"服务端口：8420"},
  {"before":"localhost:8317/health","after":"localhost:8420/health"}
]}
```

每个旧片段都在当前同一字段的原文中匹配。片段唯一且互不重叠时一起更新，内容改变才增加一次版本。冲突时返回当前内容、原因和从 0 开始的 `edit_index`，整批不写入。单处替换仍可直接传 `before` 和 `after`。

### 子项目与共享记忆

同一用户的多个项目共用一个 store 时，可在根目录的 `config.json` 中统一配置共享项目。

```json
{"shared_projects":{"training-stability":{"description":"训练稳定性参考","mode":"link"}}}
```

项目可以用 `.wiki-notes.json` 覆盖同名条目，其余用户级条目继续生效。空的 `shared_projects` 会继承全部用户级条目。修改后新开会话或压缩上下文即可刷新导航。

用户级配置位于 `<store>/config.json`，与 `notes/` 目录同级。设置了 `WIKI_NOTES_STORE` 时，插件从该目录读取配置。详见[升级后的磁盘位置](../plugin/README.md#升级后的磁盘位置)。

在需要参与协作的仓库根目录放置 `.wiki-notes.json`。例如在 api 和 web 仓库各放一份：

```json
{"shared_projects":{"payments":"支付协议、退款语义和跨服务约定","observability":"跨服务追踪字段"}}
```

三个宿主在会话开始和压缩后的索引里注入项目名和用途。当前项目的来源仍留在原库；共享项目的正文按需读取。多个仓库需使用同一个本地 wiki-notes 存储。导航可以列多个项目，也可手动指定其他已知项目。

- `wiki_create(text="本地复现先启动 mock 网关")` 写入当前项目。
- `wiki_create(project="payments", text="退款重试复用同一个幂等键")` 写入共享库，回执的 `ref` 可直接保存或转发。
- 在 web 中调用 `wiki_search(project="payments", query="幂等键")`，再把结果的 `wiki://…` 引用传给 `wiki_read(ref=...)`。删除同样支持完整引用。
- 六个工具都接受可选的 `project`。显式选择项目的 list、search 返回带项目的引用。相对路径可在来源项目内使用。所有工具读取当前版本。

`WIKI_NOTES_PROJECT` 仍可设置当前项目的名字。默认按仓库定位的项目使用 `repo-` 加 64 位十六进制摘要作为可转发的逻辑地址；该格式保留给仓库地址。

若希望 agent 开始任务时直接看到共享 INDEX，可由接收方逐项配置：

```json
{"shared_projects":{"payments":{"description":"支付协议、退款约定","mode":"index"},"observability":"跨服务追踪字段"}}
```

字符串和 `mode: "link"` 保留导航。设为 `index` 后，首次注入及压缩后刷新会附上 payments 的手写导航和预览，相对链接会补上来源项目。双方分别配置即可互相注入，仅展开直接配置的一层。默认写入仍归当前项目。

### 检查项目绑定

在实际工作目录运行 `wiki-notes doctor`，也可以用 `--project` 指定项目目录。命令只读取路径和配置，输出 JSON。不会打开笔记数据库、创建目录或触发迁移。它只在本地命令行提供，不会把磁盘路径注入 agent。

Windows 上用 Git 安装的用户可以在工作项目目录运行以下命令，按实际安装位置替换脚本路径。

```powershell
py -3 -B "D:\Tools\wiki-notes\integrations\doctor.py" --project .
```

- `store.path` 与 `store.source` 显示存储目录及其来源。如果宿主单独设置了环境变量，诊断时也应使用相同设置。
- `project.key` 与 `project.directory` 标识当前项目和磁盘位置。`state` 为 `empty` 表示没有找到项目数据库，`legacy_only` 表示只找到旧库，`current` 表示已有新版库。`legacy` 列出仍存在的旧库路径。
- `shared_projects` 列出两级配置文件、各项目的模式和最终采用的配置来源。当前项目自身不进入 `effective`。
- `runtime.root` 和 `version` 属于这次执行的诊断程序。`checkout_commit` 是磁盘上 Git checkout 的 HEAD，无法读取时为 `null`。`running_host: not_inspected` 表示命令没有连接其他进程，不能据此断定已打开的宿主加载了最新代码。

### 从 wiki-memory 升级

重新运行本项目的宿主安装命令，再开新会话。安装器更新自己生成的旧 Codex 配置块和 OpenCode 入口。新设置使用 `WIKI_NOTES_STORE`、`WIKI_NOTES_PROJECT`、`WIKI_NOTES_PYTHON` 和 `.wiki-notes.json`，旧名继续作为回退。新安装默认使用 `wiki-notes` 数据目录；只有旧库存在时继续使用旧目录。两个库都存在时可用 `WIKI_NOTES_STORE` 显式选择。Python 推荐 `from plugin import WikiNotes`，原导入与脚本仍可用。
