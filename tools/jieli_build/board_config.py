"""Apply board-specific configuration to staging copies of SDK files."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Optional

from .errors import BuildError
from .board_facts import BoardFacts, LogUart
from .staging_fs import write_staged_bytes, write_staged_text

# The UART platform data names both the pins and the port group they belong to
# (``.port = PORTA_5_6`` next to ``.tx_pin = IO_PORTA_05``). The board states the
# pins; the group is derived from them, because the schema has no field for it
# and a pin pair is what actually selects the group.
_PIN_PATTERN = re.compile(r"^IO_PORT([A-Z])_(\d{1,2})$")

_UART_GROUPS = {
    0: {"PORTA_5_6", "PORTB_1_2", "PORTA_3_4", "PORTH_0_1"},
    1: {"PORTH_6_7", "PORTC_3_4", "PORTB_3_4"},
    2: {"PORTH_2_3", "PORTC_9_10", "PORTB_6_7", "PORTE_0_1"},
}


def _uart_block(port, tx, rx, baud, debug):
    """Render a complete demo_hello UART record, never patch individual fields."""
    if port not in _UART_GROUPS or not tx:
        raise BuildError(f"Unsupported UART{port} or missing TX")
    group = "PORT_REMAP"
    a, b = _PIN_PATTERN.fullmatch(tx), _PIN_PATTERN.fullmatch(rx)
    if not debug and a and b and a[1] == b[1]:
        candidate = f"PORT{a[1]}_{int(a[2])}_{int(b[2])}"
        if candidate in _UART_GROUPS[port]:
            group = candidate
    channel = 0 if debug else 1
    channels = ""
    if group == "PORT_REMAP":
        channels = f"    .output_channel = OUTPUT_CHANNEL{channel},\n"
        if rx != "-1":
            # WL82 ChatBot reuses input 0. Keep RX tied to the controller
            # even when it also carries logs (TKL uart1 uses input 2).
            channels += f"    .input_channel = INPUT_CHANNEL{port + 1},\n"
    return f"""UART{port}_PLATFORM_DATA_BEGIN(uart{port}_data)
    .baudrate = {baud},
    .port = {group},
{channels}    .tx_pin = {tx},
    .rx_pin = {rx},
    .max_continue_recv_cnt = 1024,
    .idle_sys_clk_cnt = 500000,
    .clk_src = PLL_48M,
    .flags = {"UART_DEBUG" if debug else "0"},
UART{port}_PLATFORM_DATA_END();"""


def configure_wl82_uarts(board_file: Path, facts: BoardFacts) -> None:
    """The pinned WL82 demo has one UART2 definition and one UART2 node."""
    log, service = facts.log_uart, facts.service_uart
    if not log.tx_pin:
        raise BuildError(f"{facts.board}: missing TX for log UART{log.port}")
    text = board_file.read_text(encoding="utf-8")
    start = "UART2_PLATFORM_DATA_BEGIN(uart2_data)"
    stop = "UART2_PLATFORM_DATA_END();"
    if text.count(start) != 1 or text.count(stop) != 1 or text.index(stop) < text.index(start):
        raise BuildError(f"{board_file}: expected one UART2 definition")
    original = text[text.index(start):text.index(stop) + len(stop)]
    records = {2: original, log.port: _uart_block(log.port, log.tx_pin, log.rx_pin or "-1", log.baudrate, True)}
    if service:
        shared = service.port == log.port
        if shared:
            if not log.rx_pin and service.rx_pin == log.tx_pin:
                raise BuildError("Shared UART requires distinct TX and RX pins")
            records[service.port] = _uart_block(log.port, log.tx_pin, log.rx_pin or service.rx_pin,
                                                log.baudrate, True)
        else:
            if {log.tx_pin, log.rx_pin} & {service.tx_pin, service.rx_pin}:
                raise BuildError("Log and service UART pins overlap")
            records[service.port] = _uart_block(service.port, service.tx_pin, service.rx_pin, 115200, False)
    table = "REGISTER_DEVICES(device_table) = {"
    for port in sorted(records):
        if port != 2:
            name = f"uart{port}"
            text = _replace_once(text, board_file, table,
                                 table + f'\n    {{"{name}", &uart_dev_ops, (void *)&{name}_data }},')
    text = _replace_once(text, board_file, original, "\n\n".join(records[n] for n in sorted(records)))
    text = _replace_once(text, board_file, "uart_init(&uart2_data);", f"uart_init(&uart{log.port}_data);")
    write_staged_text(board_file, text)


def configure_wl83_uart(board_file: Path, board_header: Path, log: LogUart) -> None:
    """Keep the vendor debug record and select its controller in the staged SDK."""
    header = board_header.read_text(encoding="utf-8")
    settings = {"TCFG_UART0_BAUDRATE": str(log.baudrate), "TCFG_UART0_RX_IO": log.rx_pin or "(-1)"}
    if log.tx_pin:
        settings["TCFG_DEBUG_PORT"] = log.tx_pin
    for macro, value in settings.items():
        header, count = re.subn(rf"(?m)^(#define[ \t]+{macro}[ \t]+)\S+", rf"\g<1>{value}", header)
        if count != 1:
            raise BuildError(f"Expected one {macro} in {board_header}")
    text = board_file.read_text(encoding="utf-8")
    for suffix in ("BEGIN", "END"):
        token = f"UART0_PLATFORM_DATA_{suffix}"
        text = _replace_once(text, board_file, token, f"UART{log.port}_PLATFORM_DATA_{suffix}")
    text = _replace_once(text, board_file, '"uart0", &uart_dev_ops', f'"uart{log.port}", &uart_dev_ops')
    write_staged_text(board_header, header)
    write_staged_text(board_file, text)


def configure_full_stack_app_config(app_config_file: Path) -> None:
    """Enable the vendor Wi-Fi/BLE pieces used by the Tuya full-stack image."""
    if not app_config_file.is_file():
        return

    content = app_config_file.read_text(encoding="utf-8")
    marker = "/* TuyaOpen Jieli full-stack network/BLE configuration. */"
    if marker in content:
        return

    config = """/* TuyaOpen Jieli full-stack network/BLE configuration. */
#define CONFIG_NET_ENABLE                  1
#define CONFIG_WIFI_ENABLE

#ifdef CONFIG_BT_ENABLE
#define TCFG_BT_MODE                       BT_NORMAL
#define CONFIG_BT_RX_BUFF_SIZE              0
#define CONFIG_BT_TX_BUFF_SIZE              0
#define TCFG_USER_BLE_ENABLE                1
#define TCFG_USER_BT_CLASSIC_ENABLE         0
#define BT_NET_CFG_EN                       0
#define BT_NET_HID_EN                       0
#define TCFG_BLE_SECURITY_EN                0
#endif

"""
    insert_at = content.rfind("#endif")
    if insert_at < 0:
        raise BuildError(f"Jieli app_config.h has no final #endif: {app_config_file}")
    write_staged_text(app_config_file, content[:insert_at] + config + content[insert_at:])

def _rewrite_memory_macros(config_file: Path, sizes: dict[str, int]) -> None:
    """Set named memory macros exactly once in an SDK staging config."""
    if not config_file.is_file():
        raise BuildError(f"Jieli config not found: {config_file}")

    content = config_file.read_text(encoding="utf-8")
    for macro, size_mib in sizes.items():
        pattern = re.compile(rf"(?m)^([ \t]*#define[ \t]+{macro}[ \t]+)[^\r\n]*$")
        content, count = pattern.subn(
            lambda match: f"{match.group(1)}({size_mib} * 1024 * 1024)",
            content,
        )
        if count != 1:
            raise BuildError(
                f"Expected exactly one {macro} definition in {config_file}, found {count}"
            )

    write_staged_text(config_file, content)

def configure_board_memory(
    config_file: Path, facts: BoardFacts, ddr_config_file: Optional[Path] = None
) -> None:
    """Apply the board's memory map to the SDK config that carries it.

    ``config_file`` is where this chip's SDK keeps ``__FLASH_SIZE__`` and
    ``__SDRAM_SIZE__``. ``ddr_config_file`` is the board profile that gates the
    external DDR through ``CONFIG_NO_SDRAM_ENABLE``; a chip whose DDR is not
    gated that way passes none, and a board that declares DDR then fails rather
    than silently staging a map the SDK will not use.
    """
    _rewrite_memory_macros(
        config_file,
        {
            "__FLASH_SIZE__": facts.memory.flash_mib,
            "__SDRAM_SIZE__": facts.memory.sdram_mib,
        },
    )

    if not facts.memory.external_ddr:
        return
    if ddr_config_file is None:
        raise BuildError(
            f"{facts.board} declares external DDR, but this chip's SDK enables "
            f"it through a board profile the platform did not stage"
        )
    if not ddr_config_file.is_file():
        raise BuildError(f"Jieli board config not found: {ddr_config_file}")
    content = ddr_config_file.read_text(encoding="utf-8")
    content, count = re.subn(
        r"(?m)^[ \t]*#define[ \t]+CONFIG_NO_SDRAM_ENABLE[ \t]*$",
        # A comment, not a fact the build reads: kept byte-for-byte because it
        # is already baked into every staged tree.
        "/* External DDR is enabled for AC7926A DevKit. */",
        content,
    )
    if count != 1:
        raise BuildError(
            f"Expected exactly one CONFIG_NO_SDRAM_ENABLE definition in "
            f"{ddr_config_file}, found {count}"
        )
    write_staged_text(ddr_config_file, content)


_TUYA_FLASH_PARTITIONS = ("KV_KEY", "KV_DATA", "UF", "RCD", "USER0")


def _flash_value(config_values, symbol: str) -> int:
    key = "CONFIG_JIELI_" + symbol
    raw = (config_values or {}).get(key)
    try:
        return int(str(raw), 0)
    except ValueError as exc:
        raise BuildError(f"Missing or invalid {key}: {raw!r}; re-run configure") from exc


def dual_bank_enabled(config_values) -> bool:
    return str((config_values or {}).get("CONFIG_JIELI_BOARD_DUAL_BANK", "")).strip() in ("y", "true", "True")


def flash_image_limit(config_values) -> int:
    """Upper bound before vendor packaging, not a guarantee of physical fit."""
    base = _flash_value(config_values, "TUYAOPEN_BASE")
    banks = 2 if dual_bank_enabled(config_values) else 1
    vm = _flash_value(config_values, "VM_KIB")
    if vm != 32 and not (vm == 40 and banks == 2 and config_values.get("CONFIG_CHIP_CHOICE") == "wl83"):
        raise BuildError(f"Unsupported CONFIG_JIELI_VM_KIB={vm} for this chip or bank layout")
    available = base - vm * 1024
    if banks == 2 and config_values.get("CONFIG_CHIP_CHOICE") == "wl83":
        available -= 0x20000  # Two vendor boot areas before bank A.
    if available < banks * 0x1000 or base % 0x1000:
        raise BuildError("CONFIG_JIELI_TUYAOPEN_BASE must be 4 KiB aligned and leave application space after VM")
    return available // banks


def flash_layout(config_values, facts: BoardFacts) -> tuple[int, ...]:
    """Validate all evaluated partition boundaries before testing the staging cache."""
    flash = _flash_value(config_values, "BOARD_FLASH_MIB")
    if (flash, _flash_value(config_values, "BOARD_SDRAM_MIB")) != (facts.memory.flash_mib, facts.memory.sdram_mib):
        raise BuildError("Board memory differs from the evaluated config; re-run configure")
    flash_image_limit(config_values)
    base = _flash_value(config_values, "TUYAOPEN_BASE")
    sizes = []
    for partition in _TUYA_FLASH_PARTITIONS:
        symbol = f"{partition}_SIZE"
        size = _flash_value(config_values, symbol)
        if size <= 0 or size % 0x1000:
            raise BuildError(f"CONFIG_JIELI_{symbol} must be positive and 4 KiB aligned")
        sizes.append(size)

    # Both vendor rules allocate AUTO BTIF and USER, one sector each.
    if base + sum(sizes) + 0x2000 > flash * 1024 * 1024:
        raise BuildError(f"TuyaOpen partitions plus BTIF/USER exceed {flash} MiB flash on {facts.board}")
    return (base, *sizes)


def configure_flash_reserved_area(rule_file: Path, layout: tuple[int, ...], vm_kib: int = 32) -> None:
    """Use the exact layout that participated in the staging key."""
    if not rule_file.is_file():
        raise BuildError(f"Vendor flash rule not found: {rule_file}")
    start, *sizes = layout
    length = sum(sizes)

    block = (
        "// TUYAOPEN_RESERVED_AREA_BEGIN\n"
        f"TUYAOPEN_ADR=0x{start:06X}; [TuyaOpen KV/UF/RCD/USER0]\n"
        f"TUYAOPEN_LEN=0x{length:06X};\n"
        "TUYAOPEN_OPT=1;\n"
        "// TUYAOPEN_RESERVED_AREA_END\n"
    )
    content = rule_file.read_text(encoding="utf-8")
    if vm_kib not in (32, 40):
        raise BuildError(f"Unsupported VM size: {vm_kib}")
    if content.count("VM_LEN=") != 1:
        raise BuildError(f"Ambiguous or missing VM_LEN in {rule_file}")
    expected = f"VM_LEN={vm_kib}K;"
    if expected not in content:
        previous = "VM_LEN=32K;" if vm_kib == 40 else "VM_LEN=40K;"
        content = _replace_once(content, rule_file, previous, expected)
    anchor = "BTIF_ADR=AUTO;"
    begin = "// TUYAOPEN_RESERVED_AREA_BEGIN"
    end = "// TUYAOPEN_RESERVED_AREA_END"
    if begin in content or end in content:
        if content.count(begin) != 1 or content.count(end) != 1 or content.index(begin) >= content.index(end):
            raise BuildError(f"Invalid TuyaOpen reserved area markers in {rule_file}")
        content = content[:content.index(begin)] + content[content.index(end) + len(end):].lstrip("\n")
    if "TUYAOPEN_" in content:
        raise BuildError(f"Unexpected TuyaOpen flash settings in {rule_file}")
    content = _replace_once(content, rule_file, anchor, block + "\n" + anchor)
    write_staged_text(rule_file, content)


def _replace_once(content: str, path: Path, anchor: str, replacement: str) -> str:
    count = content.count(anchor)
    if count != 1:
        raise BuildError(f"{path}: expected one {anchor.splitlines()[0]!r}, found {count}")
    return content.replace(anchor, replacement, 1)


def configure_board_startup(board_file: Path, audio_config: Optional[Path], chip: str, uart2_enabled: bool) -> None:
    """Patch only the known demo_hello startup anchors, after SDK identity checks."""
    text = board_file.read_text(encoding="utf-8")
    include = '#include "jieli_board_init.h"'
    table = "REGISTER_DEVICES(device_table) = {"
    registration = '\n#include "jieli_devices.inc"'
    if include not in text:
        if text.count("adc_init();") != int(chip == "wl83"):
            raise BuildError(f"{board_file}: unexpected ADC initialization")
        if chip == "wl82":
            if uart2_enabled:
                # WL82 registers the debug UART even when UART2 is assigned to TKL.
                row = '\t{"uart2", &uart_dev_ops, (void *)&uart2_data },\n'
                text = _replace_once(text, board_file, row, "")
            text = _replace_once(text, board_file, "\tboard_power_init();",
                                 "    adc_init();\n    board_power_init();\n    jieli_board_startup();")
        elif chip == "wl83":
            # The vendor ADC queue is needed even with ADKEY and RTC disabled.
            guard = "#if TCFG_ADKEY_ENABLE || TCFG_RTC_ENABLE\n    adc_init();\n#endif"
            text = _replace_once(text, board_file, guard, "    jieli_board_startup();\n    adc_init();")
        else:
            raise BuildError(f"Unsupported board startup profile: {chip}")
        text = _replace_once(text, board_file, table, include + "\n" + table + registration)
        text = _replace_once(text, board_file, "devices_init();", "jieli_devices_init();")
        write_staged_text(board_file, text)
    elif any(text.count(token) != 1 for token in (include, registration, "jieli_devices_init();", "jieli_board_startup();", "adc_init();")):
        raise BuildError(f"{board_file}: inconsistent TuyaOpen startup hooks")
    if audio_config is not None:
        write_staged_bytes(board_file.with_name("tuya_board_audio_config.h"), audio_config.read_bytes())


# The vendor SDK already implements the download-mode entry point: msd_upgrade.c
# defines go_mask_usb_updata(), and user_setup.c calls it from the private
# GET_STATUS wValue=0xfc/wIndex=0xfe handler. Both are gated only by
# TCFG_USB_SLAVE_ENABLE, so keeping the USB device stack serviced at runtime is
# what makes the host tool able to command download mode without the UPDATE key.
USB_DOWNLOAD_MARKER = "/* TuyaOpen Jieli runtime USB download-mode configuration. */"


def _insert_before_final_endif(
    config_file: Path, block: str, marker: str = USB_DOWNLOAD_MARKER
) -> None:
    """Insert a configuration block inside a header's include guard.

    Idempotent per marker: a header already carrying that block is left alone,
    so the independent injectors do not overwrite each other.
    """
    if not config_file.is_file():
        raise BuildError(f"Jieli config not found: {config_file}")
    content = config_file.read_text(encoding="utf-8")
    if marker in content:
        return
    insert_at = content.rfind("#endif")
    if insert_at < 0:
        raise BuildError(f"Jieli config has no final #endif: {config_file}")
    write_staged_text(config_file, content[:insert_at] + block + content[insert_at:])


# ---------------------------------------------------------------------------
# Low power
# ---------------------------------------------------------------------------

# The sleep sources AC791 may use, from asm/power_interface.h. The set is the
# vendor's own: apps/demo/demo_ble/include/app_config.h:24 and
# apps/demo/demo_edr/include/app_config.h:47 ship exactly these four behind
# CONFIG_LOW_POWER_ENABLE, and demo_ble registers no power callbacks, so the
# mask is known to stand on its own. The commented-out value beside the demo
# profile's zero names the same sources minus SYS_SLEEP_BY_IDLE.
WL82_LOWPOWER_SEL = "SYS_SLEEP_EN|SYS_SLEEP_BY_IDLE|RF_SLEEP_EN|RF_FORCE_SYS_SLEEP_EN"

# A sleep mask on its own does not put the station into power save: the shared
# apps/common/net/wifi_conf.c picks the STA's 802.11 power mode from its own
# macros, and with neither set it writes "PSMode=CAM" into the WLAN config it
# hands the driver (wifi_conf.c:519-525 and :561-567). CAM is continuous awake.
#
# CONFIG_LOW_POWER_ENABLE is the switch the vendor uses for exactly this
# combination. The AC791 power measurement that produced the reference figures
# builds P1_LEGACY/P1_FAST as "mask 30 + CONFIG_LOW_POWER_ENABLE" (see
# ac791_wifi_power_test, docs/AC791_烧录与iperf测试.md and its demo_wifi
# app_config.h), and both modes are used there: CONFIG_LOW_POWER_ENABLE ->
# WL_STA_SLEEP 2 -> Fast_PSP, CONFIG_WIFI_IDLE_RESUME_BASEBAND_ENABLE ->
# WL_STA_SLEEP 1 -> Legacy_PSP.
#
# Fast PSP is the mode this platform selects, because it is the low-power
# probe's own P1_FAST arm and the more aggressive of the two. The macro's
# other consumers in the staged tree are inert here:
#   apps/common/net/config_network.c:97,170 holds the RF awake across
#     provisioning - the correct behaviour, since the driver would otherwise
#     doze during netcfg;
#   apps/common/audio_music/audio_config.c:30 only changes a mix buffer size
#     inside CONFIG_AUDIO_MIX_ENABLE, which nothing in this build defines.
WL82_STA_PS_MACRO = "CONFIG_LOW_POWER_ENABLE"
# The STA power mode this configuration must compile to. wifi_conf.c derives it
# as CONFIG_LOW_POWER_ENABLE -> 2, CONFIG_WIFI_IDLE_RESUME_BASEBAND_ENABLE -> 1,
# else 0, and prints it as a PSMode= line.
WL82_STA_PS_VALUE = 2  # Fast_PSP

# AC792's equivalent, from lowpower_config_t in asm/power/power_api.h. Only the
# plain sleep level is used: DEEP_SLEEP_EN powers the chip down and reboots on
# wake, which is a different thing from anything TuyaOpen's power manager asks
# for on this platform.
#
# It is written as the literal 1 rather than the enum name SLEEP_EN, and that
# is load-bearing. The SDK compares this macro inside #if
# (apps/common/net/wifi_conf.c:55 and :570, audio/log_config/lib_media_config.c
# :57), where an identifier that is not a macro expands to 0 - so with the enum
# name both sides of "TCFG_LOWPOWER_FUNCTION != LOWPOWER_CLOSE" read as 0 and
# the low-power branches stay compiled out. A literal is the only spelling that
# reaches both the struct initialiser and the preprocessor. The same reason
# applies in reverse to the stock LOWPOWER_CLOSE, which is why
# config_wifi_lowpower_enable is 0 in every shipped AC792 board.
#
# That comparison is also what selects the STA power mode here
# (wifi_conf.c:565-575): the same evaluation yields WL_STA_SLEEP 1, i.e.
# PSMode=Legacy_PSP. Without the literal the station would stay in CAM there
# too, and the wifi_psmode_* listen-policy calls in the TKL would switch the
# policy of a radio that never entered power save.
WL83_LOWPOWER_FUNCTION = "1 /* SLEEP_EN */"
# wl83 derives the STA mode from the same macro, through an integer only, so
# the expected value is asserted rather than named a second time.
WL83_STA_PS_VALUE = 1  # Legacy_PSP


def _redefine_macro(config_file: Path, name: str, value: str) -> None:
    """Rewrite an existing ``#define <name> ...`` in a staged header.

    The low-power macros are already defined by the vendor profile, so this
    replaces the definition instead of appending a second one: a later #define
    would warn on redefinition and leave the earlier value in force for every
    line above it. A missing macro is a hard error - it means the vendor
    profile moved, and a silent no-op here would ship a build that claims to
    have low power and does not.
    """
    if not config_file.is_file():
        raise BuildError(f"Jieli config not found: {config_file}")
    content = config_file.read_text(encoding="utf-8")
    pattern = re.compile(rf"^#define\s+{re.escape(name)}\s+.*$", re.MULTILINE)
    updated, count = pattern.subn(f"#define {name} {value}", content, count=1)
    if count == 0:
        raise BuildError(f"Jieli config has no #define {name}: {config_file}")
    write_staged_text(config_file, updated)


def _define_macro(config_file: Path, name: str, value: str | None = None) -> None:
    """Append ``#define <name>`` before the final ``#endif`` of a staged header.

    Used for switches the vendor profile does not define at all. Idempotent:
    a header that already carries the define is left alone. ``value`` is for
    switches the vendor tests with ``#if``: a bare ``#define X`` makes that
    expression invalid ("expected value in expression").
    """
    line = f"#define {name}" if value is None else f"#define {name} {value}"
    _insert_before_final_endif(config_file, line + "\n", marker=f"#define {name}")


# The vendor file that decides the station's power mode. Both SDKs put the same
# three-way choice in their copy of apps/common/net/wifi_conf.c, which this
# platform stages and compiles as part of the Wi-Fi feature.
_WIFI_CONF_RELATIVE = "apps/common/net/wifi_conf.c"


def _ps_mode_decision_block(wifi_conf: Path) -> str:
    """Cut the vendor's PSMode selection out of wifi_conf.c.

    The decision is a group of #if/#elif/#else branches that end in the value
    of ``PSMode=``. Reproducing the branches here would be a second copy of
    vendor logic that diverges the moment the SDK changes, so the block is
    located by its surrounding markers and returned verbatim. A missing marker
    is an error: it means the vendor moved the decision and the check must be
    re-pointed rather than silently passing on nothing.
    """
    if not wifi_conf.is_file():
        raise BuildError(f"Jieli Wi-Fi config not found: {wifi_conf}")
    text = wifi_conf.read_text(encoding="utf-8", errors="replace")

    marker = text.find("PSMode=")
    if marker < 0:
        raise BuildError(f"{wifi_conf} has no PSMode selection to check")

    # The vendor splits the decision over two sibling blocks: one defines
    # WL_STA_SLEEP from the mode switches, the next turns WL_STA_SLEEP into the
    # PSMode= string. Both are needed - the second alone would report CAM for
    # every configuration because WL_STA_SLEEP would be undefined.
    markers = ("#define WL_STA_SLEEP", "PSMode=")
    spans = []
    for marker in markers:
        offset = text.find(marker)
        if offset < 0:
            raise BuildError(f"{wifi_conf} has no {marker!r} selection to check")
        span = _enclosing_directive_span(text, offset)
        if span is None:
            raise BuildError(f"{wifi_conf}: {marker!r} is not guarded by an #if")
        spans.append(span)

    start = min(begin for begin, _ in spans)
    end = max(finish for _, finish in spans)
    return text[start:end]


def _enclosing_directive_span(text: str, offset: int) -> Optional[tuple[int, int]]:
    """Return the outermost #if..#endif span that contains ``offset``."""
    chosen = None
    start = text.find("#if")
    while start >= 0:
        end = _directive_block_end(text, start)
        if start < offset < end:
            chosen = (start, end)
        start = text.find("#if", start + 1)
    return chosen


def _directive_block_end(text: str, start: int) -> int:
    """Return the offset just past the #endif that closes the #if at ``start``."""
    depth = 0
    end = start
    for line in text[start:].splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith("#if"):
            depth += 1
        elif stripped.startswith("#endif"):
            depth -= 1
            if depth == 0:
                return end + len(line)
        end += len(line)
    raise BuildError("the PSMode= selection in wifi_conf.c is not closed")


def _check_ps_mode(
    config_file: Path,
    wifi_conf: Path,
    expected: int,
    compiler: Optional[str] = None,
    sdk_root: Optional[Path] = None,
) -> None:
    """Assert the STA power mode the staged profile actually compiles to.

    The expected value is checked on preprocessor output, not on the text this
    code just wrote: the staged profile is scanned first, then the vendor's own
    PSMode branches are run against it. A macro that cannot reach the #if (the
    AC792 enum case, where the comparison reads as 0 on both sides) fails here
    instead of silently shipping CAM, and a future SDK that adds a fourth
    branch is caught rather than assumed compatible.

    ``config_file`` is the vendor profile the macros are defined in - the wl82
    app_config.h or the wl83 board header - and it is deliberately scanned on
    its own: the decision depends only on the macros it defines, so the check
    stays valid even if the rest of the SDK include path changes.

    ``expected`` is 0 (CAM), 1 (Legacy_PSP) or 2 (Fast_PSP).
    """
    mode_names = {0: "CAM", 1: "Legacy_PSP", 2: "Fast_PSP"}
    if expected not in mode_names:
        raise BuildError(f"unsupported expected STA power mode {expected}")

    # The staged header is not self-contained, and the check has to reproduce
    # the chain the real build uses or it evaluates a different program:
    # board_demo.h is wrapped in #ifdef CONFIG_BOARD_DEMO, which board_config.h
    # defines *before* including it. Including board_config.h instead of the
    # header is what the real app_config.h does. Without it every macro in
    # board_demo.h stays unexpanded and the comparison reads as "CAM".
    include = config_file
    if config_file.name == "board_demo.h":
        chain = config_file.parent / "board_config.h"
        if chain.is_file():
            include = chain

    source = f'#include "{include.as_posix()}"\n'
    # The wl83 comparison names an enum constant, and an unknown identifier in
    # #if is 0; wifi_conf.c includes the header that declares it, so the check
    # includes the same one.
    if sdk_root is not None:
        power_api = sdk_root / "include_lib/driver/cpu/wl83/asm/power/power_api.h"
        if power_api.is_file():
            source += f'#include "{power_api.as_posix()}"\n'
    source += _ps_mode_decision_block(wifi_conf)
    compiler = compiler or os.environ.get("CC") or "clang"

    try:
        result = subprocess.run(
            [compiler, "-E", "-P", "-x", "c", "-"],
            input=source,
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as error:
        raise BuildError(f"cannot run {compiler} to check the STA power mode: {error}")

    if result.returncode != 0:
        raise BuildError(
            f"cannot check the STA power mode of {config_file}: "
            f"{(result.stderr or result.stdout).strip()}"
        )

    # Exactly one literal survives the preprocessor; whichever it is, that is
    # the PSMode the driver will be configured with.
    found = re.findall(r"PSMode=([A-Za-z_]+)", result.stdout)
    if len(set(found)) != 1:
        raise BuildError(
            f"{config_file} does not compile the station to a single power mode: {found}"
        )

    got_name = found[0]
    want_name = mode_names[expected]
    if got_name != want_name:
        raise BuildError(
            f"{config_file} compiles the station to PSMode={got_name}, but this "
            f"build must use {want_name}; the switch that selects it is not "
            f"reaching the #if in {_WIFI_CONF_RELATIVE}"
        )


def configure_lowpower(
    chip_name: str,
    app_config_file: Path,
    board_header: Path,
    wifi_conf: Optional[Path] = None,
    compiler: Optional[str] = None,
    sdk_root: Optional[Path] = None,
) -> None:
    """Open the chip's sleep path in the staged board profile.

    Only called for builds that ask for TuyaOpen's power manager, so a build
    without it keeps the vendor profile exactly as it ships. That is what makes
    "the power component is off" mean "the firmware behaves as it did before".

    Which file carries the macro is a chip-layout fact: the AC791 demo profile
    keeps its TCFG_LOWPOWER_* block in app_config.h, the AC792 one in the board
    header reached through app_config.h -> board_config.h -> board_demo.h.

    Opening the sleep mask is only half of it. Both chips pick the station's
    802.11 power mode from a separate compile-time switch in the shared
    wifi_conf.c, and neither demo profile sets it, so the station would stay in
    CAM: awake continuously, with the sleep mask applying only to moments the
    radio is idle anyway. Both are written here, and the result is read back
    out of the preprocessor.
    """
    if chip_name not in ("wl82", "wl83"):
        raise BuildError(f"no Jieli low-power profile for chip '{chip_name}'")
    if wifi_conf is None:
        raise BuildError("the staged wifi_conf.c is required to check the STA power mode")

    if chip_name == "wl82":
        _redefine_macro(app_config_file, "TCFG_LOWPOWER_LOWPOWER_SEL", WL82_LOWPOWER_SEL)
        _define_macro(app_config_file, WL82_STA_PS_MACRO)
        _check_ps_mode(
            app_config_file, wifi_conf, WL82_STA_PS_VALUE, compiler, sdk_root
        )
    elif chip_name == "wl83":
        _redefine_macro(board_header, "TCFG_LOWPOWER_FUNCTION", WL83_LOWPOWER_FUNCTION)
        _check_ps_mode(board_header, wifi_conf, WL83_STA_PS_VALUE, compiler, sdk_root)
    else:
        raise BuildError(f"no Jieli low-power profile for chip '{chip_name}'")


def _usb_class_block(usb_cdc_log: bool) -> str:
    """The USB class list, decided here rather than by the C preprocessor.

    The vendor make never sees a TuyaOpen ``-D``, so a ``#if defined(CONFIG_*)``
    in the generated header is always false: it silently left the CDC class out
    and cdc.c compiled to an empty object, which then failed to link against the
    log output. The switch is a Kconfig value the caller already has, so the
    class list is written literally. ``usb_common_def.h`` derives
    TCFG_USB_SLAVE_CDC_ENABLE from MASSSTORAGE_CLASS/CDC_CLASS, so that macro
    must not be set here as well.
    """
    classes = "MASSSTORAGE_CLASS | CDC_CLASS" if usb_cdc_log else "MASSSTORAGE_CLASS"
    return f"#define USB_DEVICE_CLASS_CONFIG             ({classes})\n"


def configure_dual_bank_app_config(app_config_file: Path, config_values) -> None:
    """Turn on the vendor's dual-bank OTA engine when the board asks for it.

    ``lib_update_config.c`` maps CONFIG_DOUBLE_BANK_ENABLE onto
    ``support_dual_bank_update_en``, which is what ota_impl.h's
    dual_bank_passive_update_* path and the uboot bank switch key off.
    """
    if not dual_bank_enabled(config_values):
        return
    # The vendor profile defines both together: a dual-bank image needs the
    # duplicated uboot, or the boot side cannot switch between banks. Both are
    # tested with `#if`, so they must carry a value rather than be bare.
    _define_macro(app_config_file, "CONFIG_DOUBLE_BANK_ENABLE", "1")
    _define_macro(app_config_file, "CONFIG_SUPPORT_DOUBLE_UBOOT", "1")


def configure_usb_download_app_config(app_config_file: Path, usb_cdc_log: bool = False) -> None:
    """Enable the AC79 USB slave/MSD stack that serves download-mode requests.

    MASSSTORAGE_CLASS is what pulls in msd.c/msd_upgrade.c and enables the SCSI
    trigger; the control-endpoint GET_STATUS handshake works with any slave
    class. USB_PC_NO_APP_MODE=2 starts the stack straight from the OTG event
    handler, because the Tuya image has no vendor PC app state machine.
    """
    block = (
        f"{USB_DOWNLOAD_MARKER}\n"
        "#define CONFIG_USB_ENABLE                   1\n"
        "#ifdef CONFIG_USB_ENABLE\n"
        "#define TCFG_PC_ENABLE                      1\n"
        "#define USB_PC_NO_APP_MODE                  2\n"
        "#define USB_MALLOC_ENABLE                   1\n"
        "#if defined(__has_include)\n"
        "#if __has_include(\"board_com_api.h\")\n"
        '#include "board_com_api.h"\n'
        "#endif\n"
        "#endif\n"
        + _usb_class_block(usb_cdc_log)
        + "#define TCFG_HOST_AUDIO_ENABLE              0\n"
        "#define TCFG_HOST_UVC_ENABLE                0\n"
        "#define TCFG_HID_HOST_ENABLE                0\n"
        "#define TCFG_UDISK_ENABLE                   0\n"
        '#include "usb_std_class_def.h"\n'
        '#include "usb_common_def.h"\n'
        "#endif\n\n"
    )
    _insert_before_final_endif(app_config_file, block)


def configure_usb_download_board_header(
    board_header: Path, facts: BoardFacts, usb_cdc_log: bool = False
) -> None:
    """Enable the AC792 USB slave/MSD stack in the staged board profile.

    board_demo.h is reached from the USB sources through
    app_config.h -> board_config.h -> board_demo.h. The device macro is the
    board's own: a host port (``TCFG_HUSB_DEVICE``) or a full-speed device port
    (``TCFG_FUSB_DEVICE``).
    """
    block = (
        f"{USB_DOWNLOAD_MARKER}\n"
        "#define TCFG_FUSB_DEVICE                    BIT(0)\n"
        "#define TCFG_HUSB_DEVICE                    BIT(1)\n"
        f"#define TCFG_USB_DEVICE                     {facts.usb_device}\n"
        "#define TCFG_PC_ENABLE                      1\n"
        "#define USB_PC_NO_APP_MODE                  2\n"
        "#define USB_MALLOC_ENABLE                   1\n"
        "#if defined(__has_include)\n"
        "#if __has_include(\"board_com_api.h\")\n"
        '#include "board_com_api.h"\n'
        "#endif\n"
        "#endif\n"
        + _usb_class_block(usb_cdc_log)
        + '#include "usb_std_class_def.h"\n'
        '#include "usb_common_def.h"\n\n'
    )
    _insert_before_final_endif(board_header, block)


# The vendor LCD driver has no compile-time default of its own: the panel is
# selected by the board profile, and the whole block sits behind CONFIG_UI_ENABLE
# in the vendor's own board headers. TuyaOpen's staged app is demo_hello, whose
# profile carries no LCD macro at all, so the selection has to be injected.
LCD_MARKER = "/* TuyaOpen Jieli MIPI-DSI panel configuration. */"


def configure_wl83_video(app_config: Path, board_header: Path, display: bool, camera: Optional[str]) -> None:
    """Set shared clocks once. LCD and capture have independent requirements."""
    if not display and camera is None:
        return
    lines = [LCD_MARKER, "#define CONFIG_VIDEO_ENABLE 1", "#define TCFG_VIDEO_CLK TCFG_SYS_CLK",
             "#define TCFG_GPU_CLK TCFG_SYS_CLK"]
    if display:
        lines.append("#define CONFIG_UI_ENABLE 1")
    block = [CAMERA_MARKER]
    if camera:
        if camera not in ("wl83_csi2", "wl83_dvp0"):
            raise BuildError(f"Invalid WL83 camera route: {camera}")
        dvp = camera == "wl83_dvp0"
        if dvp:
            lines.extend(("#define CONFIG_VIDEO_IMAGE_W 640", "#define CONFIG_VIDEO_IMAGE_H 480"))
        block += ["#define CONFIG_VIDEO0_ENABLE 1",
                 f"#define TCFG_VIDEO0_INTERFACE {0 if dvp else 2}",
                 f"#define JIELI_NATIVE_{'DVP0' if dvp else 'CSI2'} 1"]
    block.append('#include "jieli_media.h"')
    _insert_before_final_endif(board_header, "\n".join(block + [""]), CAMERA_MARKER)
    _insert_before_final_endif(app_config, "\n".join(lines + [""]), LCD_MARKER)


def configure_lcd_board_header(board_header: Path, facts: BoardFacts) -> None:
    """Select the board's MIPI-DSI panel in the staged vendor board profile.

    The panel macro, device name and reset/backlight pins are the board's facts.
    The values are stated explicitly rather than left to
    lcd_board_cfg_template.h: that header deliberately carries no block for the
    480x800 ST7701S panel (its own copy is commented out with the note that the
    board file states it directly), so including it here would leave every
    TCFG_LCD_* macro undefined. They match the vendor's demo_ui profile for this
    panel.

    TCFG_LCD_INPUT_FORMAT must agree with the LVGL colour depth the TuyaOpen side
    builds with; the vendor header notes the same requirement.
    """
    display = facts.display
    if display is None:
        raise BuildError(f"{facts.board} declares no display panel to configure")
    block = (
        f"{LCD_MARKER}\n"
        "#define TCFG_LCD_ENABLE                     1\n"
        "#define JIELI_NATIVE_LCD 1\n"
        "#define TCFG_LCD_INPUT_FORMAT               LCD_IN_RGB565\n"
        f'#define TCFG_LCD_DEVICE_NAME                "{display.device_name}"\n'
        "#define TCFG_LCD_BL_VALUE                   1\n"
        f"#define TCFG_LCD_RESET_IO                   {display.reset_pin}\n"
        f"#define TCFG_LCD_BL_IO                      {display.backlight_pin}\n"
        "#define TCFG_LCD_RS_IO                      -1\n"
        "#define TCFG_LCD_CS_IO                      -1\n"
        "#define TCFG_LCD_TE_ENABLE                  0\n"
        "#define TCFG_LCD_TE_IO                      -1\n"
        "#define TCFG_LCD_SPI_INTERFACE              NULL\n"
        # The dma2d/fb_component layer the panel path resolves into needs the
        # vendor's storage-root and frame-buffer-count macros. demo_ui defines
        # them under `#if TCFG_LCD_ENABLE`; the same four are taken here, minus
        # its USE_LVGL_V9_UI_DEMO, which would pull the SDK's own LVGL in.
        #
        # FB_LCD_BUF_NUM is 0 in the vendor profile, not the 2 the fb_lcd.c
        # error message suggests: the message fires when the macro is absent,
        # and 0 is the value the vendor actually builds with.
        '#define CONFIG_STORAGE_PATH                 "storage/sdx"\n'
        '#define SDX_DEV                             "sdx"\n'
        '#define CONFIG_ROOT_PATH                    CONFIG_STORAGE_PATH"/C/"\n'
        "#define LV_DISP_UI_FB_NUM                   2\n"
        "#define FB_LCD_BUF_NUM                      0\n"
        "#undef TCFG_SYS_CLK\n"
        "#define TCFG_SYS_CLK                        320000000\n"
        "#undef TCFG_SFCTZ_CLK\n"
        "#define TCFG_SFCTZ_CLK                      96000000\n\n"
    )
    _insert_before_final_endif(board_header, block, LCD_MARKER)


CAMERA_MARKER = "/* TuyaOpen Jieli camera configuration. */"


def camera_path(config_values) -> Optional[str]:
    """Return "dvp", "spi", "wl83_csi2", "wl83_dvp0" or None from the evaluated board config."""
    values = config_values or {}
    routes = {"CONFIG_ENABLE_BOARD_CAMERA_CSI2": "wl83_csi2", "CONFIG_ENABLE_BOARD_CAMERA_DVP0": "wl83_dvp0",
              "CONFIG_JIELI_BOARD_CAMERA_DVP": "dvp", "CONFIG_JIELI_BOARD_CAMERA_SPI": "spi"}
    selected = [route for key, route in routes.items() if str(values.get(key, "")).strip() in ("y", "true", "True")]
    if len(selected) > 1:
        raise BuildError(f"Conflicting camera interfaces: {selected}")
    return selected[0] if selected else None


def configure_wl82_camera(app_config_file: Path, path: str, config_values) -> None:
    """Apply the WL82 capture mode. The board owns its wiring."""
    if path not in ("dvp", "spi"):
        raise BuildError(f"Invalid WL82 camera route: {path}")
    values = config_values or {}
    required = ["CAMERA_WIDTH", "CAMERA_HEIGHT", "CAMERA_FPS"]
    if path == "spi":
        required.extend(("IIC1_SCL_PIN", "IIC1_SDA_PIN"))
    for key in required:
        if not str(values.get("CONFIG_JIELI_BOARD_" + key, "")).isdigit():
            raise BuildError(f"Missing or invalid CONFIG_JIELI_BOARD_{key}")
    width = int(values["CONFIG_JIELI_BOARD_CAMERA_WIDTH"])
    height = int(values["CONFIG_JIELI_BOARD_CAMERA_HEIGHT"])

    lines = [
        f"{CAMERA_MARKER}",
        f"#define JIELI_BOARD_CAMERA_{path.upper()} 1",
        "#define CONFIG_VIDEO_ENABLE                 1",
        f"#define CONFIG_VIDEO_IMAGE_W                {width}",
        f"#define CONFIG_VIDEO_IMAGE_H                {height}",
        '#include "jieli_media.h"',
        "#if JIELI_BOARD_CAMERA_HV_SYNC_SWAP",
        "#define CONFIG_CAMERA_H_V_EXCHANGE 1",
        "#endif",
    ]
    if path == "spi":
        lines.extend([
            "#define CONFIG_VIDEO1_ENABLE                1",
            f"#define CONFIG_VIDEO1_IMAGE_W               {width}",
            f"#define CONFIG_VIDEO1_IMAGE_H               {height}",
            "#define CONFIG_SPI_VIDEO_ENABLE             1",
            "#define CONFIG_SPI_VIDEO_USE_ISC1_RECV      0",
            "#define CONFIG_SPI_ONE_LINE_ENABLE          0",
            "#define TCFG_SPI_ATTR                       (SPI_MODE_SLAVE | SPI_SCLK_L_UPL_SMPH | SPI_UNIDIR_MODE)",
            "#define TCFG_VIDEO1_CAMERA_XCLOCK JIELI_CAMERA_XCLK",
            "#define TCFG_VIDEO1_CAMERA_RESET JIELI_CAMERA_RESET",
            "#define TCFG_VIDEO1_CAMERA_PWDN -1",
            f"#define TCFG_IIC1_CLK {int(values['CONFIG_JIELI_BOARD_IIC1_SCL_PIN'])}",
            f"#define TCFG_IIC1_DAT {int(values['CONFIG_JIELI_BOARD_IIC1_SDA_PIN'])}",
        ])
    lines.append("")
    _insert_before_final_endif(app_config_file, "\n".join(lines), CAMERA_MARKER)
