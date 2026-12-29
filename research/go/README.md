# OpenCode Go 外部验证

目标是检验在没有手写目录时，由模型组织的入口能否帮助下一次工作找到原件。使用 [LongMemEval-S 清洗版](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f)（MIT），文件摘要、选题条件和可接受的短答形式在 [longmem.py](longmem.py)。这是针对项目改编的外部验证，样本、工具与评分均不同于官方排行榜，也不代表真实用户的长期反馈。

- 500 题中按固定前缀与题号的 SHA-256 排序，更新、跨会话、时间、用户单会话、缺证各取 4 题。开发集先取，保留集继续取，排除同一题号及其缺证变体。可答题限不超过四个词且可定位用户证据的短答。固定比对完整答案及预先列出的同义形式，缺证须答 UNKNOWN。任何额外解释、超限或中断都不补分。
- 每题每组临时空库。程序按时间顺序将所有原始会话归档为 source，每个回合一行，压缩空白，保留助手回复、日期和干扰材料。标题和 ref 由匿名序号和日期生成。移除源题 ID、标注和答案。A 直接使用默认入口。B 先让模型只读所有用户回合，独立编写主题目录，看不到后续问题。脚本只替换占位 ref 并通过严格事务提交 INDEX，失败不修补。该实验只测组织目录，不测自主决定何时写入。
- 使用 [OpenCode Go](https://opencode.ai/docs/go/) 订阅接口和 DeepSeek V4.1 Flash，low、温度 0。真实 Python 引擎和产品的 read、search、list 三个工具。每次答题新会话，同样的提示及工具预算，最多 6 次调用，单次返回上限 24,000 字符。组间轮换顺序。仅 --live 发起请求，要求计费来源为 go。结果只存回答、调用摘要和用量，无密钥、模型思考或原始会话。
- 主指标为 16 道可答题中答对且全部标注用户回合全文送达的题数，另列总正确、4 道缺证、调用失败与截断、完整建库及查询 token。指定原句出现在工具返回中不证明实际推理正确。缓存全额计入，建索引成本分列。每组每题一次。保留集仅用于封版复核，不根据保留集重新选策略或调参。

研发验证单独引入 Lean。先验证历史版本中重复引用会漏掉警告的反例，再验证任意顺序下的证据与警告、原子失败与预演、版本条件与重复请求。以可执行模型和 Python 真实库进行差分核验。修复可复现的程序问题时优先数据一致性，逐项保留属性测试。模型策略变化要求同题主要指标改善，或正确性和证据都持平且总成本至少节约 5%。外部验证不与原有合成百题合并计分。

## 复核 0.5.0

见[验收报告](../../results/v05/README.md)和[检索格式的取舍条件](passages.md)。用带有完整标签的仓库和 Python 3.12。下列命令不访问网络，也不需要 Go 密钥。

```sh
python3 -B research/go/report.py
python3 -B -m unittest research.go.test_results
```

第一条核对数据和脚本摘要、分组、配对、回执标识、模型和计费字段、证据覆盖、调用限制及体积合计。第二条同时核对被测 Git 版本、入选条件、未提交目录的处理，并在 0.4.0 和 0.5.0 候选上重放上一系列的 100 次交接和 6 道引用恢复题。历史任务只重放工具请求，不重新向模型提问。

若要从公开数据重选两组题并重新判分，先下载固定版本的 [LongMemEval-S](https://github.com/xiaowu0162/LongMemEval)，约 277 MB。最后两行用当前插件实测搜索响应并核对逐题字符数。

```sh
work=$(mktemp -d)
data="$work/longmemeval_s_cleaned.json"
curl --fail --location "$(python3 -B -c 'from research.go.longmem import SOURCE; print(SOURCE)')" --output "$data"
python3 -B research/go/report.py --data "$data"
python3 -B research/go/size.py "$data" > "$work/size.json"
cmp "$work/size.json" results/v05/size.json
```

## 重新调用模型

这一步会使用 OpenCode Go 订阅额度。仅在已配置 `OPENCODE_API_KEY` 的终端中执行。脚本每题先检查额度，只使用 [Go 接口](https://opencode.ai/docs/go/)。会将公开评测题及该题临时库的相关文本发给模型。无需用户知识库、宿主进程或可执行命令工具。两次运行的生成结果、用量和时延可有差别。下列命令沿用上一步的临时目录，分别检出原始测量提交。

```sh
git clone --quiet --no-hardlinks . "$work/base"
git clone --quiet --no-hardlinks . "$work/new"
git -C "$work/base" checkout --quiet --detach 98e03b1
git -C "$work/new" checkout --quiet --detach 87c6851
python3 -B "$work/base/research/go/live.py" "$data" "$work/pilot.json" --split pilot --arms AB --live
python3 -B "$work/new/research/go/live.py" "$data" "$work/candidate.json" --split pilot --arms A --live
python3 -B "$work/base/research/go/live.py" "$data" "$work/control.json" --split holdout --arms A --live
python3 -B "$work/new/research/go/live.py" "$data" "$work/final.json" --split holdout --arms A --live
```

脚本逐题保存。使用相同的提交、测量程序、分组和输出路径可从未运行的题目继续。已记为失败的题保留原结果。复核文件保存了短答、回执摘要、工具参数名及散列，无法据此独立证明账单真实性、恢复工具原文或确定每次调用具体使用了哪种搜索格式。原始语料和服务密钥均不进入仓库。

## 补充的两组新题

[补充协议](rounds.md)使用相同数据摘要、冻结的提示和评分。A 与 I 的首题及保留集对照来自 `4c797d4`。I 首题遇到原件中的既有坏链，目录校验中断。从下一题起使用只检查 INDEX 的 `f73f1b3`。开发集 B 的提交为 `151e075`，复核 B 的提交为 `245fa96`。在带 Git 历史的仓库中离线复核，最后一条需要上文下载的数据文件。

```sh
python3 -B research/go/followup_report.py
python3 -B -m unittest research.go.test_followup
python3 -B research/go/followup_report.py --data "$data"
```

这会核对每次测量的 Git 提交、当时的脚本摘要、两轮共 80 道互斥题、按回合的证据标记、短答、回执、配对差异及目录成本。目录试验第一题没有完成，没有给缺失的模型请求估算用量。重测大文件时，在 Linux 中运行 `python3 -B research/go/files.py v0.4.4 v0.4.5`。

重新进行补充实验会使用订阅。使用前文的临时目录和固定语料，分别检出 `f73f1b3`、`151e075` 和 `245fa96`，在各自根目录运行下列对应命令。A 组采用修复后的脚本，从第一题完整执行。I 组重新测量不模拟那次中断。新生成结果不能替换原记录。

```sh
# f73f1b3
python3 -B research/go/followup.py "$data" "$work/next-ai.json" --split next --arms AI --live
python3 -B research/go/followup.py "$data" "$work/confirm-a.json" --split confirm --arms A --live
# 151e075
python3 -B research/go/followup.py "$data" "$work/next-b.json" --split next --arms B --live
# 245fa96
python3 -B research/go/followup.py "$data" "$work/confirm-b.json" --split confirm --arms B --live
```
