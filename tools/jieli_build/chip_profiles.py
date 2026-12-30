"""Per-chip SDK profiles and target resolution."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping, Optional

from .errors import BuildError

PLATFORM_ROOT = Path(__file__).resolve().parents[2]

class JielichipConfig:
    """Per-chip layout of a vendor SDK checkout plus the build entry points."""

    def __init__(
        self,
        name: str,
        cpu: str,
        sdk_dir: str,
        sdk_source_relative: Path,
        board_build_relative: Path,
        elf_relative: Path,
        tools_relative: Path,
        raw_app_sections: tuple[str, ...],
    ):
        self.name = name
        self.cpu = cpu
        self.sdk_dir = sdk_dir
        self.sdk_source_relative = sdk_source_relative
        self.board_build_relative = board_build_relative
        self.elf_relative = elf_relative
        self.tools_relative = tools_relative
        self.raw_app_sections = raw_app_sections

JIELI_CHIPS = {
    "wl82": JielichipConfig(
        name="wl82",
        cpu="wl82",
        sdk_dir="chip/wl82/AC79_AIoT_SDK",
        sdk_source_relative=Path("."),
        board_build_relative=Path("apps/demo/demo_hello/board/wl82"),
        elf_relative=Path("cpu/wl82/tools/sdk.elf"),
        tools_relative=Path("cpu/wl82/tools"),
        raw_app_sections=(".text", ".data", ".dynamic_data", ".ram0_data", ".cache_ram_data"),
    ),
    "wl83": JielichipConfig(
        name="wl83",
        cpu="wl83",
        sdk_dir="chip/wl83/AC792_SDK",
        sdk_source_relative=Path("sdk"),
        board_build_relative=Path("apps/demo/demo_hello/board/wl83"),
        elf_relative=Path("cpu/wl83/tools/sdk.elf"),
        tools_relative=Path("cpu/wl83/tools"),
        # Match AC792 SDK's Windows download.c section concatenation order.
        raw_app_sections=(".text", ".data", ".dcache_ram_data", ".video_ram_data", ".ram0_data"),
    ),
}

def resolve_chip(environ: Optional[Mapping[str, str]] = None, chip_name: Optional[str] = None):
    env = os.environ if environ is None else environ
    name = chip_name if chip_name is not None else env.get("JIELI_CHIP", "wl82")
    name = name.strip()
    chip = JIELI_CHIPS.get(name)
    if chip is None:
        raise BuildError(f"unknown JIELI_CHIP '{name}'; expected one of {sorted(JIELI_CHIPS)}")
    return chip

def resolve_sdk_root(
    environ: Optional[Mapping[str, str]] = None,
    module_root: Path = PLATFORM_ROOT,
    chip_name: Optional[str] = None,
) -> Path:
    env = os.environ if environ is None else environ
    chip = resolve_chip(env, chip_name)
    configured = env.get("JIELI_SDK_ROOT", "").strip()
    # Resolve relative overrides against the platform, independent of the caller's cwd.
    root = (module_root / (Path(configured).expanduser() if configured else chip.sdk_dir)).resolve()
    probe = root / chip.sdk_source_relative / chip.board_build_relative / "Makefile"
    if not probe.is_file():
        raise BuildError(
            f"Missing {chip.name} SDK: {probe}. Set JIELI_SDK_ROOT to the SDK checkout "
            f"or install the SDK under {module_root / chip.sdk_dir}."
        )
    return root


if __name__ == "__main__":
    # CMake needs the source tree. The public override always names the checkout.
    try:
        profile = resolve_chip(chip_name=sys.argv[1])
        checkout = resolve_sdk_root(chip_name=profile.name)
        print((checkout / profile.sdk_source_relative).as_posix())
    except BuildError as exc:
        sys.exit(str(exc))
