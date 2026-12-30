# wiki-notes

**让 Codex CLI、OpenCode 和 Pi 共用一份本地项目笔记。** 在 Codex 里和 agent 确定一条退款约定，把它写成笔记。下次用 OpenCode 修退款逻辑时，新会话可以沿项目索引找到这条约定、读它的依据。约定变了，直接改原页，已有链接继续有效。

agent 决定哪些知识值得保存。留下下一次工作会用到的决定、例外和原始资料。一次会话也可以什么都不写。笔记保存在本机，插件无需单独的模型 API key。

## 安装

**从 0.5.x 升级可直接沿用当前库。** 跨宿主传递短游标时，接收端需为 0.5.3 或更新版本。从旧实验引擎切换时，首次打开会自动复制当前笔记，旧库保留。若同一个项目有多份旧库，请先按[旧库迁移与回退说明](plugin/README.md)运行 `--check`。

需要 Python 3.11+。从 npm tarball 安装时，在本机保留一份稳定的全局安装，然后从目标项目运行对应命令：

```sh
npm install --global ./wiki-notes-0.5.20.tgz
wiki-notes install codex      # Codex CLI
wiki-notes install opencode   # OpenCode
```

Pi 可以通过 `pi install --local` 加载解包后的包目录。包发布到公共 registry 后，以上安装来源可改为 `npm install --global wiki-notes`，Pi 可以直接运行 `pi install --local npm:wiki-notes`。已安装命令行的用户可用 `wiki-notes gardener --help` 查看整理调度参数。

### 从 Git 安装

准备 Git、Python 3.11+ 和一个支持的宿主。**在你实际工作的项目目录运行**。先把插件源码克隆到一个长期保留的位置：

```sh
git clone https://github.com/Guanzhw/wiki-notes.git "$HOME/wiki-notes"
```

再按你的宿主选一行：

| 宿主 | macOS / Linux | Windows PowerShell |
|---|---|---|
| Codex CLI | `python3 "$HOME/wiki-notes/integrations/codex/install.py" --project .` | `py -3 "$HOME/wiki-notes/integrations/codex/install.py" --project .` |
| OpenCode | `python3 "$HOME/wiki-notes/integrations/opencode/install.py" --project .` | `py -3 "$HOME/wiki-notes/integrations/opencode/install.py" --project .` |
| Pi | `pi install --local "$HOME/wiki-notes/integrations/pi"` | `pi install --local "$HOME/wiki-notes/integrations/pi"` |

重新打开宿主。Codex 用户还需在 `/hooks` 中核对并信任 wiki-notes 的钩子，然后新开会话。安装器会引用上面的源码目录，移动源码后需要重新安装。已有用户可以直接更新原 checkout。

不确定宿主用的是哪个库时，在目标项目中运行 `wiki-notes doctor`。Git 安装可用 `python3 -B "$HOME/wiki-notes/integrations/doctor.py"`。[查看项目绑定和共享配置](docs/usage.md#检查项目绑定)

## 验证跨会话记忆

在一个测试项目里试一次交接：

1. **会话 A**：「建一页《预发布环境》，写上服务端口是 8317，把这页链接放进项目索引。」工具调用应返回以 `wiki://` 开头的页面引用。
2. **同一项目，新开会话 B**：「预发布服务用哪个端口？请读项目笔记核对。」检查 agent 是否调用了 `wiki_read`，从笔记里读到 **8317**。如果两个宿主都已安装，这一步也可以换个宿主做。
3. **更新约定**：「端口改成 8420，直接更新《预发布环境》。」用第一步的引用再读一次，应当看到 **8420**。

## 给八个专题页补上同一份依据

以退款期限从 30 天改到 7 天为例。先查清适用范围，再把同一条依据写进相关页面。

1. **找原句。** 用 `wiki_search(match="terms", queries=["退款期限是多少", "哪些订单例外"], refs=[...])` 在指定材料中分别找答案。已知编号或术语时沿用默认字面检索。按命中的 `match_ref` 和版本核对原文。
2. **读要改的段落。** 用 `wiki_read(refs=[...], section="国内", total_chars=2000, format="report")` 给八页共分 2,000 个正文字符，不够的按各自游标续读。标题、游标和关联原文另计。
3. **一起提交。** 用 `wiki_batch` 先预演，把 `check_revision` 放在八项章节编辑前，同时为每页带上 `expected_revision`。提交时即使链接仍能打开，只要依据的版本变了，整批就会中止。[完整参数和冲突处理](docs/usage.md#回填多个专题页时保护原件)

今后复核时，`wiki_list(format="changes")` 可以列出与上次成功整理的输入有差异的笔记。把变更引用交给 `wiki_check(refs=[...], impact_depth=2)`，再决定哪些下游结论要更新。[变更清单](docs/usage.md#找到待复核的笔记)

**问题预览默认关闭。** 在项目的 `.wiki-notes.json` 中加入 `"focus_chars": 800`，可以让宿主在提问时附带相关原句。实测它在部分长材料任务中有帮助，在两组新交接题中反而少答对两题。[开关与适用范围](docs/usage.md#可选的问题相关预览)

## 使用时需要知道的事

- **入口自动出现。** 新会话和上下文压缩后，宿主会注入项目索引。agent 可以搜索页面、读取原文、原地编辑；多个 agent 修改同页时，互不重叠的修改可以保留。
- **笔记按项目共享。** 同一 Git 仓库的子目录和 worktree 默认共用笔记，独立 clone 各有自己的库。多个项目可以显式共享一份约定。[跨项目配置](docs/usage.md#子项目与共享记忆)
- **自动整理。** 为项目启动独立 gardener 后，时钟会检查笔记变更并调用所选宿主整理；交互会话关闭后仍可运行。也可以直接请当前 agent 整理某个主题。[配置自动整理](docs/usage.md#自动整理) · [从旧名升级](docs/usage.md#从-wiki-memory-升级)
- **一次更新多页。** `wiki_batch` 可在同一项目里归档附件、新建指南和更新 INDEX。先传 `dry_run=true, validate_links=true` 预演并检查本地链接，确认差异后带上版本条件和链接校验提交。[清单示例](docs/usage.md#一次写入多页和来源)
- **恢复误编辑。** 给只含编辑和可选版本检查的原子批次加上 `return_undo=true`，首次成功时可取得[带版本条件的恢复清单](docs/usage.md#撤回一次误编辑)。调用方保留回执，插件不保存历史正文。
- **核实结论和例外。** 在 `wiki_read` 中指定 `linked_chars=600, link_depth=2`，一次从专题读到规则和依据。原文发生移动时，先核实建议位置再更新引用。行号没变但内容有变化时，读回原件后可[确认现行依据](docs/usage.md#核实后确认同一行)。[按预算读取链接](docs/usage.md#读取时带回链接原文)
- **追踪变更影响。** 用 `wiki_check(ref=原件引用, impact_depth=3)` 查看直接或间接依赖这份材料的页面。核对引用所在行后再判断哪些结论需要修改。[追查下游页面](docs/usage.md#从变更的材料追到下游页面) · [合并重复页](docs/usage.md#合并已经确认的重复页)
- **按问题检索和续读。** `wiki_search(format="passages", queries=[...])` 每个问题默认返回五条精简摘录。用 `line_contains` 限定同一行的额外字面条件，按 `match_ref` 回读原件。需要完整元数据及列号时用 `format="grouped"`。两种格式都为每个问题分别排序、分页并定位匹配行。`snippet_chars` 限制长行摘要，`linked_chars` 按查询分别分配关联原文预算。`wiki_read(format="report", refs=[...])` 可为每篇分别选择章节、行号或续读游标。[查询示例](docs/usage.md#多个问题独立搜索)
- **从正文找到原页。** `wiki_search` 能搜索文本附件和 PDF 正文。将结果的 `match_ref` 交给 `wiki_read`，即可核对原行或页面图表。已有附件无需重新导入。[PDF 工具与中文恢复](docs/usage.md#阅读-pdf-和文本附件)

## 文档与验证

- **安装、升级与排障** · [Codex CLI](integrations/codex/README.md) · [OpenCode](integrations/opencode/README.md) · [Pi](integrations/pi/README.md)
- **接口与配置** · [Agent 工具、批量编辑和共享项目](docs/usage.md) · [Python 与 JSONL 接口](plugin/README.md)
- **0.6.0 验收** · [20 项逐版结果](results/v06/README.md) · [交互报告，下载后离线打开](results/v06/report.html) · [与记忆系统的同题对照](results/compare/README.md)（评测材料在源码仓库中）
- **往期结果** · [0.5 系列的接口验收和外部验证](results/v05/README.md) · [0.4 系列十轮对照和一百次连续交接](results/v04/README.md) · [0.3 系列](results/v03/README.md) · [七轮实验结果及适用范围](RESULTS.md)
- **开发验证** · [Lean 4 证明与 Python 差分测试](verification/README.md)（仅开发者需要）
- **问题反馈** · [GitHub Issues](https://github.com/Guanzhw/wiki-notes/issues)
