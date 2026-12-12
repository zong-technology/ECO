# ECO 电子眼 · Phase 1 实验环境

只验证显示状态。无需接板、摄像头、麦克风、串口、API 密钥或外部模型。电脑端直接编译 [同一份 C++ 表情逻辑](eco_eyes/eyes.h)。屏幕驱动、真实串口桥和设备联网待开发。参见[接口、时间和状态](../docs/embodiment/DEVICE_ARCHITECTURE.md)。

## 在电脑上运行

使用仓库的 Python 3.12 虚拟环境，按[主说明](../README.md)安装依赖。另需可在终端执行的 g++，支持 C++11。Windows 可使用 MSYS2 UCRT64 的 GCC，确认同一终端能找到 `python` 和 `g++`。以下均在仓库根目录执行。

```sh
python -m unittest tests.test_embodiment -v
python -m firmware.simulator --preview
```

打开生成的 `artifacts/eco-eyes.html`，可离线选择 14 种状态、暂停和播放。每种取 24 帧，100 ms 一帧，形状与配色由浏览器示意绘制。文件不访问硬件或网络。也可在 GitHub Actions 成功的 ECO checks 运行中下载 `eco-eyes-preview` 并解压。该实验工具没有打入 Windows Alpha.2 安装包。

另开终端启动 `python -m eco`，按实际端口运行下列命令。开始一轮对话会看到 `idle → thinking → idle`，停止服务后看到 `offline`，Ctrl+C 退出。只在显示状态变化时打印 F1。若无模型配置，可运行下面的自动联调，测试使用临时目录和合成供应商。

```sh
python -m firmware.simulator --live 8000
```

```sh
python -m pip install playwright==1.62.0
python -m playwright install chromium
python -m tests.display_smoke
```

## 仅交叉编译

参考工具为 Arduino CLI 1.3.1、ESP8266 Arduino Core 3.1.2。先校验[官方 CLI 发布包](https://github.com/arduino/arduino-cli/releases/tag/v1.3.1)及其校验和。Linux x64 的固定下载、校验和与编译流程见 [CI](../.github/workflows/ci.yml)。本地使用隔离的开发环境和已安装的 `arduino-cli`。

```sh
arduino-cli core update-index --additional-urls https://arduino.esp8266.com/stable/package_esp8266com_index.json
arduino-cli core install esp8266:esp8266@3.1.2 --additional-urls https://arduino.esp8266.com/stable/package_esp8266com_index.json
arduino-cli compile --fqbn esp8266:esp8266:nodemcuv2 -j 2 firmware/eco_eyes
```

`nodemcuv2` 是通用编译目标，不能据此确认 DOITING 板型、Flash 大小或上传布局。当前没有烧录步骤。先完成[实物识别、备份与测试要求](../docs/embodiment/DEVELOPMENT_ROADMAP.md)，保留已有固件和个人数据。不得接入不明 TFT 电源、使用待核引脚或以模拟状态启用设备。
