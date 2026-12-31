# JieLi platform maintenance

[中文](jieli-tkl.md)

## Configuration and ownership

Keep wiring, the preset and `board_register_hardware()` in the main repository under `boards/JIELI/<BOARD>/`. Follow `boards/JIELI/README.md` for a new board using existing peripherals. Drivers read ordinary pins from `tuya_kconfig.h` without the `CONFIG_` prefix. Treat GPIO 0 as valid. Give optional devices explicit enable switches. Never parse board C sources to reconstruct configuration.

Use `tuyaos/tuyaos_adapter/adapter_sources.txt` for TKL source selection. TKL owns its low-level device registrations. `jieli_devices.inc` and `jieli_board_init.h` integrate the remaining board nodes and startup into staged `board.c`. Inspect names between `device_node_begin` and `device_node_end` for duplicates and missing nodes. Test opening, closing and reopening each required device on hardware.

| Device | WL82 / AC79 | WL83 / AC792N |
|---|---|---|
| Flash / SDRAM | 8 / 8 MiB | 8 / 16 MiB |
| UART | UART1 PB3/PB7 for logs and CLI, polling. Select a UART0 pin pair before opening. Optional UART2 fixed at PH2/PH3. | UART2 PB4/PB5, UART3 PB2/PB3, UART4 PB6/PB7 (TX/RX). Remap before opening. |
| IIC | Software 0. Static PA7/PA8, PC1/PC2 and USB DPA/DMA use hardware 1. GC0310 uses software 1 on PH0/PH1. | Hardware 0–2. Enable software 3 with `ENABLE_JIELI_IIC3` and distinct SCL/SDA. |
| SPI | Use complete hardware groups. | Assign pins before init. |
| PWM | Remap 0/1. Reserve PH2/PH3 for camera or UART2. | Remap 4/5. Static 6/7 share TIMER4/5 with Timer1/2 until deinit. |
| Video | MCU8080. The board sets `JIELI_BOARD_CAMERA_HV_SYNC_SWAP` in `jieli_media.h`. This signal mapping is independent of polarity. | MIPI-DSI. Check panel reset, backlight, CSI and DVP routes. |

## SDK upgrade checklist

1. Compare WL82 `AC79_AIoT_SDK` and WL83 `AC792_SDK` to Git subtrees `97cfd90d20bd` and `264ad161b73f`. Verify toolchain, paths and patch anchors. Follow no writable path through a link to the vendor tree. Patch private copies only.
2. Check `build_plan.py` and `build_example.py` agree on the evaluated configuration, board, chip and paths. `makefile.py` generates `tuya.mk`. Compare the vendor Makefile byte for byte. Inspect entry points, task tables and WL83 per-object audio flags. Require local `audio_config.h` for audio boards. Never borrow a reference profile.
3. Review staging and cache invalidation in `sdk_overlay.py`. Verify UART, ADC startup exactly once, network and BLE features, WL83 DDR, USB and display configuration. Check retained regions in `isd_config_rule.c` against the generated C layout. Repeat cold, warm, failed and concurrent builds. Compare vendor paths and hashes.
4. Run `python -m unittest discover -s tests` from the platform root with host GCC available. On Windows, after native linking, use the staged `cpu/wl82/tools` or `sdk/cpu/wl83/tools`, a fresh output directory and the absolute pi32 `llvm-objcopy.exe` path.

```powershell
python tests/verify_offline_package.py $stagedTools $newOutput $objcopy
```

Check Map, ELF, raw sections, FW, UFW, VM, BTIF and USER. AC79 defaults to one bank. AC792N defaults to two banks with 40 KiB VM for HID recovery. Legacy devices use 32 KiB VM. Reserve 0x20000 for both boot areas before dividing the remaining space between the banks. Only the original 8 MiB flash, 32 KiB VM and default five partitions use an untagged cloud UG. All other layouts require the 32-byte `TJL1` header. Migrate older custom devices over a wired connection. The layout check provides no authentication. Never change layouts over OTA. Test data retention, reboot, both bank directions and interruption on a board.

### WL83 Wi-Fi and update checks

On a cold start, the forced STA configuration starts association inside `wifi_on()`. Set the joining state before that call so synchronous events are visible. On a running radio, use `wifi_enter_sta_mode()` for a retry or a transition from AP. Check the SDK's packed `wifi_store_info` when updating vendor headers. WL83 has three SSID entries and WL82 has two. Both use slot 0 for STA and slot 1 for AP.

On a provisioned AC792N, record STA start, association, DHCP, MQTT and AI authentication separately. An immediate STA stop and restart before the first scan indicates a duplicate transition. Check cold boot, saved-network retry and provisioning separately. Do not count a later reconnect as first-attempt success.

For WL83 dual bank, use `-update_files embedded`. The raw JL stream contains a 32-byte `update_data` header and two `app_core` headers. The second one is part of the first section. The bridge and TKL check the offsets and lengths before publishing or writing. Exclude the optional Tuya layout prefix from all JL sizes. A `normal` package must be rebuilt with the embedded profile. Do not replay the section header in the writer. A successful WL83 write returns zero or the requested byte count. Abort on a partial count or an error.

Run `python -m unittest discover -s tests` in the platform repository and `python tests/display/test_frame_pool.py` in TuyaOpen. Host checks cover simulated callbacks and writes. Use a real board to confirm both banks boot, retained data survives, and camera preview stays responsive during capture and voice playback.

## Build and download consistency

The default bridge uses the same output lock as build and clean. Rebuild after upgrading from an older staging format. A successful QIO rebuild invalidates existing UA and UG siblings even for the same project version. Keep archived releases outside the build directory. A failing post-download packaging check can occur after the device was written. Inspect the running version before retrying. Custom uploader commands own their own checks.

For WL82 the log and service UART definitions are rendered in a single pass against the pinned UART2 record. The log pins take priority on a shared port. SDK, TKL, pinmux and CLI use the same UART numbers on both chips. The SDK owns its device record. Use 115200 8N1 and configure RX for CLI sharing. Verify simultaneous output and reception on hardware. Batch pinmux validates the list before hardware calls, with the same lock as single changes and reapply hooks. If a hardware call fails, completed hardware operations are not automatically undone.

## Camera and display wiring

For an active camera or MIPI-DSI panel, keep `jieli_media.h` beside the board's `Kconfig`. Copy the header from a board on the same chip. Keep the file self-contained. The native build copies it into the staged adapter include directory and tracks its content. A board without these devices can omit it. The board code still registers the devices.

- On WL82 set `JIELI_CAMERA_XCLK` and `JIELI_CAMERA_RESET` to distinct flat GPIO numbers. Check `JIELI_DVP_DATA` in sensor bit order, clock, sync, group and `JIELI_BOARD_CAMERA_HV_SYNC_SWAP`. For SPI, verify the SPI2 group as well. The AC79 board fixes IIC0 to PH0/PH1 when either camera is selected and IIC1 to PH0/PH1 for GC0310. Change those defaults in a new board's Kconfig. Check dimensions and FPS after switching modules. PWM must avoid the selected camera control pins and enabled UART2 pins.
- On WL83 set `JIELI_DSI_CLK`, `JIELI_DSI_D0` and `JIELI_DSI_D1` to distinct physical lane indices from 0 to 4. Verify routing against the chip and panel specifications. The CSI and DVP branches select the IIC bus, XCLK, PWDN and reset. The CSI connector uses PE11 for PWDN. Logs and CLI use J26 on PB4/PB5 (`TUYA_UART_NUM_2`). A DVP0 build needs 640 × 480 capture macros even with the display enabled.

Rebuild after editing and compare the staged header with the board copy. Test panel initialization, image orientation, camera frames and UART reception on the actual board. Compilation alone cannot verify physical wiring.

### Selecting camera and bus routes

On AC79 select `JIELI_BOARD_CAMERA_GC0310`, `JIELI_BOARD_CAMERA_GC2145` or `JIELI_BOARD_CAMERA_NONE`. The board selects one backend, `JIELI_BOARD_CAMERA_SPI` or `JIELI_BOARD_CAMERA_DVP`, when a camera is present. Leave `ENABLE_SPI=y` for the other buses. For general-purpose SPI2, set `CONFIG_JIELI_BOARD_CAMERA_NONE=y` and `CONFIG_ENABLE_SPI=y` in the preset.

| AC79 selection | Device ownership | Application bus access |
| --- | --- | --- |
| GC0310 | The camera owns the only `spi2` node. It runs as a slave. | Use SPI0/1. The TDD controls the sensor through IIC1. TKL rejects IIC0 on the same pads. |
| GC2145 | DVP uses the group C data pins and group A control pins. No `spi2` node. | Use SPI0/1. The sensor uses IIC0. Default IIC1 on PA7/PA8 conflicts with DVP. Select a free static pair before opening. |
| None | TKL registers SPI2 when SPI is enabled. | Group A is the default unless UART2 needs PH2/PH3. Then use C. |

`JIELI_BOARD_SPI2_RESERVED` hides the board's SPI2 group choice. A reserved bus returns `OPRT_NOT_SUPPORTED` on init or remap. If an SDK close fails, retry `tkl_spi_deinit` before reuse. Pinmux checks do not detect external devices wired to the same pad. For shared control buses verify the schematic and driver ownership.

On WL83 use `JIELI_BOARD_DISPLAY_RESET_PIN` and `JIELI_BOARD_DISPLAY_BACKLIGHT_PIN` in the board Kconfig. These are distinct flat GPIO numbers, 16 and 17 on AC792N. Both TDD registration and the staged SDK header consume these values. Replace legacy string settings `JIELI_BOARD_DISPLAY_RESET_IO` and `JIELI_BOARD_DISPLAY_BACKLIGHT_IO` when migrating a board. Keep the LCD selector under `JIELI_NATIVE_LCD` in `jieli_media.h` aligned with `JIELI_BOARD_DISPLAY_PANEL` and the actual TDD. A new driver or new timing profile still requires validation.
