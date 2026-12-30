# wiki-notes 使用指南

项目内子目录和同一 Git 仓库的 worktree 默认共享记忆，独立克隆各自保存。非 Git 项目按宿主绑定的项目目录区分。要让多个克隆有意共享记忆，可以为它们设置相同的 `WIKI_NOTES_PROJECT`。设置 `WIKI_NOTES_STORE` 为同一个绝对目录可指定本地存储位置。如果已用 Python 示例写过记忆，把这两个变量分别设为当时的 `--project` 值和 `--store` 路径即可读回。默认使用当前用户的数据目录，不需要另行启动服务或为记忆引擎配置模型。

宿主具体版本、索引何时重新注入、安装验证与卸载方式见 [OpenCode](../integrations/opencode/README.md)、[Codex CLI](../integrations/codex/README.md)、[Pi](../integrations/pi/README.md)。引擎接口见 [Python 与 JSONL](../plugin/README.md)，评测依据见 [七轮实验结果](https://github.com/Guanzhw/wiki-notes/blob/main/RESULTS.md)。

升级旧库前可[预览迁移和回退步骤](../plugin/README.md)。页面、原件和附件共用当前状态。调用 `wiki_delete(ref)` 删除条目后，所有会话的下一次工具读取都反映删除结果。已经进入模型上下文的文字仍然存在。读写逻辑引用可以使用反斜杠以及库内的 `.`、`..`。

### Agent 工具

三个宿主都提供 `wiki_list`、`wiki_search`、`wiki_read`、`wiki_create`、`wiki_edit`、`wiki_delete`、`wiki_batch` 和 `wiki_check`。宿主在会话启动及压缩后自动准备 INDEX，并在后续请求中提供已变更的可编辑 INDEX。

用 `wiki_create(text=...)` 建立可持续修订的知识页，用 `wiki_create(kind="source", text=...)` 原样归档依据。相同字节的文本原件复用已有引用。旧来源链接可以继续读取、编辑和删除。附件通过同一个创建工具保存。

### 一次写入多页和来源

`wiki_batch` 在一个项目内按 `operations` 的顺序执行 `create`、`edit`、`delete`、`merge`、`confirm_citation`、`check_revision` 和 `restore`。例如，项目已有一页指南，要归档一份论文、给指南补链接并更新 INDEX。先用 `wiki_read(refs=[...])` 拿到最新版本和唯一的旧片段，再把下面示例里的项目、引用、文件路径和版本改成实值，调用 `wiki_batch`。

```json
{
  "project": "papers",
  "dry_run": true,
  "atomic": true,
  "idempotency_key": "paper-2410.16682-import-1",
  "expected_revision": {"INDEX.md": 3},
  "operations": [
    {"op": "create", "alias": "paper", "attachment_path": "papers/2410.16682.pdf", "arxiv": "2410.16682"},
    {"op": "edit", "ref": "wiki://papers/objects/guide", "expected_revision": 7,
     "edits": [{"before": "来源待补", "after": "[[{{ref:paper}}|论文原件]]"}]},
    {"op": "edit", "ref": "INDEX.md", "before": "## 论文", "after": "## 论文\n- [[{{ref:paper}}|2410.16682]]"}
  ]
}
```

- 先看 `ok` 和各项的 `diff`。预演不提交，不占用幂等键，新建引用只是临时值。确认后用相同清单和版本条件传 `dry_run=false`。预演不会锁住两次调用之间的版本。
- `alias` 是本次创建的局部名字。后续页面的 `text` 和替换用的 `after` 可以写 `{{ref:名字}}`。原始 source 的 `text` 和用于匹配的 `before` 保持原样。名字可以包含字母、数字、下划线、点和短横线。
- 顶层 `expected_revision` 中的 ref 必须在操作里出现，检查批次开始时的版本。操作内的同名整数检查执行到该步时的版本。单独调用 `wiki_edit`、`wiki_delete` 也可传这个整数。版本冲突会返回 `conflict=true`、`reason="revision"` 和当前版本，已删除时版本为 0。重新读取并核对内容后再决定是否重试。
- 默认 `atomic=true`。任一项失败，整批不发布，原本能成功的项标作 `error="rolled_back"`。只有明确允许部分成功时才用 `atomic=false`。批次只能写一个项目，共享库由顶层 `project` 指定。
- `ok` 表示是否全部通过，`committed` 表示有成功项且已提交。按输入顺序读取 `items[]`，每项都有从 0 开始的 `index`、`op`、`ok`、`ref`、`revision`、`error` 和 `conflict`。删除返回被删除的版本，清空 INDEX 返回新版本。提交后按需读回关键引用。
- 网络或宿主中断时可用相同的幂等键、清单、原子模式和版本条件重试。项目内已提交的批次返回原回执和 `replayed=true`，包括部分成功的批次。插件仅保存请求摘要和简短回执。路径由清单指定，重放不会重读文件。修改文件后重新导入或只补交失败项要换新键。

同一模板在多章里重复时，可在 `wiki_edit` 或批内的 `edit` 指定 `section`，也可分别给每个替换选择章节。例如先用 `wiki_read(refs=[{"ref":"INDEX.md","section":"生产"},{"ref":"INDEX.md","section":"预演"}])` 读取目标并核对两项版本一致，再提交一次修改。

```json
{"ref":"INDEX.md","expected_revision":7,"edits":[
  {"section":"生产","before":"入口 待确认","after":"入口 已确认"},
  {"section":"预演","before":"入口 待确认","after":"入口 已停用"}
]}
```

范围涵盖标题本身和下级章节，直到下一个同级或上级标题之前。按标题读取取首次匹配，写入要求全页只有一个同名标题。范围内的 `before` 仍须唯一，换行按读取格式匹配，`after` 按提供的原样写入。未命中的字符保留原始换行。若范围嵌套且替换区间相交，整项拒绝。章节只用于正文字段。各项的 `section` 优先于顶层默认值。

建页后请读回 INDEX，核对链接确实能到达新页。可以调用 `wiki_read(ref="INDEX.md", linked_chars=800, link_depth=2)`，对照 `linked[].ref` 和批次返回的实际引用。标题单独写成 `[[青禾验证]]` 无法定位新对象，清单中应写成 `[[{{ref:guide}}|青禾验证]]`，其中 `guide` 是同批次较早创建的别名。启用 `validate_links=true` 可以捕获缺少右括号等错误。另需核实目标内容是否符合预期。

批量归档时，每份文件占一项 `{"op":"create","attachment_path":"docs/report.pdf"}`，纯文本用 `{"op":"create","kind":"source","text":"原始资料"}`。相同字节的文本原件复用 ref。MCP 也可用 `attachment` 传 `filename`、`base64` 和可选的 `media_type`。OpenCode 和 Pi 还可按宿主消息中的 `attachment_number` 选择附件。

### 回填多个专题页时保护原件

预演到提交之间，依据和目标页都可能被其他人改动。假设八个专题页的「国内」章节要引用同一条规则。先用 `wiki_search(refs=[原件], query="有效期", section="国内", format="grouped")` 找到原句，核对命中行、原件版本和适用范围。然后用 `wiki_read(refs=八页引用, section="国内", total_chars=2000, format="report")` 核对每页的旧片段和版本。看不全时按各项游标续读。

优先选能唯一定位旧结论的短语。例如要把「125 元每天」改为「160 元每天」，用完整短语匹配，单独的 `125` 可能也出现在引用地址中。

在原子 `wiki_batch` 开头放一项 `check_revision`。下面只列两页，其余六页各追加一项 `edit`，引用和版本替换为实测值。

```json
{
  "atomic": true,
  "dry_run": true,
  "validate_links": true,
  "return_undo": true,
  "idempotency_key": "domestic-policy-r4",
  "operations": [
    {"op":"check_revision","ref":"objects/rules","expected_revision":4},
    {"op":"edit","ref":"objects/topic-a","expected_revision":7,
     "section":"国内","before":"来源待补","after":"有效期 30 天 [[objects/rules#L2]]"},
    {"op":"edit","ref":"objects/topic-b","expected_revision":2,
     "section":"国内","before":"来源待补","after":"有效期 30 天 [[objects/rules#L2]]"}
  ]
}
```

查看预演回执，确认后用同一清单传 `dry_run=false`。如果原件已经变为第 5 版，检查项返回 `conflict=true`、`reason="revision"`、`revision=5`，其余本可成功的操作返回 `rolled_back`。此时要回读新依据，重新判断结论和引用位置。`validate_links` 仍用于核对链接目标和已绑定的原文，无法判断新写的「30 天」是否与现行原句相符。

- `check_revision` 在清单中轮到它时才检查。放在其他编辑前可保护所用资料。若同一对象在本批内已经被改动，传入的版本也要反映该改动。要同时限制批次起始版本，可另给顶层 `expected_revision`。
- `ref` 可用原件本身或带片段的 `match_ref`。版本号属于整个对象。对象已删除时当前版本为 0。只核对同项目内的存储版本，不会读出或替换原件正文，也不会阻止提交后发生的修改。
- 检查要求原子模式。全部操作都为检查时，成功返回 `ok=true, committed=false`，不占用幂等键。编辑已提交后按原键重放会返回原回执，不能用来查询当前版本。

### 撤回一次误编辑

原子编辑批次（可含 `check_revision`）可传 `return_undo=true`。建议先检查预演的差异，再提交。成功且实际有修改时，首次提交回执的 `undo` 是一份可直接交给 `wiki_batch` 的恢复清单。调用方自行持有它，插件不会把旧值保存成历史记录。回执含有被修改字段的原值，正文可能很长。可选的 `reason` 原样回传给本次调用者，不写入笔记。

```json
{"return_undo":true,"reason":"纠正报价单位","operations":[
  {"op":"edit","ref":"objects/guide","before":"元/次","after":"元/月","expected_revision":7}
]}
```

恢复时，把整个 `undo` 对象作为批次参数，先加上 `dry_run=true` 查看差异，核实无误后再提交。不要改动 `restore` 中的 `snapshot` 或 `expected_revision`。同一页连续改动只恢复一次，版本继续增长。只要某页此后又被修改，整批不会提交。恢复已移除的行引用时，若原件有过改动且无法核实，先读回原件，再决定是否明确确认引用。恢复正文不会自动确认新依据。

预演、失败、无实际修改及幂等重放均不提供恢复清单。请在首次成功后保留需要的回执。丢失回执后无法从插件重建旧值。删除、合并或新建对象不在此恢复范围内。原件备份仍需由调用方管理。

### 按章节和字符预算读原文

```json
{"ref":"wiki://papers/objects/guide","section":"原始材料档案","start_line":1,"end_line":80,"context_lines":2,"max_chars":1200}
```

把这些参数传给 `wiki_read`。行号从 1 开始，包含首尾，按全文计数。按标题定位时选择第一个同名 Markdown 井号标题，包含下级章节，到下一个同级或更高层级标题之前为止。匹配忽略大小写和围栏代码中的标题。可用 `paragraph=2` 选择第二个由空行分隔的文本块，指定章节后从标题下一行开始计数。多个条件先取交集，然后向两侧扩展 `context_lines` 行。

`max_chars` 按 Unicode 字符截取，长行也能分段。只设预算时保留原始换行，按行或章节选取时用换行符 `\n` 连接。返回 `text`、`line_range`、`has_more` 和 `next_cursor`。续读传 `wiki_read(ref=上一项.ref, cursor=上一项.next_cursor)`，可调整预算。按顺序直接拼接 `text`。版本或正文变化会使旧游标失效。批量 `refs` 可混用字符串和带 `ref` 的对象。顶层选择条件作为默认值，同名选项以每项为准。续读多篇时，将各自的 `ref` 和 `next_cursor` 放在对应的对象里。单个顶层游标只能对应一篇。

读取与搜索的游标按原样传回，不要自己拼接或解析。自 0.5.3 起，插件可接收早期格式并发出短游标。要在宿主间传递新游标，请把接收端也升级到 0.5.3 或更高版本。

```json
{"format":"report","refs":[{"ref":"INDEX.md","max_chars":200},{"ref":"objects/guide","section":"例外","paragraph":1},{"ref":"objects/paper","physical_page":3},"objects/notes#L2-L5"]}
```

长行中命中的规则可能只展示了一半。对正文或附件文字副本的命中，可从摘要开头接着核实。

```python
hit = notes.search("例外", format="passages", snippet_chars=80)["groups"][0]["hits"][0]
part = notes.read(hit["match_ref"], char_offset=hit.get("snippet_offset", 0),
                  expected_revision=hit["revision"], max_chars=400, format="report")
```

`char_offset` 从 0 开始按所选正文的 Unicode 字符计数。指定行号或章节时先选择、统一换行并扩展上下文，再计算偏移。要精确复现摘要起点，请直接用 `match_ref`，不要另外增加上下文。返回的 `char_offset` 给出本片段起点，`next_cursor` 可续读。标题等元数据命中没有相应的正文偏移。PDF 请使用 `physical_page` 或 `#page=N`。

`expected_revision` 可单独用于读取存储对象。版本不符时返回 `conflict=true`、当前和预期版本及错误信息，不交付正文。重新搜索并核实变更。两项参数均可在 `refs` 内分别设置。

多份原文共用一个正文预算时，调用 `wiki_read(refs=[a, b, c], total_chars=2000, format="report")`。先应用各项的选区和 `max_chars` 上限，短件用不完的份额由其他长件均分，零头按请求顺序给出。错误项不占份额。若预算比非空项还少，`deferred=true` 的项尚未交付，按 `next_cursor` 续读即可。续读时可另定整批预算。元数据、媒体和各自的 `linked_chars` 另计，因此最终 JSON 可能更长。

使用 `format="report"` 时，`wiki_read` 无论单篇或多篇都返回有序的 `items[]`，逐项给出 `index`、`ok`、`ref`、`revision` 和 `error`。按 `ok` 判断成功，某一项失效时仍可读取其他项。宿主原生交付的附件通过 `attachment_number` 指向本次响应中从 1 开始计数的媒体块。MCP、Pi 和 OpenCode 的文本结果只有一份完整的 JSON。目录使用 `wiki_list(format="report")` 也可始终取得 `items`、`next_cursor` 和 `has_more`。旧调用的结果形状保持不变。

PDF 用 `physical_page=14` 或 `#page=14` 选择物理页，可以配合 `max_chars`。PDF 原件不接受行号、段落或章节选择。文本附件和文本原件都支持行号，旧的 `#L1-L5` 和 `part={"lines":[1,5]}` 仍可用。

### 多个问题独立搜索

```json
{"format":"grouped","queries":["2410.16682","残差分支"],"limit":5,"context_lines":1}
```

将上述参数传给 `wiki_search`。`groups` 按输入顺序保留每个问题，包括重复词和零命中问题。每个组独立排序，默认最多 25 条，`limit` 只作用于单组。不同问题需要的条件不同时可以分别调用。

- 每个 `groups[i].hits[]` 含 `ref`、`title`、`kind`、`revision`、`field`、`match_ref`、`line_range`、`columns`、`snippet` 和 `context`。同页每个命中行占一条，同一行多个起点列在 `columns`，列号从 1 开始。只命中元数据时 `line_range` 为 `null`。PDF 的行号仅指提取文本在该页内的位置，回读请用带物理页码的 `match_ref`。
- 单独翻页时传 `query=组.query`、`cursor=组.next_cursor`。整组翻页时保留 `queries` 和顶层 `next_cursor`。保留原格式及过滤条件，直到对应的 `has_more=false`。项目版本或 PDF 提取结果改变后要重新查询。联合搜索使用 `format="report"` 也可按引用翻页。
- 只查几份材料时，用 `wiki_search(refs=[a, b], queries=["端口", "时限"], format="passages")`。可把 `wiki_list(format="changes")` 中新增和修改的 ref 作为候选。每组问题在同一范围内排名和分页。按词检索时，范围外的材料不影响词频。若另给 `linked_chars`，命中行可以带回本项目内范围外的依据。
- `ref` 和 `refs` 二选一，按对象筛选。引用里的行号或页码不限制搜索范围，另传 `start_line`、`end_line`、`physical_page` 或 `section`。传 `refs` 时给出同一项目的非空数组，查其他项目须同时指定 `project`。失效对象不贡献匹配项，别名、重复和顺序不影响排名或续页。没有候选时无需发请求。
- 手头只有问题时，用 `wiki_search(query="退款审批期限是多少", match="terms", limit=5)`。它返回 `passages`，也可指定 `grouped`。默认字面模式 `match="literal"` 仍适合术语、编号和精确短语。
- 按词检索对大小写折叠后的单词、中文与日文连续文本中的单字和相邻两字做匹配。任一词命中即可入选。插件在本次选定的库和范围中，按词的稀有程度、行内出现次数与长度计算 BM25 分数。相同分数按文件创建和行号排序。无外部请求或持久索引。正文命中优先于同一条目的元数据。此模式需要扫描符合条件的内容，通常比字面模式慢。
- `matched_terms` 列出该行命中的词。分组详单中 `anchor` 是用于截取摘要的最稀有命中词，`columns` 只标它在原行的位置。长行截取后可能只看到部分词。用 `hit.match_ref` 回读原文并判断时间、建议与事实的差别。按词匹配没有同义词扩展，不能把排名当成事实判断。
- 用 `ref` 限定一篇，`kind` 限定类型，`section`、`start_line`、`end_line` 搜索正文范围。PDF 页码用 `physical_page`。用 `title` 忽略大小写精确匹配标题，`arxiv="2410.16682"` 精确查标识符。建议建页时明确填写 `arxiv`，也可用 `wiki_edit(field="arxiv", ...)` 修改。未填写时从标题和文件名识别现代编号。精确编号优先于正文引用。
- `updated_after`、`updated_before` 接受 ISO 8601 时间，包含边界，省略时区按 UTC 处理。旧库没有可靠更新时间的对象返回 `updated=null`，首次修改后开始参与时间过滤。
- 页面与文本 source 搜索直接读取已提交的当前正文。PDF 提取在搜索返回前完成。分组和报告格式给出项目 `version`、`index_status` 和 `warnings`。遇到 `partial` 时先检查未命中的附件，`metadata_only` 表示跳过了附件正文。原有 `queries` 默认仍按引用合并，依靠 `matched_queries` 标识来源，共享一个 `limit`。

### 核查链接与解析结果

`wiki_check()` 从当前项目的 INDEX、页面和文本原件中识别 `[[ref|标题]]`。返回 `backlinks`、`broken_links`、`orphans`、`duplicates` 和 `external_links`。孤立条目指没有其他本地条目指向的对象。重复组按正文或附件原始字节相同判定。检查目标是否存在，并校验文本行号的完整范围（包括文本附件和显式的 search_text）。超出范围会在 broken_links 报告 out_of_range。即便行号失效，对仍存在对象的引用也保留在 backlinks，便于回查。跨项目链接只列出。不会核实 PDF 页数、媒体时长或行内事实是否变化。传 `ref` 可聚焦该页的反向链接、出站坏链和重复组。

常规 MCP 客户端可直接读取 `structuredContent`。单次和批量读取都从 `items[]` 取值，媒体字节仍在原生内容块中。目录始终提供 `items`、`has_more`、`next_cursor`。Pi 也通过 `details` 提供对象。Codex 会优先采用结构化结果，因此带图片的读取和旧调用保留原内容块，避免丢失图片或改变原文。跨宿主脚本可以使用 `wiki_list(structured=true)`、`wiki_read(structured=true, ref=...)` 以及搜索的 `passages`、`grouped` 或 `report` 格式。

### 从目录到原文

会话开始时先显示本项目的导航和最近添加的六个条目标题。`Shared projects` 单独列出共享项目的名称、用途和模式，随后展开设为 `index` 的项目导航。

### 可选的问题相关预览

需要按当前问题找原句时，在项目的 `.wiki-notes.json` 中加入 `"focus_chars": 800`。也可在用户库 `config.json` 中统一设置，项目值优先。默认关闭，单个项目设为 `0` 可关闭继承。用 `wiki-notes doctor` 查看 `project.focus_chars`。Python 调用方式为 `notes.prepare(session, prompt, focus_chars=800)`。

开启后，插件按问题中的词对当前项目的文本页和纯文本原件排序，展示最多八条带版本和行号的摘录。字符上限包含摘录、标题与位置。首条太长时，围绕命中词缩短摘录。空间不足时可以略去标题，保留行引用和版本。当前问题只参与本地检索，插件不会写入问题、摘要或新笔记。宿主会把预览作为上下文发给其正在使用的模型。插件不自动展开附件或共享库原文。需要附件正文时用 `wiki_search`。

Pi 和 OpenCode 将匹配原句放在自动目录预览的位置，未匹配或放不下时保留原预览。Codex 启动时还没有提问，原导航保留，提交问题时补充匹配摘录。手写 INDEX、共享项目导航与变更提醒单独保留，均不计入这个上限。遇到相互矛盾的内容、截断处或过期版本，沿链接核实完整依据。

### 限制长标题的显示

没有手工标题的文字来源会用首行作标题。首行很长时，正文只读 80 字仍可能看到几万字的标题。可以在 `wiki_read`、`wiki_list`、`wiki_search` 和 `wiki_check` 请求顶层传 `max_title_chars=48`。按 Unicode 字符计算每个标题，超出时末尾显示省略号，计入上限，结构化条目还会带 `title_truncated=true`。该上限同样适用于手工标题及关联结果。要取完整标题，可省略这个参数或传 0。按完整标题查找、排序和分页不受影响。续页时可重新指定显示上限。

自动入口和变更提示另在 `.wiki-notes.json` 或用户库 `config.json` 中配置 `"max_title_chars": 48`，项目设置优先。用 `wiki-notes doctor` 查看 `project.max_title_chars`。和 `focus_chars` 可独立开启或关闭。此设置对自动视图生效，工具请求按次传入。手写 INDEX、链接标签、正文、说明和文件名保持原样。返回总量还取决于其他字段。

### 浏览和查证

- `wiki_list()` 默认按创建顺序列出最多 25 项，首页第一项为 INDEX。默认的 `details` 提供标题、说明、类型、版本和引用，`format="refs"` 只列引用。大型库优先用 INDEX 和 `wiki_search` 定位内容。
- `wiki_read(ref="INDEX.md")` 返回可编辑的 `text` 和自动生成的标题预览 `preview`。行号引用如 `INDEX.md#L2` 只针对手写正文。旧接口中的 `directory` 和 `archive_index` 已移除，浏览完整目录请用 `wiki_list` 翻页。
- `wiki_search(queries=["残差分支", "Peri-LN", "Mix-LN"])` 按字面内容匹配任一关键词，忽略大小写。同一引用只返回一次，默认列出全部命中的 `ref`、`title` 和 `matched_queries`。命中附件正文时，用 `wiki_read(ref=hit.match_ref)` 直达首个匹配页或行。原件引用仍为 `hit.ref`。
- `wiki_search(queries=["BF16", "loss spike"], limit=5, format="details")` 只看前五条，附带元数据和首个匹配片段。批量检索先按命中的不同词数降序排列。覆盖词数相同时，优先看 arXiv 编号、标题或文件名是否精确匹配，再看标题或文件名、说明各命中多少词。重复关键词、大小写变体和正文中重复出现的词都不会提高排名。
- `wiki_search(queries=["Peri-LN"], format="refs")` 只返回引用数组，可直接交给 `wiki_read(refs=...)`。不传 `limit` 就不截断。单词检索 `wiki_search(query="Peri-LN")` 和多词检索使用相同的排序、去重和输出格式。默认 `compact`，需要片段和元数据可用 `details`。
- `wiki_read(refs=[ref1, ref2, ref3])` 按给定顺序返回各篇内容。失效引用在对应位置返回 `error`，其他有效条目仍可读取。可以混用不同项目的完整引用。

### 浏览大目录

先调用 `wiki_list(project="payments", limit=25)`。响应中的 `items` 是本页条目。把 `next_cursor` 原样传给下一次调用的 `cursor`，保持项目和格式不变，直到 `next_cursor` 为 `null`。可按需调大或调小 `limit`。

指定 `structured=true` 时会同时返回 `has_more`。指定 `limit` 或 `cursor` 也能固定返回分页对象。三个参数都省略时，能在一页内列完的小库仍返回原数组，大库返回分页对象。翻页读取当前目录，改名不会改变顺序，删除已读条目不会跳过下一条。

### 找到待复核的笔记

`wiki_list(format="changes", limit=25)` 把当前引用及版本和上次成功运行 gardener 时的输入对照。返回 `items`、`review_version`、`version`、`next_cursor`、`has_more`。正常浏览和手工修改都不会使清单自动清空。

- `review_version=null` 表示没有可用的逐项基线。首次使用、尚未运行成功或旧宿主只记录了总版本时，当前条目均标为 `unreviewed`。
- 有基线时，`added` 和 `updated` 带当前版本和标题。版本前进后再撤销仍算更新。`missing` 只带原引用、空版本和缺失状态。两个时点之间新增又删除的条目不会出现在清单里。
- 继续读时使用相同的 `format="changes"` 并传 `cursor=next_cursor`。基线或当前版本变化时从第一页重新取。清单仅读取本地版本表和需要展示的元数据，仍要遍历全部编号。每次成功整理用启动时的编号和版本替换原表，检查点不保留标题、正文或操作序列。

需要了解影响时，把本项目中有变化的引用交给 `wiki_check(refs=这些引用, impact_depth=2)`。缺失目标也可以反查。用返回的 `match_ref` 和 `revision` 核实依据后再决定是否修改。当结果为空，没有必要为本次检查写一条记录。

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

创建来源时 `extraction_status` 标明正文是 `ready`、等待按需提取的 `pending`，还是 `unsupported`。阅读和搜索提取异常时会标明 `partial` 或 `failed`。即使使用图片核对，也请先看文字提取状态。

已经有校对过的文本、宿主缺少提取工具或归档的是 ZIP 时，可以在创建附件时传 `search_text`。例如 `wiki_create(attachment_path="paper.pdf", search_text="第一行\n原文摘录")`。搜索优先使用这份文本，`match_ref` 形如 `#search_text=L2`。用 `wiki_read(ref=ref, view="search_text")` 可以阅读全部文本或按行选择。普通 PDF 读取仍针对原始 PDF。文本与该附件共享一个 ref，随附件一起删除。

两种行号各自独立。例如原始文本第二行是 `A`，校对稿第二行是 `B`，传 `ref+"#L2"` 得到 `A`，传 `ref+"#search_text=L2"` 得到 `B`。将搜索命中的完整 `match_ref` 用于回读和引用。按原件核实结论时，再检查原件对应位置，尤其是扫描件和手工整理的摘录。

读取原始字节、预览原件行、核对版本和只检索附件元数据时，插件不加载整份 `search_text`。想跳过所有附件正文，可用 `wiki_search(query="退款", attachments="metadata")`。全文搜索和明确选择校对稿时仍需读取检索文本。`max_chars` 等预算限制交付的字符数，不能限制解码一份文件的峰值内存。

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
- 所有工具都接受可选的 `project`。显式选择项目的 list、search 返回带项目的引用。相对路径可在来源项目内使用。所有工具读取当前版本。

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

### 把结论连到依据

保留可检索的材料编号作为标签，例如 `[[wiki://papers/objects/guide#L8-L10|报告 FZ-013]]`。直接把整个链接传给 `wiki_read(ref=...)`，核对这几行是否支持结论。PDF 用物理页码。经常重排的材料可引用整页，行号指向当前行，无法保证重排后仍是同一段。

### 读取时带回链接原文

`wiki_read(ref=指南引用, section="结算", linked_chars=800)` 返回选中正文和 `linked[]`。每个起点单独分配 800 个 Unicode 字符，按正文次序在本项目直连的文本原文之间共享。重复引用同一片段只读一次。根页的 `max_chars` 单独计算。省略 `linked_chars` 维持原来的读取行为。

每项给出可直接回读的 `ref`（保留片段）、标题、版本、正文及 `has_more`。预算不足看 `links_truncated`，需要完整内容时再读该项的 `ref`。失效引用单独返回 `error`。按读到最后一个右括号的窗口处理双括号引用，跳过其他项目、虚拟目录和未指定文本副本的二进制附件。PDF 图表要用 `wiki_read` 明确打开对应物理页。

若第一份原件很长，用 `linked_chars=400, max_link_chars=100` 给各条预览设上限。读取和分组搜索都支持。截断的关联正文用 `wiki_read(ref=子项.ref, cursor=子项.next_cursor)` 从同一处原文继续。目标变化后必须重新核对引用。自动生成的显示标题也按单项上限缩短，`title_truncated=true` 时可直接读目标的完整标题。手写标题不受影响。标题、引用、版本和游标不计入关联正文预算。

遇到「专题 → 规则 → 依据」时，可在同一次读取中传 `linked_chars=800, link_depth=2`。层数默认 1，多层时按广度优先返回，`via` 指向引出该项的引用，`depth` 标记层数。所有层共享同一笔预算，只展开已实际返回的文本，对相同目标的正文按完整引用去重。多页引用同一行时，分别检查各页的指纹。一条路径失效、另一条有效时，预算足够会同时返回旧路径的警告和有效路径的正文。关联项的当前版本也计入本会话的阅读状态。

链接检查和预览忽略 Markdown 围栏代码、同一行内的反引号代码和反斜杠转义的开括号。选区从代码块中间开始也沿用原文的围栏状态。这是针对常用 Markdown 语法的识别，不包含完整的 Markdown 解析器。

### 评估变更影响

`wiki_check(ref=原件引用, backlinks_only=true)` 只返回反向引用及其所在行。查看每项的 `title`、`snippet`，用 `wiki_read(ref=该项的match_ref, context_lines=2)` 核实上下文，再判断哪些结论受影响。此模式仍遍历项目的文本页和文本来源，跳过附件内容、重复校验、坏链校验和孤立页计算。同一行多次引用会逐次列出。

### 精简搜索返回

`wiki_search(format="passages", queries=["退款", "重试"])` 默认每个问题返回至多 5 条命中，每条摘录至多 400 个字符。用 `limit` 和 `snippet_chars` 分别调整。结果按 `groups[].hits[]` 组织，命中保留标题、类型、版本、字段、行号、摘录、截断标记、提取状态和可回读的 `match_ref`。例如 `wiki_read(ref=hit.match_ref)`。需要对象本身的 `ref`、完整元数据或列号时用 `format="grouped"`。

给定相同查询、条数和摘录长度，两种格式的排序和分页边界相同。续读时保持原格式。只有上下文和摘录不同时才返回 `context`，可以用 `hit.context ?? hit.snippet` 取值。未省略开头时 `snippet_offset` 默认为 0。PDF 命中仍有 `physical_page`。多个问题、较长标题或展开链接仍会增加整个响应的长度。空查询和约束不变，省略格式仍为原有的联合搜索。

### 只在同一处原文核对两个条件

`wiki_search(format="passages", queries=["截止日","退款"], line_contains="负责人：")` 分别查找同一行还包含“负责人：”的命中。适合区分同一个话题下的建议和已确认决定。忽略大小写，先检查完整的命中行，再分页和截短。跨行查询要求限定词出现在命中的整段内。标题、文件名和相邻上下文不算。时间、说话人等需在原文里实际出现，未命中时应去掉限定词扩大搜索，核实来源和适用日期。

### 限制搜索命中的长行

`wiki_search(format="grouped", query="核准值", snippet_chars=120, limit=5)` 把每条命中的 `snippet` 和 `context` 分别限制在 120 个 Unicode 字符内，围绕首个命中截取。若预算比查询词更短，查询词本身也可能被截断。`truncated` 标明是否截短，`snippet_offset` 是摘要前已跳过的原文字符数，`columns` 仅列出摘要内命中的原文起始列。完整行仍可用 `match_ref` 回读。该选项不限制元数据、每组结果条数或整个响应的大小。

### 原文改动后核对行引用

保存本项目的文本笔记时，会为新引用的本地行段记录内容指纹。先写引用、后补足行数时，插件在首次能完整读取该片段的正文提交上建立指纹。移除引用后指纹随之删除。插件不保存原文历史。

旧宿主写入的引用可能缺少指纹。如果目标有过修订，且没有可靠的比对依据，`wiki_check` 和关联预览会报告 `unverified_citation`，不把现在同一位置的内容当作已经验证的证据。目标仍为第一版时可按原位置读取。插件无法恢复升级前已经移动的证据。

若被引片段变化，`wiki_check` 与 `wiki_read` 的链接预览会报告 `moved`、`changed_citation`、`ambiguous_citation` 或 `out_of_range`，不把别处文字当成原证据。只有原文在新位置完整且唯一出现时才返回 `suggested_ref`。先读回建议位置、确认上下文，再编辑引用。单独按 `#L2` 打开的仍是当前第 2 行。只改链接标签或把完整 ref 改成指向同一行段的相对路径，都保留原指纹。相同视图中的 `#L2`、`#L2-2` 和 `#L2-L2` 视为同一行。一次关联预览对同一引用页的同一失效目标只提示一次，反向链接检查仍逐次列出原始位置。如果原件内容已经改写，先重读原件核对结论，必要时改引能完整说明新依据的行段。此检查不判断同一句话在新语境中是否还支持结论。

### 核实后确认同一行

例如，原件把第 2 行的限额从 125 改为 160。先读取引用页，用 `wiki_read(ref=原件引用, structured=true)` 核对现行原文、适用范围和两页版本。若行号已变化，应当修改链接。如果相同行段仍能支持结论，可用下列操作明确确认。此例中引用页是第 3 版，原件是第 7 版。

```json
{"dry_run":true,"validate_links":true,"operations":[
  {"op":"confirm_citation","ref":"wiki://lab/objects/guide","expected_revision":3,
   "target":"wiki://lab/source-archive/originals/bill.md#L2","target_revision":7}
]}
```

确认目标必须是该页正文里已有的本地行引用。两端版本均为必填，按执行到该步时的版本检查。预演成功后去掉 `dry_run` 再提交。若有冲突，重新核对两端。确认只更新选定引用的指纹，发生变化时引用页版本加一。不会修改正文，也不会替其他页面确认。重复确认同一内容不会增加版本。

需要更正结论时可在同一批先编辑引用页、再确认，此时 `expected_revision` 要包含前一步修改带来的版本增量。只更换标签或修改周围文字不会重置旧指纹。启用严格校验时，确认涉及的页面还会按批次最终状态核查链接。

### 在事务内检查链接

`wiki_batch(validate_links=true, operations=...)` 检查本批次新增或修改正文的本地链接，也会检查其他页是否仍引用本批次删除的对象。以所有操作结束时的状态为准。只支持原子批次，可配合 `dry_run`。某项返回 `error="invalid_link"` 时，查看 `link_errors` 的引用、行号和原因，整批不会提交。未启用此选项时允许写入尚待补齐的引用。核查范围不包括其他项目和媒体页数，检查能打开的链接也不保证它指向你预期的页面。

用 `max_chars` 续读时，跨越多个窗口的引用在读到最后一个右括号时才进入关联结果。每次续读重新分配该次的关联预算。片段尚未闭合时不会提前展开。

### 从变更的材料追到下游页面

`wiki_check(ref=材料引用, impact_depth=3)` 反向追踪三层本地引用。在 `impacted[]` 里每页只出现一次。沿 `via` 可回到起点，`depth` 是最短距离，`match_ref` 用来核对引用所在行。同一页有多条等长路径时只展示先遇到的一条。列表代表可能需要复核的范围，背景引用也会出现。由 Agent 根据上下文判断是否改动。此模式跳过附件内容及重复文件检查。

一次改了多份材料时，传 `wiki_check(refs=[原件一, 原件二], impact_depth=3)`。一次扫描本项目，`items[]` 按输入顺序返回每个起点的 `ok/ref/revision` 和独立的 `impacted[]`。同一个页面可能对两份材料都有影响。用入链的 `match_ref` 和 `revision` 回读引用行并核对版本。只看直接引用可改传 `backlinks_only=true`，两个选项都不传时返回各自的完整检查。只有反查模式跳过附件内容，完整检查仍要比对重复字节。

`refs` 和 `ref` 任选一个。批量调用中的引用都属于当前或显式选择的同一个项目，外部项目、虚拟条目和非法引用逐项报错。缺失的本地目标返回 `ok=false`、`error="missing_target"`、`revision=null`，仍可追踪指向它的现存页面。无法区分已删除和从未存在的目标。修好入链再跑一次即可复核。

### 搜索时取回命中行引用的依据

`wiki_search(format="grouped", queries=["行业标准", "本地例外"], linked_chars=400)` 会在每个命中的 `linked` 中返回直接引用的文本。每次调用的每个查询组有独立的 400 字关联预算，由组内当前页所有命中按顺序分享。只展开本项目笔记、文本原件及 INDEX 的正文命中行，不展开相邻行、只命中标题的条目或附件内的双括号。依据按原始命中行定位，即使摘要被截短也可取回。查看 `links_truncated` 和单项错误，再决定是否单独阅读。通过搜索实际返回的关联正文和 `wiki_read` 一样计入会话的阅读状态，后续原件更新或删除时可以收到提示。单纯命中标题、预算未覆盖的原件和错误项不登记为已读。

当命中行先指向规则页，规则页再引用原文时，调用 `wiki_search(query="运输专题", format="passages", linked_chars=600, link_depth=2)`。默认只走一层。多层时，每个命中按广度优先展开，`via` 指向上一级，`depth` 从 1 开始。所有层和同组其他命中共用本次的 `linked_chars`。也可用 `max_link_chars` 限制单项长度。

只沿实际返回的中间页文本中写完整的链接继续展开。若中间页恰好截在链接里，下一层依据不会出现。此时检查 `links_truncated`，需要时用 `wiki_read` 单独打开中间页，给足额度再查看引用。某条路径的引用过期时，会按对应的引用页报告问题。另一条独立有效的路径仍可送达原文。

### 合并已经确认的重复页

先用 `wiki_check` 找到重复内容，读回两页判断用途、标题、描述和跨项目引用。两篇可编辑页面的正文须完全相同。下例会在同一事务中将本项目可编辑页面及 INDEX 的可解析入链转向 `into`，保留标签和片段，然后删除 `ref`。保留页沿用自己的元数据，外部收藏、其他项目及纯文本地址不会重定向。若有原始材料引用待删页，合并会失败，避免改写原件。

```json
{"dry_run":true,"validate_links":true,"operations":[
  {"op":"merge","ref":"wiki://lab/objects/copy","into":"wiki://lab/objects/main","expected_revision":2,"into_revision":4}
]}
```

可用顶层 `expected_revision` 同时保护待删页和保留页的初始版本。操作内的 `expected_revision` 和 `into_revision` 分别检查执行到这一步时的待删页与保留页。冲突回执的 `ref` 指向实际冲突的那一页。启用 `validate_links` 后会同时检查被改写的页面。

检查 `items[].rewritten` 中的变更和差异，核实后再提交。提交时按当时的入链重算，预演不会锁住引用这些页面的其他笔记。合并必须由调用方明确指定，不自动推断两份资料的用途相同。

### 大批归档文本原件

相同正文的文本 source 仍复用现有对象。首次用新版归档文本时，会为库中已有文本原件补齐内容摘要。后续按摘要筛选，再逐字节确认。删除或改动正文会同步清理或失效相应记录。文本行尾不同仍视为不同原件，未改变二进制附件、页面和全文检索的语义。
