"""TuyaOpen flash bridge for Jieli AC79x boards.

On Windows, use the downloader shipped with the local AC79 SDK by default.
JIELI_FLASH_CMD remains available for board-specific uploader overrides.
The default uploader requires a configured chip and the image's own staged
SDK. A custom command owns its own preflight and packaging.
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
import errno
import json
import time
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


MODULE_ROOT = Path(__file__).resolve().parent

# tos.py loads this file by path and already owns the top-level tools package.
sys.path.insert(0, str(MODULE_ROOT / "tools"))
try:
    from jieli_build.chip_profiles import JIELI_CHIPS
    from jieli_build.errors import BuildError
    from jieli_build.staging_fs import STAGING_STATE_VERSION, require_local
finally:
    sys.path.pop(0)


def _safe_resolve(path: Path) -> Path:
    """Resolve path safely across platforms without failing on mocked OS names."""
    try:
        return path.resolve()
    except (Exception,):
        return path


class StagingLookupError(RuntimeError):
    """The image's build directory could not be identified unambiguously.

    Raised rather than guessed: pairing an image with another build's
    isd_config.ini / uboot.boot / cfg_tool.bin produces a mismatched flash
    layout, and a refused flash is the better failure.
    """


# Windows downloader boot address and reboot delay.
_FLASH_CHIPS = {
    "wl82": ("0x1c02000", "500"),
    "wl83": ("0x103000", "50"),
}


def _staged_tools_path(chip_name: str) -> Path:
    chip = JIELI_CHIPS[chip_name]
    return Path("build") / chip.sdk_source_relative / chip.tools_relative


def _staging_tools_dir(image: Path, chip_name: str) -> Path | None:
    """Locate the vendor build's generated tools dir for this image.

    isd_config.ini, uboot.boot and cfg_tool.bin are *produced by the vendor
    build* into the app's staging tree (the Makefile preprocesses
    cpu/<chip>/tools/isd_config_rule.c). They are not shipped in the SDK source
    tree, so pointing the downloader at the SDK checkout can never satisfy it -
    which is why flashing used to fail with "downloader is unavailable" even
    though isd_download.exe was right there.

    The staging tree mirrors the chip profile's checkout layout.
    """
    if chip_name not in JIELI_CHIPS:
        return None
    tools_subdir = _staged_tools_path(chip_name)

    def tools_for(staging: Path) -> Path | None:
        tools = staging / tools_subdir
        return tools if (tools / "isd_config.ini").is_file() else None

    resolved = _safe_resolve(image)

    # Bind the staging tree to the build directory this image came from: a build
    # writes <build dir>/bin/<image> and <build dir>/jieli-staging. Searching
    # for "*/jieli-staging" instead picks the default .build even when the image
    # belongs to a custom -B directory, which pairs that firmware with the other
    # build's isd_config.ini, uboot.boot and cfg_tool.bin - and a mismatched
    # flash layout is worse than a refused one.
    try:
        if resolved.parent.name == "bin":
            tools = tools_for(resolved.parent.parent / "jieli-staging")
            if tools is not None:
                return tools

        found: list[Path] = []
        for parent in resolved.parents:
            candidates = [parent / ".build" / "jieli-staging"]
            # A build configured with its own binary directory puts the staging tree
            # beside that directory instead of under .build.
            candidates += [sibling / "jieli-staging" for sibling in parent.glob("*")]
            for staging in candidates:
                tools = tools_for(staging)
                if tools is not None and tools not in found:
                    found.append(tools)
            if found:
                break
        if len(found) > 1:
            raise StagingLookupError(
                f"cannot tell which build {image} came from: {len(found)} staging "
                "trees are valid (" + ", ".join(str(path) for path in found) + "); "
                "flash the copy under its own <build dir>/bin/ instead"
            )
        return found[0] if found else None
    except StagingLookupError:
        raise
    except Exception:
        return None


def _split_command(command_text: str) -> list[str]:
    """Split a configured uploader command without corrupting Windows paths."""
    if os.name != "nt":
        return shlex.split(command_text)

    # POSIX mode treats backslashes in ``C:\\path`` as escape characters.  The
    # non-POSIX mode preserves them; remove only the quote characters that were
    # used to keep paths containing spaces together.
    tokens = shlex.split(command_text, posix=False)
    return [
        token[1:-1]
        if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"')
        else token
        for token in tokens
    ]


def _dual_bank_enabled(config: Path) -> bool:
    """Whether the staged vendor map asks for the dual-bank (A/B) layout.

    The downloader only emits the OTA package (``db_update_files_data.bin``)
    when ``-update_files`` is passed, and that package is what the cloud needs,
    so the flag follows the map rather than a second switch.
    """
    try:
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(
        line.strip().startswith("BR22_TWS_DB=YES") for line in text.splitlines()
    )


# Frozen wire ABI, independent of future Kconfig defaults. Tested against jieli_ota_layout.h.
_WL83_LEGACY = (8, 32, 0x700000, 0x1000, 0x10000, 0x80000, 0x30000, 0x10000)


def _check_layout(tools: Path, config=None, *, ug_size=None) -> bytes:
    """Check staged facts independently of the downloader's bank switch."""
    chip = tools.parent.name
    if chip not in _FLASH_CHIPS:
        raise ValueError("unknown staged chip")
    relative = _staged_tools_path(chip)
    if tools.parts[-len(relative.parts):] != relative.parts:
        raise ValueError(f"unexpected staged tools path for {chip}: {tools}")
    root = tools.parents[len(relative.parts) - 1]
    state_file = root / ".jieli-staging-state.json"
    require_local(tools)
    require_local(state_file)
    require_local(tools / "isd_config.ini")
    state = json.loads(state_file.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("version") != STAGING_STATE_VERSION:
        raise ValueError("stale staging metadata; rebuild first")
    c = state["components"]
    layout, dual = json.loads(c["flash_layout"])
    vm, mib = int(c["vm_kib"]), int(c["flash_mib"])
    if (c["chip"] != chip or not c["board"] or not isinstance(dual, bool)
            or not isinstance(layout, list) or len(layout) != 6
            or any(type(v) is not int or v <= 0 or v % 4096 for v in layout)
            or sum(layout) + 8192 > mib << 20 or layout[0] <= vm * 1024
            or (vm != 32 and not (vm == 40 and chip == "wl83" and dual))):
        raise ValueError("invalid staging metadata")
    ini = (tools / "isd_config.ini").read_text(errors="replace")
    def field(name, default=None):
        values = re.findall(rf"(?m)^[ \t]*{name}[ \t]*=[ \t]*([^;\r\n]+);", ini)
        if not values and default is not None:
            return default
        if len(values) != 1:
            raise ValueError(f"missing or duplicate {name}")
        return values[0].strip()

    if (field("BR22_TWS_DB", "NO") != ("YES" if dual else "NO")
            or _dual_bank_enabled(tools / "isd_config.ini") != dual
            or field("VM_LEN") != f"{vm}K" or field("FLASH_SIZE") != f"{mib}M"
            or int(field("TUYAOPEN_ADR"), 0) != layout[0]
            or int(field("TUYAOPEN_LEN"), 0) != sum(layout[1:]) or field("TUYAOPEN_OPT") != "1"):
        raise ValueError("downloader layout differs from staged build")
    if config is not None:
        keys = ("TUYAOPEN_BASE", "KV_KEY_SIZE", "KV_DATA_SIZE", "UF_SIZE", "RCD_SIZE", "USER0_SIZE")
        if (config["CONFIG_CHIP_CHOICE"] != chip or config["CONFIG_BOARD_CHOICE"] != c["board"]
                or int(config["CONFIG_JIELI_BOARD_FLASH_MIB"]) != mib
                or int(config["CONFIG_JIELI_VM_KIB"]) != vm
                or (str(config.get("CONFIG_JIELI_BOARD_DUAL_BANK")).strip() in ("y", "true", "True")) != dual
                or [int(str(config["CONFIG_JIELI_" + key]), 0) for key in keys] != layout):
            raise ValueError("current board or layout differs from build; rebuild first")
    if ug_size is not None:
        if not dual:
            raise ValueError("single-bank build has no cloud UG")
        capacity = (layout[0] - vm * 1024 - (0x20000 if chip == "wl83" else 0)) // 2
        if not 0 < ug_size <= capacity:
            raise ValueError(f"UG size {ug_size} outside bank capacity 1..{capacity}")
    if not dual or chip != "wl83":
        return b""
    if (mib, vm, *layout) == _WL83_LEGACY:
        return b""
    return struct.pack("<4sHH6I", b"TJL1", mib, vm, *layout)


def cloud_ug(tools: Path, raw: bytes) -> bytes:
    # Mirror tkl_ota.c before adding any layout prefix.
    size = len(raw)
    chip = tools.parent.name
    if (size <= 64 or raw[16:28] != b"update_data\0" or raw[48:57] != b"app_core\0" or
            struct.unpack_from("<II", raw, 4) != (32, size) or
            struct.unpack_from("<II", raw, 36) != (64, size - 64)):
        raise ValueError(f"invalid {chip.upper()} UG header or length")
    nested = raw[80:89] == b"app_core\0"
    if chip == "wl82":
        if nested:
            raise ValueError("WL82 cannot use a WL83 embedded UG")
        _check_layout(tools, ug_size=size)
        return raw
    if (chip != "wl83" or size <= 96 or not nested or
            struct.unpack_from("<II", raw, 68) != (64, size - 96)):
        raise ValueError("invalid WL83 embedded UG header or length")
    return _check_layout(tools, ug_size=size) + raw


@contextmanager
def build_lock(directory: Path):
    """Serialize builds, cleans and default uploads of this output tree; OS releases on exit."""
    lock = directory / ".jieli-build.lock"
    if lock.absolute().resolve() != lock.absolute():
        raise OSError(f"Refusing linked build lock: {lock}")
    with lock.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            while True:
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno != errno.EACCES:
                        raise
                    time.sleep(0.2)
        else:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def invalidate_ota(image: Path) -> None:
    """Invalidate generated siblings only, never the user's input firmware."""
    if "_QIO_" in image.name:
        for tag in ("UA", "UG"):
            image.with_name(f"_{tag}_".join(image.name.rsplit("_QIO_", 1))).unlink(missing_ok=True)


def _ota_snapshot(tools: Path | None) -> dict[str, tuple[int, int]]:
    result = {}
    if tools:
        for name in ("jl_isd.ufw", "db_update_files_data.bin"):
            path = tools / name
            if path.is_file():
                stat = path.stat()
                result[name] = (stat.st_mtime_ns, stat.st_size)
    return result


def _publish_ota_artifacts(image: Path, tools_dir: "Path | None", before, *, require_ug=False) -> list[Path]:
    """Copy UA/UG next to the QIO image when the packer produced them.

    ``UA`` is the whole-image ufw used for SD/USB recovery, ``UG`` is the
    code-only package the cloud serves. Names follow the QIO artifact so the
    three files stay together.
    """
    if tools_dir is None or "_QIO_" not in image.name:
        return []
    pending = []
    after = _ota_snapshot(tools_dir)
    for source, tag in (("jl_isd.ufw", "UA"), ("db_update_files_data.bin", "UG")):
        candidate = tools_dir / source
        if before.get(source) != after.get(source) and after.get(source, (0, 0))[1]:
            if tag == "UG" and not _dual_bank_enabled(tools_dir / "isd_config.ini"):
                continue
            target = image.with_name(f"_{tag}_".join(image.name.rsplit("_QIO_", 1)))
            if tag == "UG":
                pending.append((target, cloud_ug(tools_dir, candidate.read_bytes())))
            else:
                pending.append((target, candidate.read_bytes()))
    targets = [target for target, _ in pending]
    if require_ug and image.with_name("_UG_".join(image.name.rsplit("_QIO_", 1))) not in targets:
        raise ValueError("dual-bank downloader did not generate a fresh UG")
    if not pending:
        return []
    with tempfile.TemporaryDirectory(dir=image.parent) as directory:
        for target, data in pending:
            (Path(directory) / target.name).write_bytes(data)
        published = []
        try:
            for target in targets:
                (Path(directory) / target.name).replace(target)
                published.append(target)
        except OSError:
            for target in published:
                target.unlink(missing_ok=True)
            raise
    return targets


def _default_flash_command(image: Path, chip_name: str,
                           origin: Path | None = None,
                           port: str = "",
                           baud: int = 0) -> tuple[list[str], Path] | None:
    """Return the cross-platform Python flasher or Windows USB downloader command.

    `image` is what gets flashed; `origin` is the artifact it was copied from,
    used only to locate the staging tree (the image itself may live in a
    temporary directory when its name has to be shortened).
    """
    if chip_name not in _FLASH_CHIPS:
        return None
    tools_dir = _staging_tools_dir(origin if origin is not None else image, chip_name)
    if tools_dir is None:
        raise StagingLookupError("No staged JieLi build for this image; rebuild first")
    boot_addr, reboot_delay = _FLASH_CHIPS[chip_name]

    flasher_script = MODULE_ROOT / "tools" / "jieli_flasher.py"
    executable = tools_dir / "isd_download.exe"
    config = tools_dir / "isd_config.ini"
    uboot = tools_dir / "uboot.boot"
    cfg_tool = tools_dir / "cfg_tool.bin"

    # On Windows, if isd_download.exe is available and JIELI_USE_PY_FLASHER is not set,
    # preserve legacy Windows isd_download.exe behavior for backwards compatibility.
    if os.name == "nt" and executable.is_file() and not os.environ.get("JIELI_USE_PY_FLASHER"):
        # Match the WL83 download.bat profile used by the offline package.
        # The first write of a normal UG fails on the WL83 dual-bank engine.
        wl83 = chip_name == "wl83"
        resources = ["cfg", "stream.bin"] if wl83 else ["cfg"]
        mode = "embedded" if wl83 else "normal"
        ota_flags = ["-update_files", mode] if _dual_bank_enabled(config) else []
        return (
            [
                str(executable),
                str(config),
                "-gen2",
                "-tonorflash",
                "-dev",
                chip_name,
                "-boot",
                boot_addr,
                "-div1",
                "-wait",
                "300",
                "-uboot",
                str(uboot),
                "-app",
                str(image),
                str(cfg_tool),
                "-res",
                *resources,
                "-reboot",
                reboot_delay,
                "-extend-bin",
                *ota_flags,
            ],
            tools_dir,
        )

    # Cross-platform Python flasher (Linux, macOS, Windows)
    if flasher_script.is_file():
        cmd = [
            sys.executable,
            str(flasher_script),
        ]
        if config.is_file():
            cmd.append(str(config))
        cmd.extend([
            "-gen2",
            "-tonorflash",
            "-dev",
            chip_name,
            "-boot",
            boot_addr,
            "-div1",
            "-wait",
            "300",
        ])
        if uboot.is_file():
            cmd.extend(["-uboot", str(uboot)])
        cmd.extend(["-app", str(image)])
        if cfg_tool.is_file():
            cmd.append(str(cfg_tool))
        cmd.extend([
            "-res",
            "cfg",
            "-reboot",
            reboot_delay,
            "-extend-bin",
        ])
        if port:
            cmd.extend(["-m", "serial", "-p", port])
            if baud:
                cmd.extend(["-b", str(baud)])
        return cmd, tools_dir

    return None


def platform_flash(
    *,
    using_data: dict[str, str],
    binfile: str,
    port: str,
    baud: int,
    boards_root: str,
    logger: Any,
) -> dict[str, object]:
    del boards_root

    image = Path(binfile)
    if not (image.is_file() or os.path.isfile(str(binfile))) or os.path.getsize(str(binfile)) == 0:
        return {"success": False, "message": f"firmware image not found: {image}"}

    values = {
        "binfile": str(image),
        "port": port,
        "baud": str(baud or 0),
        "chip": using_data.get("CONFIG_CHIP_CHOICE", ""),
        "board": using_data.get("CONFIG_BOARD_CHOICE", ""),
    }
    command_text = os.environ.get("JIELI_FLASH_CMD", "").strip()
    staged_dir = None
    upload_image = image
    working_dir = None
    if command_text:
        if "{board}" in command_text and not values["board"]:
            return {"success": False, "message": "JIELI_FLASH_CMD requires CONFIG_BOARD_CHOICE"}
        try:
            command = _split_command(command_text.format(**values))
        except (KeyError, ValueError) as exc:
            return {"success": False, "message": f"invalid JIELI_FLASH_CMD: {exc}"}
        if not command:
            return {"success": False, "message": "JIELI_FLASH_CMD is empty"}
    else:
        # isd_download packages the input by basename and rejects names longer
        # than 15 characters.  Keep the user-facing artifact name unchanged,
        # but stage long project outputs under the SDK's conventional app.bin.
        if len(image.name) > 15:
            staged_dir = tempfile.TemporaryDirectory(prefix="jieli_flash_")
            upload_image = Path(staged_dir.name) / "app.bin"
            shutil.copyfile(image, upload_image)

        try:
            default = _default_flash_command(
                upload_image, values["chip"], origin=image, port=port, baud=baud
            )
        except StagingLookupError as exc:
            if staged_dir is not None:
                staged_dir.cleanup()
            return {"success": False, "message": str(exc)}
        if default is None:
            if staged_dir is not None:
                staged_dir.cleanup()
            return {
                "success": False,
                "message": (
                    "Jieli SDK downloader is unavailable; set JIELI_FLASH_CMD to a "
                    "Jieli uploader command using {binfile}, {port}, and {baud} "
                    "placeholders"
                ),
            }
        command, working_dir = default

    try:
        # Use the actual staging tree, including when the input is a dist copy.
        guard = nullcontext()
        if working_dir is not None:
            depth = 4 if working_dir.parent.name == "wl83" else 3
            guard = build_lock(working_dir.parents[depth].parent)
        with guard:
            return _upload(command, working_dir, image, upload_image, using_data, logger)
    except OSError as exc:
        return {"success": False, "message": f"Cannot access JieLi build: {exc}"}
    finally:
        if staged_dir is not None:
            staged_dir.cleanup()


def _usb_state(chip: str) -> str:
    """Inspect only the device model, never serial numbers or volume contents."""
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "Get-CimInstance Win32_DiskDrive -ErrorAction Stop | ForEach-Object Model"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    if result.returncode:
        return "unknown"
    devices = re.findall(r"(?im)^\s*(WL8[23])\s+(UDISK|UBOOT)", result.stdout.decode("ascii", "ignore"))
    if not devices:
        return "absent"
    if len(devices) != 1 or devices[0][0].lower() != chip.lower():
        return "ambiguous"
    return devices[0][1].lower()


def _offline_before_write(result) -> bool:
    # Only the known Windows downloader's pre-connection failure is retryable.
    # Reject unknown output, even when a later line contains Device Offline.
    if result.returncode not in (-11, 4294967285):
        return False
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return bool(lines and lines[-1] == b"Device Offline" and
                all(line.startswith((b"INI PATH", b"ota.bin", b"|")) or
                    line.strip(b"- ") in (b"", b"FLASH INFO", b"OTA UPDATE INFO")
                    for line in lines[:-1]) and
                not re.search(rb"erase(?! mode *: *none)|erasing|write (sector|block)|start downloading|flash uuid",
                              result.stdout, re.I))


def _native_download(command, directory, logger):
    # Keep downloader identifiers out of the console, but surface progress
    # immediately. Never terminate an active flash on a host-side timeout.
    output = bytearray()
    writing = False
    with subprocess.Popen(command, cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        for line in proc.stdout:
            if not writing and re.search(rb"erasing|start downloading|write (sector|block)", line, re.I):
                writing = True
                logger.info("Flash write started. Keep USB connected and do not reset the board.")
            if len(output) < 65536:
                output.extend(line)
        code = proc.wait()
    if writing or len(output) >= 65536:
        output = b"write started or output incomplete"
    return subprocess.CompletedProcess(command, code, bytes(output))


def _run_downloader(command, directory, logger):
    if directory is None or Path(command[0]).name.lower() != "isd_download.exe" or "-dev" not in command:
        return subprocess.run(command, cwd=directory, check=False)
    chip = command[command.index("-dev") + 1]
    state = _usb_state(chip)
    if state == "ambiguous":
        raise OSError(f"Connect only the intended {chip} board before flashing")
    if state == "udisk":
        logger.info(f"{chip} UDISK detected. If download does not start, press RESET once before writing.")
    for attempt in range(2):
        result = _native_download(command, directory, logger)
        # Avoid forwarding the downloader's device identifiers.
        if result.returncode == 0:
            logger.info("Download completed.")
            return result
        if not _offline_before_write(result):
            logger.info(f"Downloader failed (exit {result.returncode}). Write state uncertain, no automatic retry.")
            return result
        if attempt:
            break
        logger.info(f"{chip} offline before writing. Waiting up to 40 seconds for USB UBOOT. Press RESET once.")
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            state = _usb_state(chip)
            if state == "uboot":
                logger.info(f"{chip} UBOOT detected. Retrying download once.")
                break
            if state in ("ambiguous", "unknown"):
                raise OSError(f"Cannot identify a unique {chip} UBOOT device. No retry.")
            time.sleep(1)
        else:
            break
    raise OSError(f"{chip} offline. Check the USB data cable and RESET, then retry tos.py flash.")


def _upload(command, working_dir, image, upload_image, using_data, logger):
    if working_dir is not None:
        try:
            staged = working_dir / "app.bin"
            require_local(staged)
            if staged.read_bytes() != upload_image.read_bytes():
                raise ValueError("QIO image does not match the staged build")
            _check_layout(working_dir, using_data)
            if Path(command[0]).name.lower() == "isd_download.exe" and (
                    ("-update_files" in command) != _dual_bank_enabled(working_dir / "isd_config.ini")):
                raise ValueError("bank selection changed during flash preparation")
            invalidate_ota(image)
        except (BuildError, OSError, ValueError, KeyError, TypeError, struct.error) as exc:
            return {"success": False, "message": f"JieLi layout check failed: {exc}"}

    before = _ota_snapshot(working_dir)
    logger.info(f"Jieli flash command: {shlex.join(command)}")
    try:
        result = _run_downloader(command, working_dir, logger)
    except OSError as exc:
        return {"success": False, "message": f"cannot start Jieli uploader: {exc}"}
    if result.returncode != 0:
        return {"success": False, "message": f"uploader exited with {result.returncode}"}
    try:
        artifacts = _publish_ota_artifacts(image, working_dir, before, require_ug="-update_files" in command)
    except (BuildError, OSError, ValueError, KeyError, TypeError, struct.error) as exc:
        return {"success": False, "message": f"Uploader completed but OTA packaging failed: {exc}"}
    for artifact in artifacts:
        logger.info(f"Jieli OTA artifact: {artifact}")
    return {"success": True, "message": "Jieli uploader completed"}
