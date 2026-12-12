# 实时音频与开源方案评估

2026-12-12 · 阶段评估。现有 `eco/web` 支持浏览器本机听写、朗读、轮流持续对话和手动打断。可复用明确启动/结束、草稿恢复、权限和界面状态。尚无实体音频、同时听说、自动打断、回声消除或语音供应商联调。禁止以录音整段转写再整段朗读验收实时系统。

## 版本与复用决策

| 候选和核对依据 | 可复用部分 | 限制与下一步 |
| --- | --- | --- |
| [ESP-IDF 版本政策](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/versions.html)、[v5.5.2 I²S 标准模式](https://docs.espressif.com/projects/esp-idf/en/v5.5.2/esp32s3/api-reference/peripherals/i2s.html) | S3 标准全双工模式共用 WS 与 BCLK，两向分配通道，同槽宽与采样率 | 先以[官方标准示例](https://github.com/espressif/esp-idf/tree/v5.5.2/examples/peripherals/i2s/i2s_basic/i2s_std)和[联网示例](https://github.com/espressif/esp-idf/tree/v5.5.2/examples/wifi/getting_started/station)作基线。Phase 2 选在维护的补丁版本并锁依赖，未编译 S3 |
| [ESP-SR AFE](https://docs.espressif.com/projects/esp-sr/en/latest/esp32s3/audio_front_end/README.html)、[组件清单](https://github.com/espressif/esp-sr/blob/master/idf_component.yml) | 本轮清单 2.6.2 要求 IDF ≥5.0。候选 AEC、VAD、降噪。M 为麦克风，R 为播放参考 | 单麦加同步参考优先。按所选模型核实通道顺序、采样、分区、CPU/堆、许可和语言能力。单麦无阵列定位能力 |
| [esp-webrtc-solution](https://github.com/espressif/esp-webrtc-solution)、[本地双向音频示例](https://github.com/espressif/esp-webrtc-solution/tree/main/solutions/doorbell_local) | 评估双向媒体、抖动管理、局域网信令。当前 `esp_webrtc` [清单](https://github.com/espressif/esp-webrtc-solution/blob/main/components/esp_webrtc/idf_component.yml) 为 1.0.0 | 示例默认 ESP32-P4，文档指向 IDF master 或 v5.4，不能据此认定 v5.5 或 C01 可用。先隔离评估编译和内存，禁用常开视频、人物检测及示例明文凭据 |
| ECO 内部 TLS 双向音频流候选 | 先验证本机双向 PCM、时间戳和打断，可再加压缩编解码 | 简单可靠传输可能在丢包时排队。与 WebRTC 在同网络、相同帧长下量延迟、恢复、资源及复杂度后再定 |

以上是查阅记录，不是生产版本锁定。接入前保存具体 tag/提交、依赖锁、许可证和目标板构建记录，检查二进制库分发条件。不要把语音服务密钥放进固件。采用 Runtime 适配器对接流式 ASR、TTS 或原生双向会话，统一开始、推送音频、增量事件、取消、结束、错误与用量。切换供应商不得扩大外发范围。

## 第一条候选链路

1. S3 的一只 INMP441 输入和一只 MAX98357A、4 Ω 3 W 扬声器输出。先录入合成测试音的电平，再低音量单独播放，再检查全双工。候选时钟见[兼容性报告](HARDWARE_COMPATIBILITY.md)。保留物理静音和音量控制，验证采音断开及指示。
2. 以 16 kHz、单声道 16 位 PCM、20 ms 为流量示例。每包 320 个样本、640 字节，每方向每秒约 32 kB，未计协议开销。I²S 位宽、AFE 输入和网络编码分别适配。按 AFE 实际帧长拼接，不强迫算法吃固定包。短有界队列记录单调时戳、序号和丢包，不让旧声音长期排队。
3. 将音量、混音、重采样之后实际送播的数字信号作为同步回声参考。处理时钟漂移和路径延迟，评估麦克风与扬声器隔离、壳体共振、桌面反射和马达干扰。用远端单讲、近端单讲、双方重叠和背景噪声分别评估 AEC、降噪及误触发。
4. 用户主动开启后允许同时采音和播放。VAD 确认插话即本地停播、清空旧播放队列、取消旧推理及合成，按轮次丢弃迟到音频，再接收新请求。表情随实际采音、生成、播放缓冲开始与排空变化，不能依赖文本到达。静音立即阻断采音、清待发送帧并显示关闭，取消和撤销应在断网时仍生效。
5. 断线立即停播并停止发送，过期帧清零，有限退避重连，重验授权与新会话后恢复，不回放旧命令或未授权录音。无授权或异常时保留文字交互。首代不默认持久化音频或将语音推测写入记忆。

## 验收记录要求

记录板型、固件提交、音量、距离、网络、帧长和样本数。测语音结束至首段可听结果、插话至停播的 P50/P95，回声残留、误打断、漏检、失帧、欠载、最大队列、峰值堆、温升和复联时间。覆盖静音与撤销、服务器错误、断网/弱网、2.4 GHz 热点切换、同时拍照、运动噪声及长时间会话。单麦效果不足先查声学与参考同步，再比较升级成本。当前均无实测值。
