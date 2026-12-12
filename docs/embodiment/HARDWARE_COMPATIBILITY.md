# 硬件选型及兼容性报告 · Phase 0

2026-12-12 · 本页是规格预审。没有实板上电、连线、采集、带载或机械测试。BOM ID 见[物料台账](HARDWARE_BOM.md)，芯片与板级证据分开记录在 [GPIO 矩阵](GPIO_MATRIX.md)。

| 组合 | 已有证据 | 结论和放行条件 |
| --- | --- | --- |
| A01 + 电子眼逻辑 | 用户已有 NodeMCU ESP8266、DOITING ESP-12F，Micro USB、RST、FLASH。通用 NodeMCU 目标可编译 | 可继续仿真。核对板背印字、USB 转串口芯片、启动日志、芯片 ID、实际 Flash ID/容量/布局、可用堆、复位与冷启动后再选择烧录配置 |
| A01 + A02 | ESP8266 有 HSPI，屏幕有 SPI 标记 | 通信形式有交集，驱动、排针和供电未定。核对下文全部条件再做最小显示测试。已有屏优先 |
| C01 + 摄像头 | 乐鑫驱动列出 S3、OV2640 与 OV5640，候选模组名义 16 MB Flash / 8 MB PSRAM | 缺同版原理图、主板型号和卖家配套证明。先核实 PSRAM 可用容量，再识别实物传感器和图像，不能据软件支持判断排线兼容 |
| C01 + S01 + S02 | I²S 模式、位宽和时钟存在交集 | 可列入台架验证。共享时钟至少四个信号，另有板间通信，需证明并发余量和模块电平 |
| S02 + S03 | MAX98357A 有 4 Ω 负载指标。扬声器标称 4 Ω、3 W | 有过载可能。核对模块增益、连续功率、频响及腔体，做输出限幅、温升和失真测试，禁止按峰值满功率长期播放 |
| C01 + A01 | 两边都有串行通信能力 | 先核实调试桥占用、双端电平、线束长度、抗干扰和断联行为。未验证板间连接 |
| 运动、结构、供电 | 只有候选型号和预算 | 见[机械核算](MECHANICAL_DESIGN.md)和[电源验证](POWER_ARCHITECTURE.md)。暂不批准运动、装机电池或打印 |

## TFT 识别记录 A02

用户转录的两组标识按原顺序保存。图中空脚、重复地和两侧对应关系尚未核对。

```text
VCC GND GND NC NC LED CLK SDI RS RST CS
RST CS D/C DIN CLK VCC LED GND
```

SDI/DIN、RS/D/C 的语义相近，不足以确认同一网络。没有明确 SDO/MISO 标记，可能无法读 ID，禁止依赖盲读结果。ST7735、ST7789 家族和其他兼容控制器仍是候选。已对照 [ST7735R 数据表](https://cdn-shop.adafruit.com/datasheets/ST7735R_V0.2.pdf)和 [ST7789VW 数据表](https://files.waveshare.com/upload/a/ae/ST7789_Datasheet.pdf)。控制器 RAM、实际可视区域、起始偏移与模组方向必须分别识别。

1. 收集正反面、FPC 字码、PCB 版本与商家资料，测外形、显示窗口、排针间距和安装孔位。确认两排是否并联、NC 定义、供电和逻辑电平、LED 额定电流、限流/稳压器和复位要求。未知前不上电试错，不用 GPIO 直接给未知背光供电。
2. 根据证据锁定控制器、可视宽高和初始化序列。对照 [ESP8266 Arduino 支持板型](https://arduino-esp8266.readthedocs.io/en/3.1.2/boards.html)，再评估 [Adafruit ST7735/ST7789](https://github.com/adafruit/Adafruit-ST7735-Library) 或其他匹配驱动。当前未引入任何显示库。
3. 在确认安全的台架先做纯色、四角、边框、RGB/BGR、反色和旋转，再做局部刷新电子眼。RGB565 全帧占 `宽 × 高 × 2` 字节，例如 128 × 160 为 40,960 B，240 × 240 为 115,200 B。仅为内存估算，优先行缓冲或局部刷新。实际堆余量、帧率、看门狗与串口丢帧需实测。

## S3 CAM 和 FPC

C01 的双 Type-C、USB-UART / OTG、DVP 座和背面 MicroSD 属于候选板描述。已取得的两份乐鑫参考原理图和 Freenove 引脚图均无法唯一匹配该板。需要商品链接、正反面板号及修订、同一版本原理图、同版示例或 BSP。按[资源矩阵](GPIO_MATRIX.md)逐网复核，质疑项由卖家澄清。若长期缺资料，比较有完整文档的套装并记录换板理由，不能用别板接线替代。

卖家图中 `WS-OV56` 只提供线索。OV2640 标称约 2 MP，OV5640 约 5 MP。优先随板已验证的短排线和同一活动头部。逐项确认针数、间距、插座锁扣、触点方向、DVP 与其他接口区别、供电、时钟、控制信号和数据位序。即使型号一致，延长 FPC 仍须验证信号完整性、弯折和采集稳定性，当前不购买。使用 [esp32-camera](https://github.com/espressif/esp32-camera) 支持清单作软件依据，按需采集小尺寸 JPEG 起测，核对探测 ID、图像、PSRAM 与 Wi-Fi/音频并发。优先稳定性和功耗，清晰度不足再比较较高分辨率。

## 音频规格交叉检查

- INMP441 资料 DS-INMP441-00 Rev 1.1 表 1、2 和数字接口章节给出器件供电 1.62–3.63 V、SCK 0.5–3.2 MHz、24 位 I²S、每个立体声帧 64 个时钟。[原厂地址](https://invensense.tdk.com/wp-content/uploads/2015/02/INMP441.pdf)本轮不可用。核对了两份内容相同的原厂文档存档 [A](https://github.com/SebGalina/FPVSoundLogger/blob/main/resources/datasheet/INMP441.pdf) 和 [B](https://github.com/MarcoMattiuz/TelephoneAI/blob/master/datasheets/INMP441%20%281%29.pdf)，SHA-256 为 `ddcc8ac55f9ff15e93760b5d01814bccbef0cebbb3857e0fb3954b2b4973d150`。还需供应商确认模块真伪、引出和声孔位置。
- [ADI MAX98357A/B 数据表](https://www.analog.com/media/en/technical-documentation/data-sheets/MAX98357A-MAX98357B.pdf)列出 2.5–5.5 V、A 版 I²S、16/24/32 位，B 版为左对齐。时钟支持 32/48/64 倍帧率。5 V、4 Ω 的 3.2 W 指标不能视为 3 W 扬声器的稳定工作点。模块与芯片要求应分开核实。
- 试验候选 16 kHz × 两个 32 位槽 = 1.024 MHz。单麦只使用选定槽的有效 24 位，播放声道按功放板选择。共享格式仍需核验位对齐、时序、电平、静音、底噪、供电及 AEC 参考。以上只说明参数有交集，不构成接线、音质或全双工实测。验证顺序见[实时音频](REALTIME_AUDIO.md)。
