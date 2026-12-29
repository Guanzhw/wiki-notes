# 接口与验证清单

后续修改沿用[项目纪律](../../AGENTS.md)和[原有工程原则](../../research/v03/README.md)。用户决定语义和取舍，程序保证位置、批次和可重复计算。下表按实际使用场景给出入口。已具备的基础能力包括此前版本的功能。

| 要解决的事 | 当前用法和边界 | 可重放证据 |
|---|---|---|
| P0 · 8 页回填、指南与 INDEX 同步 | `wiki_batch` 顺序执行创建、编辑、删除和别名替换。默认原子，可预演、带版本及链接校验、幂等重试。每项均有索引和结果。 | [8 页及 INDEX](../../integrations/test_batch_properties.py) |
| P0 · 35 份混合来源 | 同一清单 12 PDF、7 HTML、4 ZIP、12 文本。路径归档保留原件，普通 ZIP 只存原件，可提供转录。 | [清单与字节核对](../../integrations/test_batch_properties.py) · [大文件实测](r05.md) |
| P0 · 局部读取 | `wiki_read` 支持旧片段和对象 schema，按章节、段落、行号、上下文、字符预算、游标、PDF 物理页选取。`refs` 可逐篇选取和续读。 | [行与窗口](../../integrations/test_retrieval_properties.py) · [混合读取](r02.md) |
| P0 · 多位置与多问题 | `grouped` 每题独立分页和排序，同一行所有起始列可查。`passages` 返回精简摘录和可回读引用。可按对象、范围、章节和同一处原文的额外字面条件筛选。旧联合搜索保持兼容。 | [格式等价性](../../integrations/test_passages.py) · [限定词](r03.md) |
| P0 · 原材料正文 | page、文本 source 及可解码附件可直接查正文。PDF 按需提取，失败或不全返回状态和告警。可在创建附件时提供 `search_text`，无需另建页面。 | [中文及部分失败](../../integrations/test_document_search.py) · [物理页](../../integrations/test_document_properties.py) |
| P1 · 元数据、排序与新鲜度 | 标题、arXiv、类型、更新时间各有过滤条件。已提交正文同步可见。分组或报告返回版本、`index_status` 及告警。仅元数据搜索和提取失败均不能推断全文无此词。 | [排序与写后即读](../../integrations/test_retrieval_properties.py) |
| P1 · 并发、原子性 | 全局条件看批次初始快照，单项检查执行时版本。独立进程在同页竞争时仅允许一个基于同一旧版本的修改，同键重试只提交一次。 | [独立进程](../../integrations/test_batch_properties.py) · [Lean 模型](../../verification/Wiki/Batch.lean) |
| P1 · 笔记间联系 | `wiki_check` 检查入链、坏链、孤页、重复项及间接影响。核对更正后的同位置引用须显式确认，不能靠换写地址绕过。 | [历史反例](bindings.md) · [多路径和合并](../../integrations/test_evolution.py) |
| P2 · 看差异与纠错 | 预演提供编辑差异，`reason` 随请求回传。`return_undo` 为编辑型原子批次返回调用方持有的恢复清单。过期拒绝整批恢复。 | [恢复与非持久化](r04.md) |
| P2 · 稳定解析 | `wiki_read`、`wiki_list`、联合 `wiki_search` 都能用 `format="report"` 取得 `items`，`wiki_batch` 自带逐项状态。分组搜索使用 `groups[].hits`。MCP 原生媒体与结构化结果按宿主能力交付。 | [MCP](../../integrations/test_read_reports.py) · [Pi](../../integrations/pi/test-pi.mjs) · [OpenCode](../../integrations/opencode/test_adapter.mjs) |
| Lean · 可复核 | 证明从已解析引用和已存在页面的编辑模型出发。另在隔离数据库中逐次比对真实状态，包含预演、撤回、重试和中途变更。 | [22 条定理和验证边界](../../verification/README.md) |
| 使用反馈 · 独立验证 | OpenCode Go 的实际模型请求只使用公开数据。短答、证据、时间推理、缺证、目录成功率及用量分开判读。 | [补充实验](README.md) · [第一次实验](first.md) |

## 保留的边界

- 为防误覆盖，提供检查、预演、条件写入和显式恢复。项目不维护永久版本历史和审计日志。恢复清单需由调用方在首次成功时取得，无法还原已经删除的原件或丢失的回执。
- 新接口保持可选。兼容旧版的小库数组和纯文本原件，统一脚本应显式请求报告。不同宿主对媒体块的交付方式仍有差异。
- 仍依赖本机 PDF 解码工具或调用方提供的文本。不能从附件名推断正文已检索。当前验证不提供 OCR、超大附件上限或跨项目事务方面的保证。
- 自动建立主题目录以实验标准判断，未把评测用的特定语料或回答规则引入生产。独立任务的模型评分不能代替真实项目的长期使用反馈。
