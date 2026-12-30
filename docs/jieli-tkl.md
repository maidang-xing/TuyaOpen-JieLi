# JIELI TKL 适配说明

[English](jieli-maintenance.md)

## 分层

| 层 | 位置 | 职责 |
|---|---|---|
| 厂商 SDK | `chip/wl82`、`chip/wl83` | 只读，不修改 |
| 构建适配 | `tools/jieli_build/` | 将可写文件复制到 `.build/jieli-staging/`，改写 vendor `board.c` |
| TKL 适配 | `tuyaos/tuyaos_adapter/` | TKL 实现 + 设备注册 |
| 板级 | 主仓 `boards/JIELI/` | Kconfig、`board_register_hardware()` |

## 设备注册模型

厂商没有运行期注册 API。`REGISTER_DEVICES()` 把 `struct dev_node[]` 放进
`.device` 段，`devices_init()` 遍历链接器符号 `_device_node_begin..end` 初始化
整张表。因此：

- 设备在**链接期**进表，在**运行期**由 `dev_open("name", priv)` 取用
- TKL 源码自己声明设备表，例：`tkl_pwm.c` 的 `REGISTER_DEVICE(pwm1_node)`
- 板级差异用 `#if defined(JIELI_SELECTED_CHIP_WL82)` / `WL83`

**配置读取时机**（决定哪些外设运行期可配）：

| 外设 | 何时读平台数据 | 运行期换脚 |
|---|---|---|
| UART | `*_open()` | WL82 日志与 CLI 共用 UART1，UART0 打开前选择固定引脚组，可选 UART2 固定 PH2/PH3。WL83 默认 TX/RX 为 UART2 PB4/PB5、UART3 PB2/PB3、UART4 PB6/PB7，可在打开应用串口前换脚 |
| PWM | `*_open()`，引脚来自板级配置 | WL82 仅 0/1，WL83 仅 4/5。WL83 的 6/7 使用静态引脚 |
| SPI | `dev_open()`，`tkl_spi_init()` 可在 open 前改写引脚 | wl83 可以；wl82 是固定分组 |
| IIC | 编译期平台数据 | 硬件端口可以（open 后适配层重新应用）；软件 IIC 不行 |

## 板级引脚从哪来

在主仓 `boards/JIELI/<BOARD>/` 维护 Kconfig、预设和设备注册。新增同能力板参见主仓 `boards/JIELI/README.md`。普通引脚由 `tuya_kconfig.h` 直接提供，C 使用无 `CONFIG_` 前缀的宏。`board_config.py` 仅处理需要进入原厂规则的配置和检查，不生成普通外设转换头。静态可选端口用单独使能项，GPIO 0 合法。不要反向解析板级 C 文件。

## IIC 端口

| 芯片 | TKL 端口 | 实现与限制 |
|---|---|---|
| WL82 | 0 | 软件。无摄像头时默认 PA0/PA1，摄像头选中时默认 PH0/PH1。 |
| WL82 | 1 | 静态 PA7/PA8、PC1/PC2 或 USB DPA/DMA 走硬件，其他静态脚对走软件。GC0310 的 PH0/PH1 要留给软件控制。仅已选择硬件的端口可按合法组重映射。 |
| WL83 | 0、1、2 | 硬件，初始化前可按脚重映射。 |
| WL83 | 3 | 软件，`ENABLE_JIELI_IIC3` 默认关闭，启用时必须提供不同的 SCL 和 SDA。 |

历史 AC791 调试中，摄像头控制总线使用硬件 PH0/PH1 时遇到 SPI 无帧和 `tag_err`。这条经验供回归排查，当前候选未做实板复测。

## DVP 同步极性

`tkl_dvp_init()` 的 `sync_polarity` 由上层按**传感器**填写，不是板级开关：

- 本平台注册的传感器描述符固定为 **HSYNC / VSYNC 都是高有效**
  （`SEN_MBUS_HSYNC_ACTIVE_HIGH | SEN_MBUS_VSYNC_ACTIVE_HIGH`），而厂商描述符是
  **静态**的、注册后改不了，所以只支持 `TUYA_DVP_SYNC_MODE_0`；其它取值返回
  `OPRT_NOT_SUPPORTED`（越界 4.. 才返回 `OPRT_INVALID_PARM`）——**明确拒绝，不静默忽略**。
- **H-V SYNC 互换不是极性**：WL82/AC791 把 SYNC0 接 VSYNC、SYNC1 接 HSYNC
  （厂商 `CONFIG_CAMERA_H_V_EXCHANGE`），由板级 `jieli_media.h` 声明 `JIELI_BOARD_CAMERA_HV_SYNC_SWAP`，该符号没有 Kconfig 编辑入口，
  在编译期写进描述符的 `.sync_config`。缺了它 ISP 只报 `isc line err`、永远凑不满一帧。
  这一项不经过 `sync_polarity`，也不应该塞进极性枚举。
- 换极性需要改描述的 arg（即改板/改平台），不是调用参数。

## 构建门控

TKL 源文件清单是 `tuyaos/tuyaos_adapter/adapter_sources.txt`，每行 `源文件 [CONFIG_XXX]`。
源文件内部不要用 `#if CONFIG_*` 包整个文件。

## 板级矩阵

| | wl82 / AC79_DevKitBoard (AC791) | wl83 / AC792N_Develop_Board |
|---|---|---|
| Flash / SDRAM | 8M / 8M | 8M / 16M |
| 显示 | ILI9488 320x480，8-bit EMI（MCU8080） | MIPI-DSI |
| 音频 | 无 `audio_adc/dac.h`，用自有 TKL provider | 需要 media 打开 CVP |
| UART 接收 | 轮询线程，UART1 PB3/PB7 | 接收事件线程，UART2 PB4/PB5 |

## 既往硬件排查记录（需按具体板型复核）

**显示**
- LVGL 给的是小端 RGB565，8-bit EMI 上必须 `is_swap = true`（厂商
  `ili9488_clear_screen()` 按高字节先打包）。否则黑白正常、彩色全错。
- init 序列必须用厂商 `lcd_ili9488.c` 的 `code1[]`。TuyaOpen RGB 版序列的
  `0xB6 = 0x3B`、`MADCTL 0x48` 会让整幅画面变负片。
- 反色**不是** `0x21` INVON 造成的，厂商序列同样开 INVON。

**音频**
- PA mute 极性：PE15 高 = 功放开（LEVEL=0 覆盖时反过来），需要短接 J24。
- `audio_dac_set_volume()` 单独调用无效，必须先 `app_audio_state_switch()`。
- 板载麦克风需要 ADC 增益 19，两个麦克风不能同时打开。

## 原厂升级与验收

基线为 WL82 `AC79_AIoT_SDK` 和 WL83 `AC792_SDK`，Git 子树分别为 `97cfd90d20bd` 和 `264ad161b73f`。升级时先核对目录、编译器和补丁锚点。目录链接可能指向原厂树，禁止沿链接写入。只在应用私有 staging 内修改真实副本。

1. `build_plan.py` 与 `build_example.py` 核对同一轮求值、芯片、板名和路径。`makefile.py` 生成独立 `tuya.mk`。核对原厂 Makefile 字节、入口、任务表和 WL83 音频对象专用标志。无音频板不得读取其他板的音频头。
2. `sdk_overlay.py` 管理暂存和缓存。`board.c` 挂接 `jieli_devices.inc` 和 `jieli_board_init.h`，保留 UART 和启动顺序适配。复核两颗芯片的 ADC 单次初始化、设备表、网络和 BLE 配置。WL83 还需核对 DDR、USB、面板及内存规格。检查 `device_node_begin` 到 `device_node_end` 的名称唯一性，并实测打开和关闭。
3. `isd_config_rule.c` 保留连续数据区，按配置更新 VM。WL82 预设单区，WL83 双区默认使用 40 KiB VM，支持 USB HID 升级。保留旧设备的 32 KiB VM 时，设置 `CONFIG_JIELI_WL83_HID_UPGRADE=n`。仅原始 8 MiB、32 KiB VM 和默认五区沿用原厂云端流，其他布局的云端 UG 增加 32 字节 `TJL1` 头。禁止跨布局 OTA。布局头不提供签名认证。
4. 在平台目录运行 `python -m unittest discover -s tests`，需要主机 GCC。Windows 原生链接后按下方命令离线验包。核对 Map、ELF、原始分段、FW、UFW、VM、BTIF、USER 和布局报告。冷构建、热切换、失败重试和并发后对比原厂路径与哈希。

```powershell
python tests/verify_offline_package.py $stagedTools $newOutput $objcopy
```

参数依次为 staging 中的 `cpu/wl82/tools` 或 `sdk/cpu/wl83/tools`、不存在的新输出目录及 pi32 的 `llvm-objcopy.exe` 完整路径。不要将离线打包当作烧录、数据保留或 OTA 验收。另测重启、断电回退和双向切换。

## 构建与烧录一致性

默认下载、构建和清理共用构建目录锁。旧 staging 需要重建。同版本重新生成 QIO 时旧 UA、UG 失效，发布归档请另存。下载后的打包报错不代表设备未写入，请先核对设备版本。自定义下载命令自行负责检查。

WL82 日志和服务串口在同一处生成，共用控制器时优先使用日志引脚。WL82 和 WL83 的 SDK、TKL、Pinmux 和 CLI 使用相同的串口编号。共用 CLI 时配置 RX 和 115200 8N1，需上板验证并发收发。批量 pinmux 在同一把锁内预检所有路由，预检失败不会操作硬件。原厂硬件调用失败时，不保证撤销已经执行的操作。

## 摄像头与显示接线

启用摄像头或 MIPI-DSI 屏时，从同芯片参考板复制 `jieli_media.h`，放在板级 `Kconfig` 旁。保持头文件自包含。原厂构建会把它复制到暂存区的适配器头文件目录，按文件内容判断是否重新暂存。没有这两类设备的板可省略该文件。设备仍由板级代码注册。

- WL82 的 `JIELI_CAMERA_XCLK` 和 `JIELI_CAMERA_RESET` 使用两个不同的 GPIO 平铺编号。按传感器位序核对 `JIELI_DVP_DATA`、时钟、同步脚、组号和 `JIELI_BOARD_CAMERA_HV_SYNC_SWAP`。SPI 摄像头还需核对 SPI2 引脚组。AC79 选择任一摄像头后，IIC0 固定使用 PH0/PH1，选择 GC0310 后 IIC1 也使用 PH0/PH1。新板在板级 Kconfig 修改这些默认值。切换模组后检查分辨率和帧率。PWM 需避开已选摄像头控制脚和启用的 UART2 引脚。
- WL83 的 `JIELI_DSI_CLK`、`JIELI_DSI_D0`、`JIELI_DSI_D1` 使用 0 到 4 之间互不重复的物理通道编号，仍需核对芯片及屏幕支持的走线。CSI 和 DVP 分支分别配置 IIC 总线、XCLK、PWDN 和复位脚。参考板 CSI 接口的 PWDN 使用 PE11。日志和 CLI 共用 J26 的 PB4/PB5（`TUYA_UART_NUM_2`）。DVP0 与屏幕同时启用时也要生成 640 × 480 采集宏。

修改后重新构建，比较暂存头和板目录原件。上板验证屏幕初始化、图像方向、摄像头出帧及串口接收，编译无法证明实物接线正确。

### 摄像头和总线路由选择

AC79 可选 `JIELI_BOARD_CAMERA_GC0310`、`JIELI_BOARD_CAMERA_GC2145` 或 `JIELI_BOARD_CAMERA_NONE`。有摄像头时板级选择 `JIELI_BOARD_CAMERA_SPI` 或 `JIELI_BOARD_CAMERA_DVP` 接口。其他总线可继续使用 `ENABLE_SPI=y`。应用需要通用 SPI2 时，执行 `tos.py config set JIELI_BOARD_CAMERA_NONE=y ENABLE_SPI=y`。

| AC79 选择 | 设备归属 | 应用总线使用 |
| --- | --- | --- |
| GC0310 | 摄像头独占唯一的 `spi2` 节点，使用从机模式。 | 使用 SPI0/1。TDD 通过 IIC1 控制传感器。TKL 拒绝打开占用同组引脚的 IIC0。 |
| GC2145 | DVP 占用 C 组数据脚及 A 组控制脚，不注册 `spi2`。 | 使用 SPI0/1。传感器使用 IIC0。默认 IIC1 的 PA7/PA8 与 DVP 冲突，需先在板级配置空闲的静态引脚对。 |
| 无摄像头 | 开启 SPI 后由 TKL 注册 SPI2。 | 默认 A 组，UART2 占用 PH2/PH3 时使用 C 组。 |

`JIELI_BOARD_SPI2_RESERVED` 隐藏板级 SPI2 组选择。初始化或重映射已保留的 SPI2 返回 `OPRT_NOT_SUPPORTED`。原厂关闭失败时先重试 `tkl_spi_deinit`，成功后再复用。Pinmux 无法检测外接设备的实际占用，共用控制总线时还要核对原理图和驱动归属。

WL82 的 8080 控制脚在 `boards/JIELI/AC79_DevKitBoard/Kconfig` 配置。两脚必须不同。

| 配置项 | 默认 GPIO | 信号 |
| --- | --- | --- |
| `JIELI_BOARD_LCD_DC_PIN` | 41（PC9） | 命令 / 数据 |
| `JIELI_BOARD_LCD_RST_PIN` | 16（PB0） | 屏幕复位。与触摸共用时由屏幕驱动控制。 |

关闭摄像头时，DVP 驱动输出采集时长和帧统计。WL82 的 `no_buffer` 表示未取得接收缓冲，`truncated` 表示缓冲无效或容量不足。WL83 分别统计原始帧、JPEG 和未完成的输出，按配置跳过的 JPEG 不算丢帧。

WL83 在板级 Kconfig 使用 `JIELI_BOARD_DISPLAY_RESET_PIN` 和 `JIELI_BOARD_DISPLAY_BACKLIGHT_PIN`。两者为不同的 GPIO 平铺编号，AC792N 使用 16 和 17。TDD 注册与原厂暂存头共用这两个值。迁移旧板时替换原字符串配置 `JIELI_BOARD_DISPLAY_RESET_IO` 和 `JIELI_BOARD_DISPLAY_BACKLIGHT_IO`。`jieli_media.h` 的 `JIELI_NATIVE_LCD` 分支中，原厂屏幕选择宏应与 `JIELI_BOARD_DISPLAY_PANEL` 和实际 TDD 匹配。新驱动和新时序仍需单独验证。
