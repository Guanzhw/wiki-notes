# Codex CLI 接入 wiki-notes

在要使用记忆的项目里安装一次。安装器把本地 MCP 服务和 `SessionStart`、`UserPromptSubmit`、`PostToolUse` 钩子添加到该项目的 `.codex/config.toml`。Codex 在新会话、恢复和上下文压缩后自动注入项目索引，agent 可通过MCP 工具查阅和写入。

页面编辑、INDEX、媒体和各宿主能够返回的内容见[统一工具示例](../../docs/usage.md#维护页面和媒体)。升级 Codex 钩子时需重新运行其安装器。

## 安装

需要 Git、Python 3.11 或更高版本，以及支持项目 MCP、`/hooks` 和 `SessionStart` 的 Codex CLI。已用 Codex CLI `0.159.0-alpha.3` 和 Python 3.12 在 Linux 验证。Windows 可在 WSL 内运行以下命令。

```bash
# 在准备使用记忆的项目根目录执行。插件源码单独保存一次。
git clone https://github.com/Guanzhw/wiki-notes.git "$HOME/wiki-notes"
python3 "$HOME/wiki-notes/integrations/codex/install.py" --project "$PWD"
codex
```

原生 Windows PowerShell 的对应命令如下，需要已安装 Python 3.11+ 和 Codex。Windows 原生进程和钩子尚未做实机验证。

```powershell
git clone -c core.autocrlf=false https://github.com/Guanzhw/wiki-notes.git "$HOME\wiki-notes"
py -3 "$HOME\wiki-notes\integrations\codex\install.py" --project "$PWD"
codex
```

在 Codex 里信任目标项目。第一次安装时打开 `/hooks`，找到 **Reading project notes** 与 **Checking project note changes**，核对命令后信任这些钩子，然后开一个新会话。Codex 按钩子定义的哈希记录信任。另一个项目可以复用同一份源码，在其目录再次执行安装器。笔记库按会话工作目录选择。复制该配置到独立克隆后会使用克隆自己的笔记，同一仓库的 worktree 仍共享笔记。安装器保存 Python 和源码的绝对路径，移动源码或更换解释器后重新运行即可。安装命令可重复执行。 [Codex 钩子文档](https://developers.openai.com/codex/hooks/) · [Codex MCP 文档](https://developers.openai.com/codex/mcp/)

## 验证

从目标项目运行 `codex mcp get wiki_notes --json`，应看到已启用的 `stdio` 服务。打开新会话，让 agent “用 `wiki_create` 记住这条项目决定：预发布端口为 8317”。再启动独立会话，询问预发布端口并要求通过 `wiki_search`、`wiki_read` 核对先前记录。可用 `/compact` 验证压缩后的会话也能获得最新索引。

| MCP 工具 | 用途 |
|---|---|
| `wiki_create`、`wiki_edit` | 创建页面或媒体，更新正文、标题、说明与 INDEX |
| `wiki_batch` | 在同一项目中预演或提交多项新建、编辑和删除 |
| `wiki_check` | 核查反向链接、坏链、孤立条目和重复正文 |
| `wiki_delete` | 按来源引用删除当前记忆，已有会话刷新后可见 |
| `wiki_list`、`wiki_search`、`wiki_read` | 列出、查找及打开归档来源或阅读页 |

钩子用 `codex:<session_id>` 区分会话，按已读条目的版本提示变更。工具读取当前内容。上下文压缩后重新注入项目导航和已配置的共享索引。钩子和 MCP 服务共用同一个项目绑定，支持宿主设置的 `WIKI_NOTES_STORE` 与 `WIKI_NOTES_PROJECT`。

## 移除与测试

```bash
python3 "$HOME/wiki-notes/integrations/codex/install.py" --project "$PWD" --remove
```

此命令只移除安装器写入的配置块，项目记忆可供其他宿主继续使用。在 wiki-notes 仓库下执行以下命令可以离线复核。宿主测试会创建临时 Codex 配置，使用本地回环服务返回固定文本，并检查 Codex 实际发送的开发者上下文。它覆盖跨线程写入和读回、原始证据读取、手动压缩后的索引刷新，以及外部配置的保留。

```bash
python3 -B -m unittest discover -s integrations/codex -p 'test_*.py' -v
```

真实宿主测试覆盖两条工具路径。它先通过 app-server 的 `mcpServer/tool/call` 核对当前内容和压缩后导航。随后用两个独立线程运行普通 agent 回合：本机 Responses 应答发出 `function_call`，Codex 调度 `wiki_create` 或 `wiki_read`，并把带相同 `call_id` 的工具结果发回。读线程在第一次出站、尚无任何工具结果时，开发者上下文已包含写线程保存的随机标记。

已用三个独立 Codex 会话核对定向通知。一个会话实际调用 MCP 读取对象，另一会话连续修订其正文；下一次读者请求携带一条更新提示，从未读过的会话收到零条。普通 MCP 调用支持内联附件或宿主路径；Codex 的 UserPromptSubmit 钩子只给插件提示文本，没有暴露聊天附件句柄。
