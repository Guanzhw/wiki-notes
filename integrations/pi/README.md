# Pi coding agent

这个包给 Pi 提供 wiki-notes 的原生工具，并在模型处理项目任务前加入当前索引。安装和读取依赖本地 Python 和完整的 wiki-notes 仓库。已使用 Pi 1.7.0、Node 24 和 Python 3.12 在 Linux 上验证。

页面编辑、INDEX、媒体和各宿主能够返回的内容见[统一工具示例](../../docs/usage.md#维护页面和媒体)。

## 安装

在想使用记忆的项目中运行以下命令。把路径换成 wiki-notes 仓库在本机的绝对路径，安装后保留这个目录。Pi 直接从仓库加载扩展。

```bash
pi install --local "/absolute/path/to/wiki-notes/integrations/pi"
pi list
```

重新打开 Pi，或在现有会话运行 `/reload`。Pi 会在受信任的项目里加载项目级配置。希望所有项目都能使用时，运行 `pi install "/absolute/path/to/wiki-notes/integrations/pi"`。个人安装仍按工作项目分别保存记忆。只试用一次也可以运行 `pi -e "/absolute/path/to/wiki-notes/integrations/pi/index.js"`。[Pi 官方包管理说明](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/packages.md) · [扩展说明](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md)

扩展会调用 `python3`，在 Windows 上尝试 `python` 或 `py -3`。需要指定解释器时，设置 `WIKI_NOTES_PYTHON` 为可执行文件路径。Python 桥接和笔记存储只使用标准库，扩展使用 Node 内置模块。

## 验证

1. 在项目的第一个 Pi 会话里说「请调用 wiki_create(kind="source", text=...) 保存原文：测试集群使用端口 8317。」确认工具返回来源引用。
2. 在同一项目里新建会话，问「测试集群使用什么端口？请用 wiki_read 核对出处。」索引会含上一会话保存的观察或通往原件的链接。
3. 其他会话写入新资料后，宿主会在下一条用户任务自动准备索引。压缩后首次继续执行时会自动刷新。

| 工具 | 参数 | 作用 |
|---|---|---|
| `wiki_create` | 正文或附件 | 创建可编辑页面或保存附件原件 |
| `wiki_edit` | `ref, before, after` | 修改正文、标题、说明或 INDEX |
| `wiki_search` | `query` 或 `queries` | 按引用合并，或传 `format="grouped"` 独立分页 |
| `wiki_batch` | `operations` | 在同一项目中预演或提交多项新建、编辑和删除 |
| `wiki_check` | 可选 `ref` | 核查反向链接、坏链、孤立条目和重复正文 |
| `wiki_delete` | `ref` | 删除当前记忆中的来源并更新索引 |
| `wiki_read` | `ref` 或 `refs` | 读取一篇或按顺序打开多篇原文 |
| `wiki_list` | 可选 `format`、`limit`、`cursor` | 默认列出 25 项，`refs` 只列引用，按 `next_cursor` 翻页 |

Pi 提供当前目录和会话 ID，Python 桥接确定项目。扩展在 Pi 的 `context` 钩子中为当前请求临时加入最新索引，原始会话记录保持原样。压缩后的下一次请求会重新准备索引。工具直接读取当前笔记。

## 离线宿主回归

在仓库根目录运行下列命令。第一行安装固定版本的测试宿主，后两行分别运行 SDK 和真实 CLI 会话回归，都使用临时目录。

```bash
npm install --prefix /tmp/wiki-pi-sdk @earendil-works/pi-coding-agent@1.7.0
node integrations/pi/test-pi.mjs /tmp/wiki-pi-sdk
python3 -B integrations/pi/test_cli.py --binary /tmp/wiki-pi-sdk/node_modules/.bin/pi
```

回归覆盖个人安装、受信项目的本地安装、工具注册、独立会话之间的读写、实际传给模型的消息转换、独立仓库隔离、压缩后索引刷新。测试由 SDK 写入合成压缩摘要并触发真实的压缩完成事件，使用临时记忆库，全程无模型推理。

第三条命令先启动两个独立的 Pi CLI 进程。第一个会话按本地协议应答调用 `wiki_create` 写入随机生成的事实。第二个会话的问题不含该事实。测试在它的首次出站请求中核对索引正文和链接，再要求 Pi 通过 `wiki_read` 打开原件，并逐字比对工具事件与后续请求里的原文。随后启动 RPC 模式的 Pi CLI，在同一会话中触发真实 `compact`，核对返回的摘要和压缩后下一条用户消息携带的最新项目索引。终端会打印写读两次会话的 ID、回环请求数、写入回执摘要，以及压缩检查结果。

真实 CLI 回归还用两个固定种子生成不同尺寸和像素的 PNG。写入会话归档图片后，测试删除项目中的输入文件，另开会话通过引用读取。回环服务逐字节核对下一次请求的原生图片块。

当前用户消息已经带附件时，agent 可用 `wiki_create(attachment_number=1)` 保存第一个附件，按消息中的附件顺序从 1 编号。附件由宿主提供本地字节或文件位置。回归使用 CLI 的真实附件输入，在另一会话读取并核对图片内容。
