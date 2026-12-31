"""TuyaOpen inputs for the unmodified JieLi demo_hello build rules."""

import hashlib
from pathlib import Path

from .errors import BuildError
from .feature_map import (
    FEATURES, SDK_SOURCE_PREFIX, chip_feature_includes, feature_defines,
    feature_sources, link_libraries,
)


# The vendor expands c_OBJS immediately. Freeze just the product C inputs,
# not the demo tests, flags, assembly, C++ lists or any of the build rules.
# Check the supported SDK revisions before using these lists.
SDK_INPUTS = {
    "wl82": {
        "Makefile": "f9caaa3d2f09e1f0731171901e66d196ac104ce6e536f183b66c9286bb253f03",
        "board.c": "5a1822df536eb9d521b517194185a662632c5fb992aa57af67aaea30515f60b4",
    },
    "wl83": {
        "Makefile": "dfda5e773338ab03f09124159bbff079b72690a13b4d05a5733d1d2e07ae95fa",
        "board.c": "2632662e9d059a83174f3de1e138ccc752746d7d967e193a654edd9c1767eeb1",
    },
}

BASE_SOURCES = {
    "wl82": (
        "apps/common/c++/cpp_run_init.c",
        "apps/common/config/log_config/lib_driver_config.c",
        "apps/common/config/log_config/lib_system_config.c",
        "apps/common/config/log_config/lib_update_config.c",
        "apps/common/config/user_cfg.c",
        "apps/common/debug/debug.c",
        "apps/common/debug/debug_user.c",
        "apps/common/system/init.c",
        "apps/common/system/system_reset_reason.c",
        "apps/common/system/version.c",
        "apps/common/update/update.c",
        "tuyaos/entry/jieli_app_entry.c",
        "apps/demo/demo_hello/board/wl82/board.c",
        "cpu/wl82/debug.c",
        "cpu/wl82/iic.c",
        "cpu/wl82/key/adc_api.c",
        "cpu/wl82/key/ctmu.c",
        "cpu/wl82/key/irflt.c",
        "cpu/wl82/key/plcnt.c",
        "cpu/wl82/key/rdec.c",
        "cpu/wl82/port_waked_up.c",
        "cpu/wl82/setup.c",
    ),
    "wl83": (
        "apps/common/c++/cpp_run_init.c",
        "apps/common/config/log_config/lib_driver_config.c",
        "apps/common/config/log_config/lib_power_config.c",
        "apps/common/config/log_config/lib_system_config.c",
        "apps/common/config/log_config/lib_update_config.c",
        "apps/common/config/user_cfg.c",
        "apps/common/debug/debug.c",
        "apps/common/debug/debug_user.c",
        "apps/common/iic/iic.c",
        "apps/common/iic/iic_api.c",
        "apps/common/iic/software_iic.c",
        "apps/common/key/adkey.c",
        "apps/common/key/adkey_rtcvdd.c",
        "apps/common/key/ctmu_touch_key.c",
        "apps/common/key/iokey.c",
        "apps/common/key/irkey.c",
        "apps/common/key/key_driver.c",
        "apps/common/key/matrix_keyboard.c",
        "apps/common/key/rdec_key.c",
        "apps/common/key/slidekey.c",
        "apps/common/key/tent600_key.c",
        "apps/common/key/touch_key.c",
        "apps/common/key/uart_key.c",
        "apps/common/system/init.c",
        "apps/common/system/init_expand.c",
        "apps/common/system/mem_mmu.c",
        "apps/common/system/perf_counter/example/main.c",
        "apps/common/system/perf_counter/perf_counter.c",
        "apps/common/system/version.c",
        "apps/common/update/update.c",
        "tuyaos/entry/jieli_app_entry.c",
        "apps/demo/demo_hello/board/wl83/board.c",
        "cpu/wl83/adc_api.c",
        "cpu/wl83/debug.c",
        "cpu/wl83/debug_exception.c",
        "cpu/wl83/setup.c",
    ),
}

USB_DEVICE_SOURCES = (
    "apps/common/usb/usb_config.c",
    "apps/common/usb/usb_epbuf_manager.c",
    "apps/common/usb/device/usb_device.c",
    "apps/common/usb/device/descriptor.c",
    "apps/common/usb/device/user_setup.c",
    "apps/common/usb/device/msd.c",
    "apps/common/usb/device/msd_upgrade.c",
    "apps/common/usb/device/task_pc.c",
    "apps/common/usb/device/cdc.c",
)

# Paths the vendor USB device stack expects on the include search path. The
# host/ entries are needed by usb_epbuf_manager.c even for a device-only build.
USB_INCLUDE_DIRS = (
    "apps/common",
    "apps/common/usb",
    "apps/common/usb/device",
    "apps/common/usb/host",
    "apps/common/usb/include",
    "apps/common/usb/include/host",
    "include_lib/driver/device/usb",
    "include_lib/driver/device/usb/device",
    "include_lib/driver/device/usb/host",
)


def verify_sdk_inputs(board_dir: Path, chip: str) -> None:
    for name, expected in SDK_INPUTS[chip].items():
        path = board_dir / name
        digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        if digest != expected:
            raise BuildError(f"Unsupported SDK input {path} ({digest}); review the {chip} source list and board hooks")


def _quote(path: Path) -> str:
    text = path.as_posix()
    return f'"{text}"' if " " in text else text


def render_makefile(*, chip, adapter_sources, features, camera, config_values,
                    tal_audio, kws_enabled, profile, dual_bank,
                    adapter_include, tuyaopen_root, header_dir, tuya_lib_dir, tuya_libs, platform_root):
    """Emit data and a single include. The original Makefile owns all recipes."""
    cpu = chip.cpu
    prefix = SDK_SOURCE_PREFIX
    sources = list(BASE_SOURCES[chip.name])
    sources.extend("tuyaos_adapter/" + src for src in adapter_sources)
    if chip.name == "wl82" and "src/driver/tkl_i2c.c" in adapter_sources:
        sources.extend(("apps/common/iic/iic.c", "apps/common/iic/software_iic.c"))
    sources.extend("tuya_utilities/src/tuya_" + name + ".c" for name in (
        "hashmap", "list", "mem_heap", "queue", "ringbuf", "smartpointer", "tools",
    ))
    sources.extend(USB_DEVICE_SOURCES)
    sources.append("tuyaos/entry/jieli_usb_download.c")
    # Tuya's DVP driver configures GC2145 before ISP probing.
    sources.extend(src for src in feature_sources(features, chip_name=chip.name)
                   if not (camera == "dvp" and src.endswith("camera/gc2145_dvp/gc2145.c")))
    if tal_audio:
        # The TAL archive is C++ under a C wrapper; this shim supplies the few
        # libc++/libc++abi platform symbols the vendor image does not define.
        sources.append(
            "tuyaos_adapter/src/port/tal_cxx_shim.c"
        )
        # The archive's default model is not the shipped wake word; this strong
        # definition replaces g_fsmn_v8_0515_avg_int8_model_data with the nhty
        # training run.
        sources.append(
            "tuyaos_adapter/src/port/tal_nhty_model.c"
        )

    if kws_enabled:
        # The vendor far-keyword KWS object calls jl_fft_N(), which lives in
        # apps/common/jl_math (not in an archive). jl_fft.c only compiles its
        # body when an audio/ASR macro is set, so the JLKWS demo builds these
        # three sources together with CONFIG_ASR_ALGORITHM=4.
        sources.extend([
            "apps/common/jl_math/jl_fft.c",
            "apps/common/jl_math/flfft_core_pi32v2.c",
            "apps/common/jl_math/jl_math.c",
        ])
    # Keep the legacy link order, including the audio profile's prepend order.
    sources.extend(reversed(profile.vendor_sources))
    if len(sources) != len(set(sources)):
        raise BuildError("Duplicate JieLi C source in the selected features")
    lines = [
        "# Generated by TuyaOpen. Run from the vendor board directory.",
        "override c_SRC_FILES := " + " ".join(prefix + src for src in sources),
        "include Makefile",
        "ifneq ($(filter all,$(MAKECMDGOALS)),)",
        "$(error Invoke pre_build and the ELF target explicitly)",
        "endif",
        ".DEFAULT_GOAL := pre_build",
    ]
    if chip.name == "wl82":
        lines.append("DEFINES := $(filter-out -DCONFIG_NO_SDRAM_ENABLE,$(DEFINES))")
    includes = ["tuyaos_adapter/include"]
    includes.extend(f"tuyaos_adapter/include/{p.name}" for p in sorted(adapter_include.iterdir()) if p.is_dir())
    includes.extend((
        "tuyaos_adapter/include/init/include", "tuyaos_adapter/include/utilities/include",
        "tuyaos_adapter/include/kws/libaudio_subsys", "apps/common/include", "apps/common/config/include",
        *USB_INCLUDE_DIRS,
    ))
    if "display" in features:
        includes.extend(path.format(cpu=cpu) for path in FEATURES["display"].includes)
    if "camera" in features:
        includes.extend(("apps/common/camera", *chip_feature_includes("camera", chip.name, cpu)))
    includes.extend(("include_lib/btstack", "include_lib/btstack/le", "include_lib/btctrler",
                     f"include_lib/btctrler/port/{cpu}"))
    paths = [prefix + path for path in includes]
    paths.extend(_quote(tuyaopen_root / subdir) for subdir in (
        "src/common/include", "tuyaopen-core/port/tuyaopen/interface",
    ))
    paths.extend(prefix + path for path in (
        "include_lib/driver/device", f"include_lib/driver/cpu/{cpu}", "include_lib/net/lwip_2_2_0",
        "include_lib/net/lwip_2_2_0/lwip/src/include",
        "include_lib/net/lwip_2_2_0/lwip/src/include/compat", "include_lib/net/lwip_2_2_0/lwip/port",
        "include_lib/system", "include_lib/system/generic", "include_lib/net", "include_lib/utils",
        "include_lib/utils/syscfg", "include_lib/utils/event", "include_lib", "include_lib/net",
    ))
    paths.append(_quote(header_dir))
    lines.append("INCLUDES += " + " ".join("-I" + path for path in paths))
    if profile.includes:
        lines.append("INCLUDES += $(filter-out $(INCLUDES)," + " ".join("-I" + prefix + p for p in profile.includes) + ")")
    defines = [f"JIELI_SELECTED_CHIP_{chip.name.upper()}=1"]
    if kws_enabled:
        defines.extend(("CONFIG_ASR_ALGORITHM=4", "JIELI_KWS_ENABLE=1"))
    if "src/driver/tkl_wifi.c" in adapter_sources:
        defines.append("CONFIG_ENABLE_WIFI=1")
    board_audio = config_values.get("CONFIG_ENABLE_AUDIO") == "y"
    if board_audio:
        defines.append("ENABLE_AUDIO=1")
    if dual_bank:
        defines.extend(("CONFIG_DOUBLE_BANK_ENABLE=1", "CONFIG_SUPPORT_DOUBLE_UBOOT=1"))
    defines.extend(feature_defines(features))
    if config_values.get("CONFIG_ENABLE_MEDIA") not in ("y", "n"):
        raise BuildError("CONFIG_ENABLE_MEDIA must be an evaluated Kconfig bool")
    if config_values["CONFIG_ENABLE_MEDIA"] == "y":
        defines.append("CONFIG_MEDIA_ENABLE")
    defines.extend(("CONFIG_AUDIO_ENABLE", "CONFIG_AUDIO_ONCHIP", *profile.defines))
    lines.append("DEFINES += " + " ".join("-D" + name for name in defines))
    lines.append("CFLAGS += -include stdbool.h -DBOOL_DEFINE_CONFLICT")
    if chip.name == "wl83" and board_audio:
        header = "-include " + prefix + "apps/demo/demo_hello/board/wl83/tuya_board_audio_config.h"
        lines.extend(f"{obj}: CFLAGS += {flags} {header}" for obj, flags in profile.per_file_flags)
        lines.append(f"objs/tuyaos_adapter/src/driver/tkl_audio.c.o: CFLAGS += {header}")
    else:
        lines.extend(f"{obj}: CFLAGS += {flags}" for obj, flags in profile.per_file_flags)
    archives = [tuya_lib_dir / lib for lib in tuya_libs]
    libraries = list(link_libraries(chip.name, features, kws_enabled=kws_enabled))
    group = [_quote(path) for path in archives]
    liba = f"{prefix}cpu/{cpu}/liba/"
    group.extend(liba + name for name in libraries)
    if tal_audio:
        group.extend((
            _quote(platform_root / "tuyaos/tuyaos_adapter/include/kws/libaudio_subsys/audio_subsys.a"),
            prefix + "include_lib/c++/libstdc++/libc++.a",
            prefix + "include_lib/c++/libstdc++/libc++abi.a",
        ))
    group.extend(liba + name for name in profile.link_libs if name not in libraries)
    lines.append("LFLAGS += -u wlc_main --start-group " + " ".join(group) + " --end-group")
    if tal_audio:
        lines.append("LFLAGS += -u _malloc_r -u _free_r -u _calloc_r -u _realloc_r --allow-multiple-definition")
    if chip.name == "wl82":
        # Prevent LTO selecting the vendor compiler runtime's broken sync_fetch_and_sub.o.
        lines.append("LFLAGS += " + " ".join(f"-u __sync_fetch_and_sub_{n}" for n in (1, 2, 4, 8)))
    lines.append("$(OUT_ELF): " + " ".join(path.as_posix().replace(" ", r"\ ") for path in archives))
    return "\n".join(lines) + "\n"
