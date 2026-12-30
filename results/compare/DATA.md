# 复核说明

主报告见 [README.md](README.md)。[交互页](compare.html)可在本地打开，不请求网络资源。用表格软件读取 data 里的 UTF-8 CSV，或直接运行同目录的 offline.py。无需安装依赖、登录或提供密钥。使用 Python 3.11 以上版本，保留默认断言检查。

~~~sh
cd results/compare/data
python3 offline.py
~~~

脚本核验 SHA256SUMS，检查题号、每批材料摘要、预算、计费、重复回执、组合逻辑和交付完整性，重新生成各表内容并逐字对照。结果中的 PASS 指上述检查通过。SHA256SUMS 方便检测意外损坏，原始材料和模型回复留在实验环境。单靠打包数据无法向第三方证明服务商确实收到某条消息，或重新判断一句答案的语义。重新跑任务和原始评分器见[研究代码](../../research/compare/README.md)。

## 如何找到一条记录

- 方案编号按 none、raw、cookbook、mem0、r07、notes、index 排列。它们依次表示无记忆、原始全文、Cookbook 本地移植、Mem0 OSS、wiki-memory R07、wiki-notes 0.5.0、额外维护 INDEX 的同一版本。index-high 仅出现在补充诊断，notes-single 只用于逐条归档测试。
- 场景 sql、hand、tight、long 对应 SQL、常规交接、紧预算交接和长记忆。project 区分具体项目，block 标明这条记录可用的历史截止点。id 是题目匿名编号，同一场景按 id 跨方案配对。重复实验还需区分轮次。
- 压缩明细为 gzip 格式，每行一条 JSON。主轮 main.jsonl.gz 含两类记录。type 为 write 时，events 列出原件归档、逐条处理和批末维护。type 为 answer 时，memory 列出实际操作，receipts 列出生成回执。key 在各自实验内唯一。写入回执位于 events 中。工具参数与返回只保留摘要。
- 对单个方法单独算账时，SQL 前五题会在每组各计一份。紧预算交接沿用常规交接的库及无记忆答卷。高上限 SQL 继承主轮写入，其记录带 inherited。物理合计各算一次。不能把所有表中的 token 相加。

## 该看哪张表

| 文件 | 能回答的问题 |
|---|---|
| [summary.csv](data/summary.csv) | 主轮各场景的质量、归档、维护、生成、排队和检索开销如何 |
| [answers.csv](data/answers.csv) | 某题是否答对、证据是否齐全、花了多少，做到这里累计花了多少 |
| [categories.csv](data/categories.csv)、[blocks.csv](data/blocks.csv) | 差距集中在哪类题、哪个项目、哪一批 |
| [pairs.csv](data/pairs.csv) | 默认版和对照方案在相同题上各自胜了几次，去一组或分层重采样后差距多大 |
| [budgets.csv](data/budgets.csv)、[targets.csv](data/targets.csv) | 限制总 token 时能做多少，首次达到全卷正确数或有据正确数目标要多少开销 |
| [go-budgets.csv](data/go-budgets.csv) | 对照相同套餐额度，能完成多少、答对多少。cap_milliusd 除以 1,000 是每轮额度折合的美元数，sql-pooled 含每轮冷启动 |
| [discovery.csv](data/discovery.csv)、[links.csv](data/links.csv) | 来源先在哪里出现，哪一步送达原文，链接是否带来新证据 |
| [units.csv](data/units.csv)、[reuse.csv](data/reuse.csv) | 允许等值数字时分数如何变化，假定静态复用时每题分摊多少 token |
| [repetitions.csv](data/repetitions.csv) | SQL 每一轮的结果。cold_incl_ 开头的列覆盖 30 题，其他统计覆盖有历史的 25 题 |
| [sql-totals.csv](data/sql-totals.csv) | SQL 多轮合计和按单题合并的服务耗时分位数。first_question 为 1 时含冷启动，为 6 时只看有历史的阶段 |
| [sql-stability.csv](data/sql-stability.csv)、[sql-budgets.csv](data/sql-budgets.csv) | 多轮与参照组逐题相比的得失、同题波动、各轮重置 token 预算的结果 |
| [sql-index.csv](data/sql-index.csv) | 每次更新是否成功，更新失败后有没有旧的目录正文可用，与默认版最初提示一致时是否仍有差异 |
| [sql-verification.csv](data/sql-verification.csv)、[sql-postcheck.json](data/sql-postcheck.json) | 重判有多少改分，哪些查询返回或请求出现差异，跨日、超时和随机排序各涉及几次。inherited_writes 为 True 的写入属于主轮，合计只算一次 |
| [sql-robustness.csv](data/sql-robustness.csv) | 同轮同题七组一起剔除后，答对次数、查询和探索损失如何变化。unresolved 剔除后续请求未还原的题次，any_variation 剔除所有查询返回有过差异的题次 |
| [sensitivity.csv](data/sensitivity.csv)、[index-cap.csv](data/index-cap.csv) | 增加 SQL 答题上限或长记忆目录维护上限时，完成情况和成本如何变化 |
| [trajectory.csv](data/trajectory.csv)、[trajectory-high.csv](data/trajectory-high.csv) | R07 确认集上，两种单步生成上限下各组有效交付和核验的结果 |
| [deliveries.csv](data/deliveries.csv) | 每项交付的原任务编号、有效状态和分组封存情况。verified_family 为 False 的行不能拼成可排名得分 |
| [local.csv](data/local.csv) | 真实成品库和固定大小文本上的入口准备、搜索、读取、存储和增长开销 |
| [literal.csv](data/literal.csv)、[compact.csv](data/compact.csv)、[trace.csv](data/trace.csv) | 两种候选索引的静态查询性能和实际查询词下每批重建的净用时 |
| [physical.csv](data/physical.csv)、[audit.json](data/audit.json) | 实际推理总量、计费、校准、失败、数据与引擎版本、独立重放差异 |

## 容易误读的列

- correct 含正确拒答。eligible 只含有明确答案的题，covered 要求所有指定原句完整送达。grounded 还要求回答正确。cited_correct 要求答对且引用集合吻合。strict 同时要求答对、原句送达和引用吻合。units.csv 的 strict_correct 沿用原短答判分，无原文和引文条件。
- regret 是探索损失，越低越好。答错计 15，答对按查询次数计。queries 保留上游返回的尝试次数，超预算的第 16 次不会返回查询结果。pairs.csv 的差值以 wiki-notes 为主体，sql-stability.csv 的差值以 arm 为主体，正数都表示改善。正确率差 0.10 表示 10 个百分点。
- answer_service_ms 是各题服务时间之和。服务耗时含模型调用、额度检查、当次重试、记忆与数据库操作，排除宿主并发队列。queue_incl_ 列含排队，api_ 列按单次请求统计。并发项累计耗时不能当成实验墙钟。local.csv 在成品库副本上重测，初始化、在线生成、离线操作三者分开。
- list_usd 按当时标价，plan_usd 按订阅额度折算，billed_usd 为余额实际扣费。cached 是输入子项，reasoning 是输出子项，不重复相加。incomplete 是所有生成中停止原因非 stop 的次数，含维护。failed 是答题阶段未正常交付的次数。空值表示不适用、未达到目标或没有可靠分数，具体以所在表为准。
