# ECO

ECO 是独立运行的个人 AI 智能管家。V0.1.0 Alpha 提供文本对话、长期记忆、个性设置和本地数据管理。ECO 自己保存会话、记忆和个性，配置的外部模型提供推理。

## 实体化机器人 V1.0 · 早期实验

从 [进度和问题清单](docs/embodiment/PROJECT_STATUS.md) 查看 [设备架构图](docs/embodiment/DEVICE_ARCHITECTURE.md)、[物料清单](docs/embodiment/HARDWARE_BOM.md)、[GPIO 矩阵](docs/embodiment/GPIO_MATRIX.md) 和 [第一阶段任务](docs/embodiment/DEVELOPMENT_ROADMAP.md)。硬件尚未接入，不需要先采购或刷机。

**试用电子眼**　[下载离线预览 ZIP](https://github.com/zong-technology/ECO/actions/runs/48970068193/artifacts/16614674670)（需登录 GitHub），解压后用浏览器打开 `eco-eyes.html`，可选择 14 种模拟状态。[手机宽度截图](docs/embodiment/eyes-preview.png) · [验证报告](docs/embodiment/TEST_REPORT.md)

产物过期可从本分支最近一次成功的 [ECO checks](https://github.com/zong-technology/ECO/actions/workflows/ci.yml?query=branch%3Afeat%2Feco-embodiment-v1) 下载 `eco-eyes-preview`。源码环境另需 g++，用 `python -m firmware.simulator --preview` 生成离线页面。运行 `python -m firmware.simulator --live 8000` 可在终端观察本机 ECO 的忙闲和离线状态，端口按实际启动地址修改。[复现与交叉编译](firmware/README.md)

## Windows 安装版

1. 下载 `ECO-0.1.0-alpha.2-windows-x64-setup.exe`。这是 Windows x64 测试版，随包附带 Python 运行环境。[GitHub Releases](https://github.com/zong-technology/ECO/releases/tag/v0.1.0-alpha.2)
2. 运行安装程序，并从开始菜单打开 **ECO**。本机服务就绪后会打开默认浏览器。若需手动打开，使用 ECO 控制台显示的地址。默认端口 `8000` 已被占用时，安装版启动器会选用另一个本机端口。在 ECO 控制台按 Ctrl+C 停止服务。
3. 在对话首页点击「预览全息形象」进入语音舞台。测试聊天需配置并授权自己的模型。测试语音还需浏览器支持本机识别和本地音源。

若此前从源码启动过 ECO，请先停止该实例。安装版默认复用 `%LOCALAPPDATA%\ECO` 中的资料。更新前先退出 ECO。可在 Windows「设置 → 应用 → 已安装的应用」卸载，数据库、记忆和密钥仍保存在原数据目录。发布页附有 SHA-256 校验文件，安装包尚未进行代码签名。

## 从源码运行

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

打开 `http://127.0.0.1:8000`。进程保持运行时可使用界面，按 Ctrl+C 停止。可按需复制配置模板为 `.env`，调整 `ECO_PORT` 和 `ECO_DATA_DIR`。默认数据目录为 Windows `%LOCALAPPDATA%\ECO` 或其他平台 `~/.local/share/eco`。[配置模板](.env.example)

### Windows 源码版登录后后台运行

按上面的步骤创建 `.venv` 并安装依赖，然后停止前台 ECO。在仓库根目录用 PowerShell 执行以下命令。`Install` 为当前 Windows 账户注册登录触发器，`Start` 立即请求启动。服务就绪后，浏览器可访问与前台模式相同的本机地址。

```powershell
.\scripts\eco-background.ps1 Install
.\scripts\eco-background.ps1 Start
.\scripts\eco-background.ps1 Status
```

| 命令 | 用途 |
| --- | --- |
| `Status` | 查看任务状态、注册目录和计划任务最近一次运行的结果代码 |
| `Pause` | 禁用登录自启并停止后台进程 |
| `Resume` | 恢复登录自启并立即请求启动 |
| `Uninstall` | 停止后台进程并移除任务，保留数据库、密钥和配置 |

计划任务使用当前用户的交互会话和普通权限，每个账户注册一个 ECO 后台任务。后台进程使用仓库根目录的 `.env`。在 PowerShell 窗口临时设置的变量不随登录任务保存；要调整后台端口或数据目录，编辑 `.env` 后执行 `Pause` 和 `Resume`。启动日志写入数据目录下的 `eco-background.log`，最多保留两份轮转文件。退出码 `3` 表示已有 ECO 进程正在使用同一数据目录。更新代码或备份前先执行 `Pause`；移动仓库前执行 `Uninstall`，到新位置重新安装。暂停和卸载会中断正在进行的对话，请在对话完成后操作。Windows 安装版通过开始菜单手动启动。

## 首次聊天

1. 在对话首页点击 **配置聊天模型**，填写供应商的基础地址或完整 `/chat/completions` 地址、实际模型名称和所需的 API 密钥。
2. 确认请求会发送到该服务，勾选授权并保存。可在 **模型中心** 点击 **测试连接**。本地兼容服务可使用环回 HTTP，其他地址使用 HTTPS。模型需要支持 Chat Completions。若流式不兼容，可以关闭该模型的流式设置。
3. 在对话页发送消息。多个配置可独立选择和设为默认。用量页面显示供应商实际返回的 Token，缺失时显示未知。
4. 对话中输入「请记住：我偏好喝茉莉花茶」可保存普通记忆。ECO 也会识别常见事实或偏好表述，并提供确认入口。记忆中心支持搜索、分类、编辑、关闭、删除和导出。

## 本机语音

- **连续语音**。选择已授权的聊天模型，然后点「连续语音」，选择普通话或英语。按需下载本地语音包，再点「开始语音对话」并授权麦克风。每次说完等待浏览器识别结束，文字会自动发送。ECO 朗读完整回复后恢复听取。已输入的文字草稿会保留。
- **全息形象**。在对话首页点「预览全息形象」，或在输入框工具栏点「连续语音」，即可打开独立语音舞台。可拖动或用方向键旋转屏幕内的 ECO 3D 形象，按 Home 重置角度。灯光和动画会随听取、生成、朗读和暂停变化。点击「返回文字对话」可回到原会话和草稿。
- **打断和恢复**。听取时可暂停，生成或朗读时可打断。点击「继续语音」再说下一句。结束语音、离开对话、隐藏页签或切换会话与模型都会停止语音。连续语音需要浏览器同时支持本机识别和本地音源。
- **先核对再发送**。在对话框点击「语音输入」，选择普通话或英语。如果浏览器需要本地语音包，可点击「下载语音包」。点击「开始输入」后按需授予浏览器麦克风权限。识别后的文字会追加到草稿，可以编辑并手动发送。
- **朗读**。在已完成的助手回复上点击「朗读」。点击「停止朗读」、离开对话页或切换会话可结束播放。朗读使用设备提供的本地中文或英语音源。

## 本地待办

在左侧「待办」新建事项，可填写截止日期、提醒时间和备注。待完成事项按截止日期排序。完成后可以随时重开。待办直接保存在本机，使用时无需配置模型。可全局暂停提醒，也可设置按设备本地时间执行的免打扰时段；跨午夜时段会自动识别，开始和结束时间相同时表示全天免打扰。到期提醒在免打扰结束后继续显示，用户确认后不再重复。ECO 服务进程运行时会在后台检查到期事项。浏览器通知默认关闭，用户可在待办页授权。授权后保留 ECO 页签，切到后台时可以收到带待办标题的系统通知，锁屏上可能可见。关闭浏览器或 ECO 后，未确认的到期事项会在下次打开时继续显示。

### 每天和每周提醒

在待办表单选择「每天」或「每周」并填写开始时间。重复规则按保存时的设备时区计算，待办卡片会显示频率、时区和下次提醒。遇到夏令时跳过的时刻，当次按时差顺延。回拨时出现两个相同的当地时刻，使用较早的一次。

「已查看」只确认本次。停机、暂停或免打扰期间错过多期时，恢复后合并为最近一期。可在待办卡片单独暂停或恢复。选择「取消提醒」会清除周期设置并保留待办，之后可用「编辑」重新设置。标为完成的待办会停止提醒，重开后保留原来的频率和暂停设置。

### 在对话中提议待办

1. 在「系统设置」的工具权限区域开启待办提议。该权限默认关闭，也适用于已有数据目录。在对话中选择支持 OpenAI-compatible 工具调用的模型。
2. 勾选「允许本条消息提议待办」，输入明确的事项，例如「请提议一条待办，2035-03-04 前整理阅读笔记」。每条消息单独授权，发送后恢复为未勾选。
3. 检查审核卡片上的标题、备注、截止日期及提醒时间。点击「确认创建」后，事项出现在待办页。点击「拒绝提议」会关闭该提议，刷新或重启后仍可查看决定。
4. 在工具权限区域可查看待审批数量，关闭权限并撤销全部待审批提议。已经创建的待办保留，重新开启也不会恢复已撤销的提议。模型拒绝工具请求时，可「重试回答」恢复普通对话，或到待办页手动新建。

ECO 接收完整的模型工具响应后才展示提议。提议和审批结果保存在本机，审计只记录事件和时间。后续模型请求仍按聊天和记忆的隐私设置选择上下文。

## 本地数据与隐私

- 服务仅监听 IPv4 环回地址。API 拒绝非环回访问、异常 Host 和跨站来源。运行 ECO 的操作系统账户和本机进程属于信任边界。请勿将 Alpha 暴露到公网或通过代理发布。
- 模型请求发送当前消息、个性配置，以及隐私设置允许的近期历史或相关记忆。记忆外发默认关闭，标记私密的记忆不参与检索外发。当前消息会发送给所选供应商，避免粘贴密钥、私密资料或工程文件。
- API Key 在数据库内加密，解密密钥保存在数据目录的独立文件中。Unix 下创建时使用用户专属权限，Windows 下依赖用户数据目录的 ACL。应保持目录私有。会话和记忆数据库采用本地文件权限保护。
- 要完整备份，停止 ECO 后复制整个数据目录。恢复时同样先停止服务。备份同时包含密钥和个人数据，应私下妥善保存。切勿上传数据库、密钥、导出的记忆或敏感日志。
- 删除记忆会停止其后续检索。早前对话仍保存在会话记录中，可关闭近期历史外发。
- 音频在设备上处理。单次语音输入由用户核对草稿后发送。连续语音在用户明确开始后把每句最终转写作为普通聊天文字发送给所选模型，遵循现有对话和记忆共享设置。语音自动发送关闭工具提议和自动记忆写入。检测到疑似私密内容时要求改用文字核对，规则无法识别所有私密信息。

## Alpha 实机验收

1. 启动 ECO，确认页面显示「本地服务在线」。首次联调可发送一条不含个人资料的测试消息，观察流式回答和停止生成。
2. 新建会话，保存一条测试记忆并调整个性。前台用 Ctrl+C 停止后重新启动，后台用 `Pause` 和 `Resume`，确认原会话、记忆和个性仍可读取。
3. 在「系统设置」查看数据目录。停止 ECO，将整个目录复制到一个私有的新位置。将 `ECO_DATA_DIR` 临时指向该副本再启动，确认会话、记忆与待办可读，原模型仍可通过连接测试。停止后取消临时设置即可回到原数据目录。
4. 验证后台模式时，安装并启动任务。关闭 PowerShell 和浏览器，再打开本机地址确认 ECO 在线。重新登录 Windows，检查登录自启。若要验证浏览器系统通知，授权后设置一条即将到期的待办并切换到其他页签。最后可用 `Pause` 或 `Uninstall` 停止后台进程。

已有本地仓库可先切换到 `feat/eco-alpha` 并执行 `git pull --ff-only` 更新代码。
更新后重新执行上方的依赖安装命令，以安装 Windows 等环境使用的时区数据。

## 开发与测试

```bash
python -m compileall -q eco
python -m unittest discover -s tests -v

python -m pip install playwright==1.62.0
python -m playwright install chromium
python -m tests.browser_smoke
```

浏览器测试启动 ECO 与仅供测试的环回合成供应商，使用临时数据目录，截图默认写入 `artifacts/`。可设 `ECO_SCREENSHOTS` 更改输出位置或设 `ECO_CHROMIUM` 指定已有的 Chromium。核心测试含独立进程启动、重启及数据目录备份恢复检查，可单独运行 `python -m unittest tests.test_cli_recovery -v`。核心测试和浏览器测试均使用测试凭证，不请求真实模型供应商。浏览器语音回归用例使用模拟音源和识别回调。设备验证需要相应的本地语音包和麦克风。

Windows CI 通过 `tests/windows-background.ps1` 验证源码版计划任务。安装包任务使用 `tests/windows-installer.ps1` 在单独的 Windows 运行器验证安装、开始菜单入口、启动、覆盖安装、待办读回和卸载保留数据。测试使用临时程序和数据目录。

要在 Windows x64 上构建安装包，准备 Python 3.12 x64、PowerShell 7 和 Inno Setup 6.7.4，然后在仓库根目录执行以下命令。生成的安装包和 `SHA256SUMS.txt` 位于 `dist/release/`。发布构建使用 CI 中固定并校验的 Python 和 Inno Setup 安装文件。[构建工作流](.github/workflows/ci.yml)

```powershell
python -m pip install -r requirements.txt -r requirements-build.txt
pwsh -File packaging/windows/build.ps1
```

仓库开发规则见 [AGENTS.md](AGENTS.md)。架构和交付状态见 [系统架构](docs/ARCHITECTURE.md) 和 [项目状态](docs/PROJECT_STATE.md)。
