# 实体化决策记录

2026-12-12 · 变更需记录依据、成本或风险、受影响模块与重新评估条件。[软件历史决策](../DECISIONS.md)继续有效。

| 编号与状态 | 采纳范围和理由 | 代价、备选及回看条件 |
| --- | --- | --- |
| E01 已采纳 | 从含完整 Alpha.2 代码的 `feat/eco-alpha` 提交 `cb81857` 分出 `feat/eco-embodiment-v1`。用户新总纲允许启动分阶段实体化 | 原“当前不开发实体”的范围仍适用于已发布 Alpha。硬件项目 V1.0 不改变软件版本、安全许可或 DeskBox 共享契约 |
| E02 已采纳 | 保留 FastAPI、SQLite、模型适配器、隐私和工具审批。显示端只读新建的最小状态接口 | 避免给设备透传含目录和审计的 `/api/status`。当前轮询会错过短状态，后续按实际音频事件评估推送 |
| E03 实验限定 | 已有 ESP8266 优先做显示。用 Arduino Core 3.1.2 编译通用串口目标，与桌面共享无外设 C++ 逻辑，浏览器仅显示采样 | 只引入开发工具，不增加 Runtime 依赖。型号、电平和屏幕待核，不能刷为量产固件。若显示资源不足先降低缓冲开销再比较其他板 |
| E04 候选 | S3 管声像、网络，A01 管显示。相机与主板同头部减少短排线过关节。运动优先配套专用控制 | 增加板间通信、线束和头部质量。根据 GPIO、音频并发、抗干扰、扭矩和成本实测决定保留双板或调整分工 |
| E05 未定型 | ESP-IDF + ESP-SR 与流式服务适配器先做可行性评估，预留 WebRTC | 双向方案需独立核实示例版本、板级资源和许可，实测延迟、打断和恢复后定型，见[音频比较](REALTIME_AUDIO.md) |
| E06 暂缓采购 | 优先利用屏幕和开发板。无证据表明需要更换。保留 496 元分组估算，不重复采购套件内含件 | 缺少板号、测量、正式报价和订单状态。芯片可用不等于板级可用。电池、外壳、运动件均有前置验证，禁止压减保护措施 |

## 开源机器人方案评估

| 方案与资料 | 可复用思路 | 本轮处理 |
| --- | --- | --- |
| [ROBOTIS TurtleBot3](https://github.com/ROBOTIS-GIT/turtlebot3) 与[仿真仓库](https://github.com/ROBOTIS-GIT/turtlebot3_simulations) | 底盘、描述、消息和仿真分离，模拟与实设备共用行为边界 | 参考模块划分及以后差速模型的验证方法。整套平台未经预算、尺寸和载重评估，不直接采购或移植 |
| [ROS 2 diff_drive_controller](https://github.com/ros-controls/ros2_controllers/blob/master/diff_drive_controller/doc/userdoc.rst) | 区分命令、编码器反馈与里程估计，比较左右轮闭环反馈和可用状态 | Phase 4 可作电脑端算法对照。不得把估算行程当成实测，控制框架不能替代实体停止和独立保护 |
| [micro-ROS ESP-IDF 组件](https://github.com/micro-ROS/micro_ros_espidf_component/tree/rolling) | 上游列有 ESP32-S3 和 IDF 5.4、5.5、6.0 的测试。可用于标准消息与遥测 | 需额外 Agent、构建依赖和资源，当前显示接口无需 ROS。若设备节点增多，再比较内存、丢包、升级与维护。上游测试不构成 ECO 安全认证 |
| [ESP WebRTC 本地示例](https://github.com/espressif/esp-webrtc-solution/tree/main/solutions/doorbell_local) | 评估双向语音、局域网会话与媒体同步 | 默认开发板不同。按需视觉和独立权限要求不变，禁止照搬持续视频或身份识别。另见[实时音频](REALTIME_AUDIO.md) |

本轮未复制第三方机器人代码，未引入 ROS 或云服务，未作 S3 构建或开源方案的实机性能比较。采用任何代码或模型前核对许可证、固定上游版本并记录安全维护责任。
