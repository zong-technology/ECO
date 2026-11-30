# ECO

ECO 是独立运行的个人 AI 智能管家。V0.1.0 Alpha 提供文本对话、长期记忆、个性设置和本地数据管理。ECO 自己保存会话、记忆和个性，配置的外部模型提供推理。

## 安装与启动

需要 Python 3.12 和浏览器。Windows PowerShell 在仓库根目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m eco
```

Linux 或 macOS：

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m eco
```

打开 `http://127.0.0.1:8000`。进程保持运行时可使用界面，按 Ctrl+C 停止。Alpha 入口是独立进程，Windows 服务注册和安装包尚未提供。可按需复制 [.env.example](.env.example) 为 `.env`，调整 `ECO_PORT` 和 `ECO_DATA_DIR`。默认数据目录为 Windows `%LOCALAPPDATA%\ECO` 或其他平台 `~/.local/share/eco`。

## 首次聊天

1. 在 **模型中心** 添加一个 OpenAI-compatible 配置。填写供应商 Base URL（通常包含 `/v1`，末尾省略 `/chat/completions`）、实际模型名称和所需的 API 密钥。
2. 确认请求会发送到该服务，勾选授权，保存并点击 **测试连接**。本地兼容服务可使用环回 HTTP，其他地址使用 HTTPS。模型需要支持 Chat Completions。若流式不兼容，可以关闭该模型的流式设置。
3. 新建会话并发送消息。多个配置可独立选择和设为默认。用量页面显示供应商实际返回的 Token，缺失时显示未知。
4. 对话中输入「请记住：我偏好喝茉莉花茶」可保存普通记忆。ECO 也会识别常见事实或偏好表述，并提供确认入口。记忆中心支持搜索、分类、编辑、关闭、删除和导出。

## 本机语音

- **输入**。在对话框点击「语音输入」，选择普通话或英语。如果浏览器需要本地语音包，可点击「下载语音包」。点击「开始输入」后按需授予浏览器麦克风权限。识别后的文字会追加到草稿，可以编辑并手动发送。
- **朗读**。在已完成的助手回复上点击「朗读」。点击「停止朗读」、离开对话页或切换会话可结束播放。朗读使用设备提供的本地中文或英语音源。
- 输入和朗读分别取决于浏览器的设备端能力。缺少语音包或麦克风时，仍可用文字。

## 本地待办

在左侧「待办」新建事项，可填写截止日期、提醒时间和备注。待完成事项按截止日期排序。完成后可以随时重开。待办直接保存在本机，使用时无需配置模型。可全局暂停提醒；提醒只在 ECO 页面保持打开时显示，到期后可确认。关闭 ECO 时不会在后台触发提醒。

## 本地数据与隐私

- 服务仅监听 IPv4 环回地址。API 拒绝非环回访问、异常 Host 和跨站来源。运行 ECO 的操作系统账户和本机进程属于信任边界。请勿将 Alpha 暴露到公网或通过代理发布。
- 模型请求发送当前消息、个性配置，以及隐私设置允许的近期历史或相关记忆。记忆外发默认关闭，标记私密的记忆不参与检索外发。当前消息会发送给所选供应商，避免粘贴密钥、私密资料或工程文件。
- API Key 在数据库内加密，解密密钥保存在数据目录的独立文件中。Unix 下创建时使用用户专属权限，Windows 下依赖用户数据目录的 ACL。应保持目录私有。会话和记忆数据库采用本地文件权限保护。
- 要完整备份，停止 ECO 后复制整个数据目录。恢复时同样先停止服务。备份同时包含密钥和个人数据，应私下妥善保存。切勿上传数据库、密钥、导出的记忆或敏感日志。
- 删除记忆会停止其后续检索。早前对话仍保存在会话记录中，可关闭近期历史外发。
- 语音输入只启用浏览器的设备端识别。ECO 的服务器只在用户发送草稿时收到文字。朗读文字由浏览器直接交给设备的本地音源。

## Alpha 实机验收

1. 启动 ECO，确认页面显示「本地服务在线」。首次联调可发送一条不含个人资料的测试消息，观察流式回答和停止生成。
2. 新建会话，保存一条测试记忆并调整个性。按 Ctrl+C 停止后重新启动，确认原会话、记忆和个性仍可读取。
3. 在「系统设置」查看数据目录。停止 ECO，将整个目录复制到一个私有的新位置。将 `ECO_DATA_DIR` 临时指向该副本再启动，确认会话、记忆与待办可读，原模型仍可通过连接测试。停止后取消临时设置即可回到原数据目录。

已有本地仓库可先切换到 `feat/eco-alpha` 并执行 `git pull --ff-only` 更新代码。

## 开发与测试

```bash
python -m compileall -q eco
python -m unittest discover -s tests -v

python -m pip install playwright==1.62.0
python -m playwright install chromium
python -m tests.browser_smoke
```

浏览器测试启动 ECO 与仅供测试的环回合成供应商，使用临时数据目录，截图默认写入 `artifacts/`。可设 `ECO_SCREENSHOTS` 更改输出位置或设 `ECO_CHROMIUM` 指定已有的 Chromium。核心测试含独立进程启动、重启及数据目录备份恢复检查，可单独运行 `python -m unittest tests.test_cli_recovery -v`。核心测试和浏览器测试均使用测试凭证，不请求真实模型供应商。浏览器语音回归用例使用模拟音源和识别回调。设备验证需要相应的本地语音包和麦克风。

仓库开发规则见 [AGENTS.md](AGENTS.md)。架构和交付状态见 [系统架构](docs/ARCHITECTURE.md) 和 [项目状态](docs/PROJECT_STATE.md)。
