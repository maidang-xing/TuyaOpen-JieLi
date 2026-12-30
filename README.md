# tuyaopen-platform-JIELI

English | [中文](README_zh.md)

TuyaOpen platform for JieLi AC791/WL82 and AC792N/WL83: build support, TKL adaptation and the vendor SDKs. This repository is a sub-repository of TuyaOpen, downloaded by `tos.py`; it is not built standalone.

| Board | Chip |
| --- | --- |
| `AC79_DevKitBoard` | AC791 / WL82 |
| `AC792N_Develop_Board` | AC792N / WL83 |

## Usage

Load the environment in the main repository and change to an application directory. For AC792N use `AC792N_Develop_Board.config`.

```powershell
. .\export.ps1
cd examples/peripherals/gpio
tos.py config choice -d -c AC79_DevKitBoard.config --keep-build
tos.py config get BOARD_CHOICE
tos.py build
```

The pi32v2 toolchain is prepared automatically: on Windows from the portable archive in this repository, on Linux downloaded once on the first build. Set `JIELI_TOOL_DIR` to use an existing installation instead.

## Windows USB flashing

Connect one JieLi board through its USB download port and run `tos.py flash`.

| Downloader state | Action |
| --- | --- |
| UDISK, before writing | If the download stalls, press RESET once. |
| Device Offline before writing | The uploader waits up to 40 seconds for one matching UBOOT device and retries once. |
| Flash write started | Keep USB connected and do not reset the board. Write failures are never retried automatically. |

The `[JIELI] reset` boot log reports the reset source and available memory. WL82 reports `VDDIO LOW` for a low-voltage reset. This alone cannot identify the external cause.

## SDK location

| Chip | Default checkout under `platform/JIELI/` | Source directory |
| --- | --- | --- |
| WL82 | `chip/wl82/AC79_AIoT_SDK` | checkout root |
| WL83 | `chip/wl83/AC792_SDK` | `sdk/` inside the checkout |

Leave `JIELI_SDK_ROOT` unset for the bundled SDK. For an external SDK set it to the checkout root before configuring, for example `$env:JIELI_SDK_ROOT = 'D:\sdk\AC792_SDK'`. Relative paths start at `platform/JIELI/`. The build checks the selected chip's board Makefile and rejects invalid overrides. Reconfigure after changing the SDK. WL82 no longer searches the old top-level directories.

## Layout

- `chip/` — vendor SDK sources
- `tuyaos/` — TKL adapters and platform entry points
- `tools/` — build, toolchain and flashing scripts
- [Platform maintenance](docs/jieli-maintenance.md) — adaptation architecture and known hardware issues
