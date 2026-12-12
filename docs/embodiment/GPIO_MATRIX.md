# GPIO 资源矩阵 · 预审版 0.1

2026-12-12。**没有正式接线表。两个候选板上经板级实测确认可自由分配的 GPIO 均为 0 个。** 这表示证据不足。下表用芯片 GPIO 编号，不能当作排针位置、NodeMCU 的 D 编号或杜邦线定义。

- **已占用**表示保守保留，依据为原厂模组限制或用户转述的卖家图。板级项目仍需对应修订原理图复核。
- **受限**表示启动、存储、调试、复用或电气风险，默认不分配。**待确认**表示只有候选资格。**可使用**须在同版原理图、实际引出、上电状态、电压和功能及并发测试全部通过后登记。
- 依据标记 S 为芯片资料，M 为特定模组，V 为用户转述的卖家引脚图，R 为其他参考板。S/M 不能证明第三方板走线，R 不得转为正式接线。

## ESP32-S3 N16R8 CAM · C01

| GPIO | 状态 | 资源或约束 | 依据与下一项核实 |
| --- | --- | --- | --- |
| 0、3、45、46 | 受限 | 启动配置、调试选择、存储电压等采样 | S/V，保留上电默认电平，不作普通扩展 |
| 1、14、21、47 | 待确认 | 卖家初筛扩展候选 | V，查是否引出、板载负载、上下拉及复用 |
| 2 | 待确认 | 卖家清单漏项 | R，S3-EYE 作麦克风数据，Freenove 参考图标 LED，不能推定空闲 |
| 4–13、15–18 | 已占用，暂保留 | 相机相关共 14 路 | V/R，逐项核对下方 DVP 清单，禁用作扩展 |
| 19、20 | 已占用，暂保留 | 原生 USB D−/D+ 与 USB Serial/JTAG | S/V，保留原生 Type-C 接口，区别于桥接串口 |
| 22–25 | 不存在 | ESP32-S3 无此 GPIO 编号 | S，不得套用其他 ESP32 系列的引脚表 |
| 26–32 | 受限 | SPI0/1 常用于主 Flash/PSRAM | S，排除存储总线 |
| 33、34 | 受限 | 八线存储扩展信号，模组引出受限 | S/M，不因卖家图未标出而释放 |
| 35–37 | 已占用，按 N16R8 预留 | WROOM-1/1U 八线 PSRAM | M/V，即使有排针也保留，先读模组丝印 |
| 38–40 | 已占用，暂保留 | MicroSD，39/40 又涉及外部 JTAG | V/S，确认卡槽、上拉和总线模式，空槽不自动释放 |
| 41、42 | 受限，条件候选 | 卖家扩展候选，外部 JTAG 复用 | S/V，先核实调试策略和板载负载 |
| 43、44 | 已占用，暂保留 | UART0 日志、烧录及 USB-UART 桥 | S/V，保留维护通道，避免与板间通信争用 |
| 48 | 已占用，暂保留 | 卖家标 RGB LED | V，具体板型和修订可能不同 |

**相机仍待核对。** D0–D7 共 8 路，XCLK、PCLK、VSYNC、HREF 共 4 路，SCCB 数据和时钟共 2 路。卖家集合共 14 个与参考 S3-EYE 的数量和集合吻合，但顺序、位号、模组复位、掉电控制、时钟和电源域都没有目标板证据。还需核对传感器 ID、FPC 针数、间距、接触面及核准的同版 BSP。禁止套用参考板宏。

**并发预算。** S3 的 LCD_CAM 和 I²S 是不同外设，仍会竞争 GPIO、内存带宽、DMA 缓冲及供电。标准全双工共享 BCLK/WS，两条独立 RX/TX 数据线，合计至少 4 个信号。另给双向 UART 预留 2 个，不含 MCLK、流控、使能、硬件静音、独立隐私指示或其他传感器。V 初筛 1、14、21、41、42、47 共 6 个，其中 2 个还受 JTAG 限制。即便六个都通过也没有余量，不能宣布方案兼容。先保留维护通道，按[音频验证](REALTIME_AUDIO.md)和原理图实测，必要时改选有完整资料和更多引出的主板或专用控制模块，不能牺牲保护措施。

## NodeMCU ESP8266 · A01

| GPIO / 资源 | 状态 | 原因与验证 |
| --- | --- | --- |
| 0、2、15 | 受限 | 启动采样，15 同时有 HSPI_CS 功能。核实 FLASH 按键与外部电路影响，不能直接认定适合作片选 |
| 1、3 | 已占用，暂保留 | UART0，调试 / 烧录 / 实验显示协议。串口桥存在时不并联另一个发送端 |
| 4、5 | 待确认 | 普通候选，先核对实际 D 标号、板载功能和引出 |
| 6–11 | 受限 | 模组 Flash 总线，全部保留 |
| 12、13、14 | 待确认 | 芯片 HSPI 的 MISO、MOSI、CLK 功能。显示是否支持回读、是否需要 MISO 未知 |
| 16 | 受限 | RTC 域与唤醒相关，核对特殊能力和板上连接 |
| RST、ADC、供电、LED | 受限 | 非普通备用 GPIO 清单。标明复位链、模拟电压范围、供电和背光电流后再评估 |

若屏幕需要时钟、输入数据、片选、命令/数据、复位和独立背光控制，可能需要 5–6 根控制/数据信号，另有板间通信。两组屏幕焊盘不代表两条独立总线。先测显示与串口同用、冷启动、复位、刷新耗时和可用堆。资源不足时只负责显示，运动另选配套控制器。

## 证据与放行记录

- 乐鑫 [S3 数据表 v2.2](https://www.espressif.com/sites/default/files/documentation/esp32-s3_datasheet_en.pdf) 引脚及表 3-1、[S3 技术参考手册 v1.8](https://www.espressif.com/sites/default/files/documentation/esp32-s3_technical_reference_manual_en.pdf) LCD_CAM/I²S/GDMA、[GPIO 指南](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/peripherals/gpio.html)、[WROOM-1/1U v1.8](https://www.espressif.com/sites/default/files/documentation/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf) 模组订购表和八线 PSRAM 脚注。
- 已查参考板 [ESP32-S3-EYE MB v2.2 原理图](https://dl.espressif.com/dl/schematics/SCH_ESP32-S3-EYE-MB_20211201_V2.2.pdf)及 [BSP](https://github.com/espressif/esp-bsp/blob/master/bsp/esp32_s3_eye/include/bsp/esp32_s3_eye.h)、[DevKitC-1 v1.1 原理图](https://dl.espressif.com/dl/schematics/SCH_ESP32-S3-DevKitC-1_V1.1_20221130.pdf)、[Freenove S3 WROOM 引脚图](https://github.com/Freenove/Freenove_ESP32_S3_WROOM_Board/blob/main/Datasheet/ESP32-S3%20Pinout.pdf)。当前缺目标商品的厂家、完整板号、PCB 修订和原理图，不能确认其等同于以上任一板。
- [ESP8266EX 数据表](https://www.espressif.com/sites/default/files/documentation/0a-esp8266ex_datasheet_en.pdf) 引脚和表 4-3、[NodeMCU DevKit v1.0 参考图](https://github.com/nodemcu/nodemcu-devkit-v1.0/blob/master/NODEMCU_DEVKIT_V1.0.PDF)、[Arduino 3.1.2 NodeMCU 别名](https://github.com/esp8266/Arduino/blob/3.1.2/variants/nodemcu/pins_arduino.h)。DOITING 实板须单独对照。

每次放行记录 BOM ID、PCB 版本、原理图页码与网络名、复用外设、上电状态、电平、电流、测试固件提交、并发测试和复核日期。未全部通过前禁止发布接线或固化板级宏。
