# OpenCode 接入 wiki-notes

从本仓库根目录运行安装器，`--project` 指向要让 OpenCode 使用记忆的项目。保留这一份 checkout 和安装时的 Python 解释器。安装器在目标项目生成一个 `.opencode/plugins/wiki-notes.js` 加载文件。已有的 `opencode.json` 配置可以继续使用。

Linux、macOS 或 WSL（Python 3.11+）

```bash
python3 integrations/opencode/install.py --project /path/to/your-project
cd /path/to/your-project
opencode
```

Windows PowerShell（Git 与 Python 3.11+；示例路径换为自己的项目）

```powershell
py -3 .\integrations\opencode\install.py --project 'D:\WorkSpace\my-project'
Set-Location 'D:\WorkSpace\my-project'
opencode
```

已经打开的 OpenCode 请在该项目重新启动或重载插件。OpenCode 1.x 会按其标准插件流程安装它自己的 `@opencode-ai/plugin` SDK。移动仓库或 Python 后，重跑安装命令即可更新加载文件。删除项目的 `.opencode/plugins/wiki-notes.js` 即可卸载接入，已写入的记忆仍可供其他宿主读取。加载文件引用当前机器的绝对路径，团队成员应在各自的机器上运行安装器。

页面编辑、INDEX、媒体和各宿主能够返回的内容见[统一工具示例](../../docs/usage.md#维护页面和媒体)。

## 跨会话验证

1. 在第一场会话说「请调用 `wiki_create(kind="source", text=...)` 保存原文：测试服务监听 8317 端口。」确认工具写入成功。
2. 在相同项目新开会话问「这个项目的测试服务监听什么端口？请用 `wiki_search` 找到依据。」检查答复和工具返回的逻辑来源。
3. 要删除一条记忆，让 agent 对来源引用调用 `wiki_delete`。
4. 要看完整原文，让 agent 用 `wiki_read` 打开来源链接。`wiki_list` 列出当前可读的页面。

OpenCode 2 在主模型请求的 system 中加入索引。OpenCode 1.19 在即将发出的用户消息中附上导航。每次组装上下文时读取当前导航，工具可以在同一回合读到刚写入的笔记。

两个版本使用同一个 Python 存储实现。使用同一个操作系统用户、项目和存储设置时，其他支持的宿主也能读取这些原件。`WIKI_NOTES_STORE` 可指定存储目录，`WIKI_NOTES_PROJECT` 可显式绑定项目。OpenCode 连接远端 server 时，安装器要在运行该 server 的机器和 checkout 中执行。[OpenCode 官方插件文档](https://opencode.ai/docs/plugins/) · [官方宿主钩子](https://opencode.ai/docs/build/plugins/server/)

## 离线验证

在 Linux 的真实 OpenCode 2.4.2 和 1.19.6 上分别使用本机静态应答验证了工具注册、写入、下一场会话首次派发时的索引和检索。2.4.2 还通过实际压缩检查，恢复同一回合时读到了压缩期间新写入的事实。Windows 说明是安装器的跨平台调用方式，实测平台为 Linux。

复跑真实 OpenCode 2 宿主的验证只需已安装的 CLI 和 Python。测试创建临时项目和本地 HTTP fixture，用合成协议收发工具调用及文本，随后清理服务。

```bash
python3 integrations/opencode/test_host.py --binary /path/to/opencode
```

真实 CLI 回归还用两个固定种子生成不同尺寸和像素的 PNG。写入会话归档图片后，测试删除项目中的输入文件，另开会话通过引用读取。回环服务逐字节核对下一次请求的原生图片块。

当前用户消息已经带附件时，agent 可用 `wiki_create(attachment_number=1)` 保存第一个附件，按消息中的附件顺序从 1 编号。附件由宿主提供本地字节或文件位置。回归使用 CLI 的真实附件输入，在另一会话读取并核对图片内容。
