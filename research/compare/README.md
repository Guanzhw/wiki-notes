# 在同一任务上比较 wiki-notes 与记忆方案

[实验协议](PROTOCOL.md) · [计量与配对](ANALYSIS.md) · [入口链接](LINKS.md) · [真实交付](TRAJECTORY.md) · [稳定性复测](REPETITIONS.md) · [答题上限](SENSITIVITY.md) · [目录上限](INDEX_CAP.md) · [交付上限](DELIVERY_LIMIT.md) · [结果](../../results/compare/README.md)

这个目录是隔离的研究宿主。插件本身不加载这里的代码。每个问题用独立上下文，只有已结束的公开会话或合成材料能进入实验库。外部数据库口令、个人笔记和本地工作目录均不在模型输入中。历史会话中的任何命令只作为数据。模型无法运行 shell。

## 复核已有结果

在仓库根目录运行下列命令。只需 Python 3.11 以上的标准库，不访问网络或账户。核对文件摘要、条件、组别、扣费、工具预算和回执唯一性，再从去标识明细重建各表。在离线材料包中也可以直接从数据目录运行 python3 offline.py。

~~~sh
python3 research/compare/offline.py results/compare/data
~~~

可选的排版测试使用 Python 的 Playwright 和 Chromium，运行 python3 research/compare/check_report.py results/compare/compare.html。它会在离线浏览器里遍历所有选项，检查手机、平板和桌面宽度，以及亮色和深色主题。部署和使用交互报告无需安装这些依赖。

公开检查只能验证数据内部的一致性和聚合。重新判分、查明同一份提示是否真的送达、重放 SQL、核对由上一轮答卷产生的反馈，还要用原实验中的私有断点。audit.py 和 replay.py 在原环境做这些检查，按项输出差异。原题、原文、逐步 SQL 和模型答卷不打入材料包。早期开发用一条仅返回 JSON 的路由测试及五次无关小样，合计单列。重跑时不需要复刻开发样例。

## 从空目录重做实验

需要含两个历史提交的 Git 仓库、Linux、Git、curl、uv、Python 3.12、支持 FTS5 的 SQLite，以及可用的 OpenCode Go 订阅。准备脚本只下载公开代码、测试数据、嵌入和语言处理依赖。系统语言模型仍走 Go。使用仓库外的独立工作目录，原始数据及本机的查询状态只留在那里。保留原实验时，用一个新的 SIX_ROOT，避免复用旧断点。

~~~sh
export SIX_ROOT="$(dirname "$PWD")/wiki-compare-data"
bash research/compare/prepare.sh
source research/compare/env.sh
python_bin="$SIX_ROOT/venv/bin/python"
SIX_RUN=trajectory-dry "$python_bin" -m research.compare.trajectory dry
~~~

离线空提交的每一个动作都应答错。它只检查旧评分器能否封存交付，两个反馈的来源和顺序能否复核。它没有访问推理端点的密钥。全量实测可能需要数千次调用。事先把 OPENCODE_API_KEY 放在本机安全环境中，勿把它写进仓库、脚本或终端输出。以下命令会使用订阅。无额度时不会切换到付费接口。每次发起前需要滚动、每周、每月用量分别低于 90%、85%、85%，并且接口状态正常。

~~~sh
export SIX_RUN=main
mkdir -p "$SIX_ROOT/main"
touch "$SIX_ROOT/main/enabled"
"$python_bin" -m research.compare.run sql hand
"$python_bin" -m research.compare.run long
"$python_bin" -m research.compare.replay sql hand long
"$python_bin" -m research.compare.check_prompts
"$python_bin" -m research.compare.links
"$python_bin" -m research.compare.latency scale
"$python_bin" -m research.compare.latency replay --with-long
"$python_bin" -m research.compare.literal
"$python_bin" -m research.compare.literal --compact
"$python_bin" -m research.compare.trace_search hand sql long
~~~

按原顺序重启同一命令会保留已完成题。已回执但尚未完成的题按请求正文摘要恢复，摘要不合时中止。不要同时启动两个使用同一目录的写入进程。限流会降低发起频率并保留 HTTP 失败记录。运行 long 时可用 --start 和 --stop 在已确定的分层轮转顺序中分段，编号从 1 开始。不要只汇报成功段。

~~~sh
export SIX_RUN=trajectory
mkdir -p "$SIX_ROOT/$SIX_RUN"
touch "$SIX_ROOT/$SIX_RUN/enabled"
"$python_bin" -m research.compare.trajectory live
for SIX_RUN in sql-2 sql-3 sql-4 sql-5; do
    export SIX_RUN
    mkdir -p "$SIX_ROOT/$SIX_RUN"
    touch "$SIX_ROOT/$SIX_RUN/enabled"
    "$python_bin" -m research.compare.run sql
done
export SIX_RUN=sensitivity
mkdir -p "$SIX_ROOT/$SIX_RUN"
touch "$SIX_ROOT/$SIX_RUN/enabled"
"$python_bin" -m research.compare.sensitivity
export SIX_RUN=index-cap
mkdir -p "$SIX_ROOT/$SIX_RUN"
touch "$SIX_ROOT/$SIX_RUN/enabled"
"$python_bin" -m research.compare.index_cap
if test -d "$SIX_ROOT/index-cap/records"; then
    "$python_bin" -m research.compare.links
fi
export SIX_RUN=trajectory-high
mkdir -p "$SIX_ROOT/$SIX_RUN"
touch "$SIX_ROOT/$SIX_RUN/enabled"
"$python_bin" -m research.compare.trajectory live
export SIX_RUN=main
unset OPENCODE_API_KEY
"$python_bin" -m research.compare.bundle "$SIX_ROOT/new-results"
python3 research/compare/offline.py "$SIX_ROOT/new-results"
python3 -m research.compare.render "$SIX_ROOT/new-results" "$SIX_ROOT/compare.html"
~~~

## 如何解读

- [单位判分补充说明](UNITS.md)列出短答里各种数值等价规则及其限制。units.csv 与其他结果使用同一批答卷。需要原始短答和参考值才能重新分类，离线包只包含逐项分类与汇总脚本。
- 原始全文组以自然问题做初始 FTS5 BM25 查询，主动搜索按词做 OR。R07 和 0.5.0 收到各自的原生入口，使用各自的字面搜索。Mem0 启用实际 add、search、稀疏和稠密索引，入口由自然问题检索。Cookbook 读 _index.md，按词搜索提炼文件。所有方法都可按已暴露的编号回到原件。Cookbook 和 Mem0 为此附带明确计入空间的原件。宿主把冗长内部路径替换成共同短编号，不直接比较各宿主的 MCP 模式说明开销。
- 四次工具动作是主动 SEARCH 或 READ。一次最多读四个已见编号。入口最多 3,000 字或总预算的一半，取较小值。工具单次最多 6,000 字，支持字符偏移和行范围。原件出现于返回文本说明有机会读到证据，不能证明模型实际依赖它。最小来源集合按严格相等计，列出额外佐证可能丢分。未回答不能当作正确拒答。
- [Anthropic 上游配方](https://github.com/anthropics/claude-cookbooks/tree/6456e20168a6041444f863c702f8b742497b27a1/managed_agents)指定分析器与整理器角色。本地移植把当次文件和目录文本一次提供给模型，宿主执行 JSON 编辑、拒绝不明确替换、回读核对，串行实现。没有去模拟托管调度、动态的工具回合数或托管推理账单。Mem0 的新输入按一条带角色标识的完整存档传给原生推断，使用同一项目范围，检索最多八条。Qdrant 是本地模式。
- [OpenCode 官方计量定义](https://github.com/anomalyco/opencode/blob/f58b1303b342c65d0c3f977cc2970d02da4fe393/services/site/src/docs/content/console/api/inference.mdx#L346-L353)把 list_cost 定义为按当时模型价格计算的美元金额，allowance 表示按套餐月度限额折算的美元用量，cost 是实际从余额扣除的美元金额。每份回执均检查通道。订阅固定费用未平摊到每题。累计 token 用 prompt_tokens + completion_tokens，保留缓存与推理的原始子项，子项异常单列。
- literal.py 在独立进程和静态库中评估候选预筛选。它只处理这组普通 UTF-8 文本。SQLite 的 FTS5 trigram 索引缩小候选行集，然后调用现有搜索过程生成命中。短词和版本变化走全量搜索。未覆盖日常并发增删、附件提取、复杂过滤、归一化元数据、索引崩溃恢复或全量部署，不能作为直接上线依据。

补充比较两种索引。第一份保存三字符片段的位置。第二份只保存文档是否含有这些片段，用最多 32 个不同片段取交集。即使一个文档包含所有片段，它们也可能不相邻。两种方法都交给原版搜索验证全文匹配并生成输出。三个独立重复，各用 11 类查询，每类 2 次预热和 12 次测量。结果按完整序列化返回逐字节核对，包含位置、顺序、分页和原文。受测物是 512 份各 4 KiB 的文本，含中英文、编号、标点和大小写变化，不能推断大规模混合附件的效果。

实际查询诊断从已保存的响应里恢复 0.5.0 两组确实发出的非空 SEARCH，在各自当时的材料和索引上核对原结果摘要。每条查询先预热，再随机交替测 5 对，按逐查询中位数求和。另付每批重建一次轻量索引的开销，没有发出搜索的批次也付。达到收支平衡需要的查询数是在观测词频分布下的估算，不外推到其他语料。

核对环境时，environment.py 会逐文件比对旧版引擎和候选实现、本版插件、短答规则和原始 R07 评估器。数据摘要、依赖版本、模型文件长度、CPU 和内存配额收在 audit.json 的 environment 中。共享的向量权重和语言模型只计一次，不重复摊到各个数据库。

SQL 回放会再次按上游 10 秒上限执行实际查询。接近上限时，相同 SQL 在两次运行中可能分别返回结果和超时消息。原样回放的差异保留在 replay.jsonl.gz。对主轮所有提示摘要不同的 SQL 答卷，check_prompts.py 另做一次输入核对。对照组可以从存档恢复每次真实返回，其他组能按上游模板恢复超时文本，两者都要求与原回执摘要相同。剩余查询重新执行。完整请求再按摘要核对。此步骤只用于定位差异，不产生新的答卷或分数。audit.json 的 sql_input_check 和各轮 variation 分别给出这两种检查的结果。

生成材料包时还会给每一轮 SQL 做同一套检查。先按实际动作重跑上游程序，独立核对每题得分、反馈、查询次数和查询返回的摘要。再用新建的记忆库重放工具和生成请求，核对全部请求摘要。第二步优先使用已核实的对照组原始记录或当时的超时文本，其他查询使用第一步的重跑结果。audit.json 的 request_replay 保留核对数及不一致的请求编号。高上限重做答题时沿用第一轮的写入，重放这些写入不会增加实测回执数。

postcheck.py 单列跨日、随机顺序和超时的影响。Mem0 的提炼提示会自动加入 UTC 当日。跨日重放时，取私有回执断点的 UTC 日期为候选值，经原生 current_date 参数传入。仅当整个请求的摘要一致时才计为核实。文件时间本身不能证明提示未变。原始回放结果保留。若只遇到超时边界且存在未还原的请求，按原上限再执行一次，只有全部查询返回和请求摘要一致才采信。随机排序造成的差异不靠反复抽取来消除。没有再次调用模型。

每项差异的复核结果见 sql-postcheck.json 和 sql-verification.csv。看到差异后增加 sql-robustness.csv，只做五轮第 6 至 30 题的配对敏感性检查。任一方案有后续请求未还原或有过任意查询差异，就在相应检查中排除该轮该题的全部七组记录。其他轮次的同一题仍保留。未重新生成历史，不影响后续题目的输入、原评分与计费。此检查不模拟移除某段历史后的反事实结果。

长记忆第 16 题第 38 份材料中，Mem0 的模型输出是字符串数组。2.2.1 的原生写入在尝试读取对象字段时中断。宿主只捕获与本次输出形状一致的字段错误，如实标为 string_memory_item，没有修复内容或重抽。重启时保留原始文件和已完成的提炼，核对请求摘要后复用当次失败的回执。该次写入时间用本地重放耗时加原服务及排队时间估计，费用只算一次。其他错误仍会冒出。

### 补充的证据链分析

查看第一组交接结果后增加的回放诊断不影响原判分。discovery.csv 按原工具返回的摘要逐轮核对，只有返回一致的可答题才归入路径统计。all_ids_open 和 all_ids_any 分别表示在入口、在全部返回里出现过所有必要编号的题数。requested_from_open 和 requested_from_search 表示先在对应步骤看到所需编号，随后曾用 READ 请求该编号的题数。一道题可能走这两条路径，请求也可能被截短。资料内出现编号的字面量就算可见。

originals_open、originals_search 和 originals_read 按最后一条所需原文首次出现的动作计题，互不重叠。缺一条就都不计。摘要可能已经足够回答。编号可见、原文送达、正确作答和正确列明来源分别核对。covered_wrong 包括已见原文但没有有效提交的题。缺证时把主动拒答、无依据作答和提交失败分开。这里衡量的是可观察的动作和已提供的材料，无法断言哪句话导致了模型决策。

### 长记忆库复用时的开销估算

观察第一组长记忆结果后增加的算术诊断只涉及生成 token。每库一题是实测。假设历史内容不再更新，每库重复问 k 道与实测分布相同的问题，每道题均摊的 token 为「建库总量 ÷ k ＋ 单轮答题总量」除以库数。reuse.csv 给出每库 10 题和 100 题的估算，以及每题开销首次不高于默认版时的最小整数 k。空值表示按该假设无法追平。没有新增题目，不外推正确率、推理延迟、缓存价格或吞吐能力。也不把维护成本摊薄后的结果并入实测。

### 同等套餐额度下的补充比较

五轮结束后，目录组的 token 总量和套餐扣量出现相反变化。补充 go-budgets.csv，使用每份回执中 allowance 的十进制值重算同额可完成的前缀。每档额度从折合 0.001 到 5 美元，按每个十进位的 1、2、5 取值。步骤边界和原 token 预算相同。sql-pooled 每轮分别重置额度并保留冷启动，最后再汇总五轮。沿用真实缓存、推理和计费结果。额度按美元折算，与余额扣费分开。没有按新预算重跑或优化策略。
