# tuyaopen-platform-JIELI

English | [中文](README_zh.md)

TuyaOpen 平台适配仓库，提供 JieLi（杰理）AC791/WL82 与 AC792N/WL83 的构建支持、TKL 适配和厂商 SDK。本仓库是 TuyaOpen 的子仓库，由 `tos.py` 自动下载，不能单独编译。

| 板卡 | 芯片 |
| --- | --- |
| `AC79_DevKitBoard` | AC791 / WL82 |
| `AC792N_Develop_Board` | AC792N / WL83 |

## 使用

在主仓根目录加载环境，进入应用目录，使用预设选板。AC792N 使用 `AC792N_Develop_Board.config`。

```powershell
. .\export.ps1
cd examples/peripherals/gpio
tos.py config choice -d -c AC79_DevKitBoard.config --keep-build
tos.py config get BOARD_CHOICE
tos.py build
```

构建时会自动准备 pi32v2 工具链：Windows 解压仓库内的 portable 包，Linux 首次构建下载固定版本。也可以用 `JIELI_TOOL_DIR` 指向已安装的工具链。

## Windows USB 烧录

连接开发板的 USB 下载口，执行 `tos.py flash`。同时只连接一块待烧录的杰理开发板。

| 下载器状态 | 操作 |
| --- | --- |
| UDISK，尚未开始写入 | 若下载未启动，短按一次 RESET。 |
| 写入前报告 Device Offline | 等待 UBOOT 最多 40 秒。识别到唯一匹配的设备后自动重试一次。 |
| Flash write started | 保持 USB 连接，不要复位。写入失败时不会自动重试。 |

启动日志中的 `[JIELI] reset` 显示复位源和启动时的可用内存。WL82 的 `VDDIO LOW` 仅表示芯片报告低压复位，不能单凭此项判断外部供电故障。

## SDK 路径

| 芯片 | 默认目录（相对 `platform/JIELI/`） | 源码目录 |
| --- | --- | --- |
| WL82 | `chip/wl82/AC79_AIoT_SDK` | SDK 根目录 |
| WL83 | `chip/wl83/AC792_SDK` | SDK 根目录下的 `sdk/` |

默认无需设置 `JIELI_SDK_ROOT`。使用外部 SDK 时，配置前指定仓库根目录，例如 `$env:JIELI_SDK_ROOT = 'D:\sdk\AC792_SDK'`。相对路径以 `platform/JIELI/` 为起点。构建会检查所选芯片的板级 Makefile，指定路径无效时直接报错。切换 SDK 后重新配置。WL82 已停止自动搜索旧版顶层目录。

## 目录

- `chip/`：厂商 SDK 源码
- `tuyaos/`：TKL 适配与平台入口
- `tools/`：构建、工具链与烧录脚本
- [平台维护指南](docs/jieli-tkl.md)：适配架构与已知硬件问题
