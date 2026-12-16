# wiki-notes 本地插件

宿主绑定本地存储目录和项目键。把一份已经结束的观察以 UTF-8 原始字节交给 `ingest`，在下一个任务开始前用 `prepare` 取得该任务的项目索引，再把返回的 `index` 注入会话。模型可以按需搜索和打开完整来源。一个常驻进程或多个独立进程均可使用同一项目。运行仅需 Python 标准库与下文所列的引擎文件。

**新项目默认使用 R07。** 在冻结的 GPT-6 Luna 确认集上，R07 通过 12/12 个主评分项、12/13 个全部评分项，共用 428,813 个 token，是原始 Wiki 对照（1,485,913）的 28.86%。上一版入围引擎在相同题目上也是 12/12 和 12/13，用了 603,795 个 token。本轮依据是同模型、同一确认集上的正确性和用量。[三组判定](https://github.com/Guanzhw/wiki-notes/blob/main/results/r07/decision.json) · [逐题明细](https://github.com/Guanzhw/wiki-notes/blob/main/results/r07/per-action.csv) · [用量核验](https://github.com/Guanzhw/wiki-notes/blob/main/results/r07/token-evidence.csv) · [反馈核验](https://github.com/Guanzhw/wiki-notes/blob/main/results/r07/feedback-proof.json)

升级后，Python 和 CLI 省略引擎时遵循同一条规则：同一存储目录和项目键只有旧 R01 状态时，继续读取原件和已固定的旧会话；已有 R07 状态或项目首次打开时，使用 R07。可以用 `engine="r01"` 或 `--engine r01` 明确打开旧库，也可显式选择 R01 至 R07 中任何一版。对旧项目显式打开 R07 会创建独立 R07 状态，此后省略引擎选择 R07。两个版本的数据各自保留。

产品引擎位于 `plugin/engines/`，实验时的候选源码保存在 `candidates/`。新来源使用序号和随机标识命名。原件目录中的普通 Markdown 文件和旧版摘要文件名都能读取、检索和删除。就地修改正文后按当前字节读取和去重。

宿主和 JSONL 的可编辑对象接口使用 `plugin/engines/objects.py`，需要随引擎一起分发。直接调用下列历史 Python 类使用原有归档接口。详见[统一工具示例](../docs/usage.md#维护页面和媒体)。

### Python

在包含 `plugin/` 的项目根目录运行，或将该目录加入宿主的模块路径。

```python
from plugin import WikiNotes

wiki = WikiNotes("/tmp/wiki-demo", "workshop")
receipt = wiki.ingest("交接记录\r\n旧铜合金在 83 °C 完成测量。\r\n".encode("utf-8"))
view = wiki.prepare("agent-a/task-2", "铜合金的实测温度是多少？",
                    {"public/job.txt": "请用该车间已经取得的证据。"})
# 宿主将 view["index"] 送进模型上下文；锚点列出原件引用和段落位置。
hits = wiki.search("铜合金", session="agent-a/task-2")
full_source = wiki.read(receipt["source_path"], session="agent-a/task-2")
```

`public_inputs` 是本任务明确可见的「相对逻辑名 → UTF-8 文本或字节」映射。名称和可解码文本参与检索，当前工作文件不会被归档。把与冻结宿主完全相同的 prompt 与公开文件交给 `prepare` 才能逐字对照检索结果。仓库、评分器和宿主工作目录不需要提供给插件。

### 标准输入输出

`python3 -B plugin/wiki_notes.py --store /tmp/wiki-demo --project workshop` 接受每行一个 JSON 对象，逐行返回 `{"ok":true,"result":...}` 或错误。可在同一个进程完成多次交互，也可以每次重启。绑定的物理路径由宿主设置，不出现在注入索引或模型工具返回的逻辑引用里。

```jsonl
{"op":"ingest","source":"一份已结束的公开观察。"}
{"op":"prepare","session":"agent-b/task-3","prompt":"查找公开观察","public_inputs":{"brief.txt":"观察"}}
{"op":"list","session":"agent-b/task-3"}
{"op":"read","ref":"[[source-archive/catalog|来源目录]]","session":"agent-b/task-3"}
{"op":"search","query":"观察","session":"agent-b/task-3"}
```

`source` 或输入文件值也可采用 `{"base64":"..."}` 传递确切字节，便于保留换行。原文归档适用于 UTF-8；检索会跳过工作输入里无法解码为 UTF-8 的内容。`list`、`read`、`search` 省略 session 时读取当下持久项目，指定 session 时读取上次为该任务固定的视图。新任务重新 `prepare`，复用同一个 session 键会替换该键的视图。返回的搜索命中依次包含逻辑文件名、从 1 开始的行号及命中行文本。

### 选择 R02 紧凑阅读页

Python 使用 `WikiNotes("/tmp/wiki-demo", "workshop", engine="r02")`，CLI 使用 `--engine r02`。显式 `r01` 沿用原 R01 数据路径。各引擎独立保存项目和会话，可在同一存储目录、相同项目键下并行试用。希望比较相同历史时，分别按原次序输入同一批已结束的观察。

R02 使用派生自提交 `e487dd68590041bad6c31808d64cb7de64b4e8f7` 的 `compact_wiki.Book` 实现。除 R01 所需的四个运行时文件外，分发时再保留 `plugin/engines/compact.py`。R02 和 R03 使用这份源码。写入回执对应生成阅读页后的原件、目录和索引。读者可打开 `[[briefs/history]]`、来源页 `[[briefs/S1]]`、先前输入页 `[[briefs/D1]]`，或沿链接读它们的原件。改名但字节相同的先前输入复用一份资料。

在 R02 会话内，根 INDEX 和已经存在的项目 INDEX 别名同时显示该会话的视图，字面搜索也可命中两处。尚无项目 INDEX 别名的空库继续只列出根 INDEX。R02 的 `prepare` 额外返回冻结实现生成的 `coverage`。宿主得到的 `index` 使用 LF 换行。保存的原件与附件仍保留原字节。

### 选择 R03 自适应阅读视图

Python 使用 `WikiNotes(store, project, engine="r03")`，CLI 用 `--engine r03`。加入发布的第六个运行时文件 `plugin/engines/adaptive.py`。该引擎按正式候选 tag `candidate/r03`（`0f29b3bf02742b8792b1ae7dd3d6eb89a4a45fe9`）记录实验版本，直接复用 R01 归档与摘录、R02 的 `Book` 和 R03 的匹配、链接及呈现实现。

R03 始终按 R01 写入自己的原文库。在 `prepare` 时，如果超过 3000 个字符的某一份历史输入或独立观察具有同字节复用证据，就生成紧凑视图——相同内容至少出现在两个不同历史来源，或也出现在本次显式提供的工作文件。其余情况直接使用 R01 视图。返回字段 `branch` 为 `r01` 或 `shared_large_attachment`，`matched` 给出相应内容哈希、来源编号和是否与当前文件相同；紧凑分支还返回 `coverage`。

紧凑目录、S/D 阅读页、逐字附件及两个 INDEX 均属于该次会话的固定快照。向该会话执行 `list/read/search` 可以打开所有这些材料，普通分支、其他项目及持久项目仍看到各自的文件。相同项目可以同时有一条普通会话、一条紧凑会话；重新启动客户端后可继续使用各自的 session 键。生成的紧凑视图与历史版本目前不会自动回收，重复大型归档时需给本地存储预留空间。

### 选择 R04 完整紧凑视图

Python 使用 `WikiNotes(store, project, engine="r04")`，CLI 用 `--engine r04`。R04 可以用与 R03 相同的六份运行时文件独立部署。两个版本各有独立的持久项目和会话。R04 使用同一份冻结复用判定函数；`prepare` 返回 `branch="r01"` 或 `branch="r02"`，并按相应分支返回索引、锚点和匹配信息。

命中时，R04 为该会话生成整套 R02 阅读资料，再在生成后的快照上调用原 R02 渲染。打开 S 页可读原先的观察、提交和外部反馈；历史输入都保留自己的 D 页，即使只有其中一份大文件触发了切换。此时两个 INDEX 均与完整紧凑视图一致。没有命中时直接使用 R01 视图。持久层只做 R01 原文归档，会话切换不会改写归档。R04 的候选宿主适配器由 `candidate/r04`（`d305a8a47bec2dd551816827e47b36278fb06140`）固定，仅用于差分测试，运行产品入口不需要加载它或 Codex。

### 选择 R05 来源记录视图

Python 使用 `WikiNotes(store, project, engine="r05")`，CLI 用 `--engine r05`。R05 仍用 R01 归档原始观察。它给每个会话生成 `records/S1.md` 等阅读页，在索引中分别呈现独立资料和以往的实际交付，保留出处、行号或字段路径。此前交付所据的输入、实际提交值、外部回复分别展示；没有回复和回复值为 `null` 可以区分。打开来源链接可核对逐字原件。

公开工作输入只用于当前查找、判断历史材料是否与手头文件重复。历史中的重复或大型附件可通过阅读页链接打开。根目录和项目目录的 INDEX 都显示本次任务的阅读视图。会话关闭后可用同一会话键重新打开；另一个会话可以看到不同的索引。阅读页和两个索引不会覆盖持久归档。

运行时在 R01 的四份文件之外携带 `plugin/engines/records.py`，保留目录结构。对应的实验版本为历史标签；`candidate/r05` 指向 `2de29ab5319feb0da5490067279d210321b7a0d1`。插件测试还对照同提交的研究适配器和当时的宿主文件工具。

### 选择 R06 重复历史附件引用

Python 使用 `WikiNotes(store, project, engine="r06")`，CLI 用 `--engine r06`。R06 沿用 R01 的归档和索引生成，始终用持久原件选择证据。根 INDEX 注入当前任务的索引，项目 INDEX 仍保留归档导航。

某次历史提交的一份长字符串输入，如果其 UTF-8 内容与当前公开文件逐字相同，或在至少两份不同历史中出现，R06 会在该会话的阅读页中将该值显示为两个链接。一个指向完整输入，一个指向整份历史记录的原始字节。同时返回的 `records` 记录字段、原 JSON 值的字节起止位置和原件链接。未命中时返回 `branch="r01"`；命中时返回 `branch="refs"`。这也意味着：在命中会话中直接读历史来源路径可以读到带引用的版本，读 `original_path` 才能拿到完整逐字记录；读取工具按宿主约定将换行转为 LF。持久归档和其他会话的视图保持各自原有内容。

运行只需 R01 的四份文件和 `plugin/engines/refs.py`。归档和证据排序委托原 R01，字节替换与回执直接来自 `candidate/r06`（`73f751818344523cdb7152c1b019a13ca39fd19e`）的冻结核心。可用相同的 `prepare/read/search` 接口检查会话内的引用与原文。

### 选择 R07 初始资料完整索引

Python 使用 `WikiNotes(store, project, engine="r07")`，CLI 用 `--engine r07`。R07 在 R03 的首次阅读流程中增加一种选择：当归档里全是独立来源、原有索引遗漏了部分原文、这些来源与当前工作文件都不重复，且导航和所有原文合计能装进原有的 3,000 字符视图时，根 INDEX 会完整引用每一份材料。项目目录的 INDEX 和原件仍可分别打开。只要有一份放不下、任何来源与手头文件逐字相同，或归档中已有历史交付，就沿用该任务原本的 R03 行为。

完整引用出现时，`prepare` 的 `first_wiki` 字段给出来源数，`anchors` 含指向每份原件的链接目标和位置。复用大型附件时仍返回 R03 的 `shared_large_attachment` 分支及相应阅读页。运行包在 R03 六份文件之外携带 `plugin/engines/first.py`。冻结参考版本为 `candidate/r07`（`e4eeff0d5bd6c5a2da56404695450f593eb0401a`）。

### 持久化及可复核范围

- R01 归档和视图排序直接加载仓库中的 `plugin/engines/source_wiki.py` 与 `plugin/engines/evidence.py`。依据为候选提交 `055ffe8e02099ad8f0cfd43c73fde6290ec01115`。独立分发时保留目录相对位置，运行时只需 `plugin/__init__.py`、`plugin/wiki_notes.py`、`plugin/wiki_memory.py`、`plugin/gardener.md` 和这两个产品引擎文件，使用 Python 3.9+ 与标准库 SQLite。
- 原件、目录和持久索引均为普通 Markdown。每次新原件提交生成独立的项目快照；支持硬链接时重用未改文件，否则复制。项目局部 SQLite 记录已发布快照、会话视图，并串行化同一项目的写入。重复原字节沿用之前的快照。运行中断在发布前产生的临时/未引用快照不会成为当前项目；本实验入口不自动回收历史版本。
- 每个会话基于自己的已发布快照。注入、读根 `INDEX.md` 以及搜索该文件都会看到同一个临时视图，磁盘上的索引保持持久正文。R01 会话中，项目 INDEX 别名仍显示持久正文。新来源不会在进行中会话的读写之间突然出现。显式读原件返回参考宿主的 UTF-8 文本视图；归档字节是否逐字一致可核对 ingest 回执的 SHA-256。
- 这些接口覆盖上述引擎在冻结宿主中的归档和上下文呈现。其组成不包含全套产品操作、实时广播、多模态理解或自动选定生产版本。模型调用、提示注入时机与实际阅读选择由宿主负责。

在完整仓库运行 `python3 -B -m unittest discover -s plugin -p 'test_*.py' -v`。测试用合成事务调用冻结的参考答题适配器，拿本地函数替代模型，对照索引全文、每个锚点、逐文件读取、搜索顺序与所有来源回执；另验证跨项目/会话、独立进程重启、并发去重和搬迁后的 CLI。
