"""Offline acceptance for the two Windows demo_hello download profiles.

Run on a fresh native build. Never execute download.bat or access a board.
"""

import argparse
import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platform_flash_bridge import _dual_bank_enabled, cloud_ug


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def device_nodes(elf, nm):
    """Read the pi32 demo_hello array of three-pointer device_node records."""
    symbols = subprocess.check_output([nm, elf], text=True, errors="replace")
    bounds = {name: int(value, 16) for value, name in
              re.findall(r"(?m)^([\da-fA-F]+)\s+\w\s+(device_node_begin|device_node_end)\s*$", symbols)}
    require(len(bounds) == 2, "Missing device table in linker output")
    start, stop = bounds["device_node_begin"], bounds["device_node_end"]
    data = elf.read_bytes()
    require(data[:6] == b"\x7fELF\x01\x01" and len(data) >= 52, "Expected little-endian ELF32")
    require(0 < stop - start <= len(data) and (stop - start) % 12 == 0, "Unexpected device table size")
    table = struct.unpack_from("<I", data, 32)[0]
    size, count = struct.unpack_from("<HH", data, 46)
    require(size == 40 and table + size * count <= len(data), "Invalid section table")
    sections = []
    for index in range(count):
        kind, flags, address, offset, length = struct.unpack_from("<5I", data, table + index * size + 4)
        if kind == 1 and flags & 2 and offset + length <= len(data):
            sections.append((address, offset, length))

    def locate(pointer, width):
        for base, offset, length in sections:
            if base <= pointer and pointer + width <= base + length:
                return offset + pointer - base, offset + length
        raise RuntimeError(f"Unmapped device pointer {pointer:#x}")

    names = []
    for addr in range(start, stop, 12):
        pos, _ = locate(addr, 12)
        pointer = struct.unpack_from("<I", data, pos)[0]
        if not pointer:
            continue
        pos, limit = locate(pointer, 1)
        end = data.find(b"\0", pos, limit)
        require(end > pos, "Invalid device name")
        name = data[pos:end].decode("ascii")
        require(name not in names, f"Duplicate vendor device: {name}")
        names.append(name)
    require(names, "Empty device registry")
    return names


def verify(tools, output, objcopy):
    chip = tools.parent.name
    require(chip in ("wl82", "wl83"), "Expected a staged cpu/wl8x/tools directory")
    wl83 = chip == "wl83"
    nodes = device_nodes(tools / "sdk.elf", objcopy.with_name("llvm-nm.exe"))
    output.mkdir(parents=True, exist_ok=False)
    script = (tools / "download.bat").read_text(errors="replace")
    dual_bank = _dual_bank_enabled(tools / "isd_config.ini")
    if wl83:
        require(dual_bank and "-update_files embedded" in script and "set MEDIA_RES=stream.bin" in script,
                "Unsupported WL83 resource or OTA profile")
    else:
        update = re.findall(r"(?im)^set UPDATE_FILES=([^\r\n]*)", script)
        require("set AUDIO_RES=audlogo" in script and update == (["-update_files normal"] if dual_bank else []),
                "WL82 resource or OTA profile differs from isd_config.ini")
    order = re.findall(r"(?im)^copy /b (\S+) app\.bin\s*$", script)
    require(len(order) == 1, "Unknown vendor section order")
    sections = {}
    raw = bytearray()
    for name in order[0].split("+"):
        require(re.fullmatch(r"\w+\.bin", name), "Invalid vendor section")
        section = "." + Path(name).stem
        part = output / name
        subprocess.run([objcopy, "-O", "binary", "-j", section, tools / "sdk.elf", part], check=True)
        data = part.read_bytes() if part.exists() else b""
        sections[section] = len(data)
        raw.extend(data)
    require(raw and raw == (tools / "app.bin").read_bytes(), "ELF sections differ from app.bin")
    # Match platform_flash_bridge. WL82 ChatBot ships its own prompts, and the
    # vendor demo audlogo directory can overflow the first application bank.
    resources = ["cfg", "stream.bin"] if wl83 else ["cfg"]
    for name in ["isd_config.ini", "uboot.boot", "app.bin", "cfg_tool.bin", "script.ver",
                 "ota.bin", *(["version.ver"] if wl83 else []), *resources]:
        src = tools / name
        if src.is_dir():
            shutil.copytree(src, output / name)
        else:
            shutil.copy2(src, output / name)

    def run(tool, *args):
        proc = subprocess.run([tools / tool, *args], cwd=output, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=60)
        log = proc.stdout.decode("gbk", errors="replace")
        with (output / "package.log").open("a", encoding="utf-8") as stream:
            stream.write(log)
        require(proc.returncode == 0, f"{tool} failed, see package.log")
        return log

    fw = "jl_isd.fw"
    extra = ["-update_files", "embedded" if wl83 else "normal"] if dual_bank else []
    log = run("isd_download.exe", "isd_config.ini", "-package-only", "-dev", chip,
              "-boot", "0x103000" if wl83 else "0x1c02000", "-div1", "-uboot", "uboot.boot",
              "-app", "app.bin", "cfg_tool.bin", "-res", *resources, "-extend-bin", "-output-fw", fw, *extra)
    layout = {k: int(v, 16) for k, v in re.findall(r"\b([A-Z0-9_]+)\s*:\s*(0x[\da-fA-F]+)", log)}
    ini = (output / "isd_config.ini").read_text(encoding="utf-8")
    def field(name):
        values = re.findall(rf"(?m)^{name}=([^;]+);", ini)
        require(len(values) == 1, f"Missing or duplicate {name}")
        return values[0]

    base = int(field("TUYAOPEN_ADR"), 0)
    end = base + int(field("TUYAOPEN_LEN"), 0)
    flash = int(field("FLASH_SIZE").removesuffix("M")) << 20
    require(field("FLASH_SIZE").endswith("M") and layout["FLASH_NEED_SIZE"] <= flash, "Flash overflow")
    requested_vm = field("VM_LEN")
    require(requested_vm.endswith("K"), "Unsupported VM length")
    require(layout["VM_END_ADDR"] == base and layout["VM_REAL_SIZE"] >= int(requested_vm[:-1]) * 1024,
            "Unexpected VM")
    require(layout["VM_START_ADDR"] + layout["VM_REAL_SIZE"] == base, "Invalid VM range")
    require(layout["FLASH_BIN_SIZE"] <= layout["VM_START_ADDR"], "Image overlaps VM")
    if wl83:
        capacity = layout["VM_START_ADDR"] - layout["CODE_BOUNDARY_LINE"]
        require(layout["VM_REAL_SIZE"] == int(requested_vm[:-1]) * 1024, "Unexpected dual-bank VM")
        require(layout["CODE_BOUNDARY_LINE"] == capacity + 0x20000, "Unexpected WL83 A/B boundary")
        require(layout["FLASH_BIN_SIZE"] <= layout["CODE_BOUNDARY_LINE"], "Image exceeds first bank")
    for name, start, stop in (("TUYAOPEN", base, end), ("BTIF", end, end + 4096),
                              ("USER", end + 4096, end + 8192)):
        prefix = name if wl83 else name + "_RESERVED"
        for suffix, address in (("_START", start), ("_END", stop)):
            key = prefix + suffix + ("_ADDR" if wl83 else "")
            require(layout[key] == address <= flash, f"{key} mismatch")

    def add(name, *flags):
        before = (output / fw).stat().st_size
        run("fw_add.exe", "-noenc", "-fw", fw, "-add", name, *flags, "-out", fw)
        require((output / fw).stat().st_size > before, f"Failed to add {name}")

    if not wl83:
        add("ota.bin", "-type", "100")
    add("script.ver")
    if wl83:
        add("version.ver")
    run("ufw_maker.exe", "-fw_to_ufw", fw)
    artifacts = {}
    names = ["app.bin", "jl_isd.bin", fw, "jl_isd.ufw"]
    if wl83:
        ug = (output / "db_update_files_data.bin").read_bytes()
        cloud = cloud_ug(tools, ug)
        require(len(ug) <= capacity, "UG exceeds the adapter limit")
        state = json.loads((tools.parents[4] / ".jieli-staging-state.json").read_text(encoding="utf-8"))
        areas, dual = json.loads(state["components"]["flash_layout"])
        require(dual and areas[0] == base and sum(areas[1:]) == end - base, "Stale partition layout")
        legacy = (requested_vm == "32K" and flash == 8 << 20 and
                  areas == [0x700000, 4096, 65536, 524288, 196608, 65536])
        expected = b"" if legacy else struct.pack("<4sHH6I", b"TJL1", flash >> 20, int(requested_vm[:-1]), *areas)
        require(cloud == expected + ug, "Unexpected WL83 transport header")
        (output / "tuya_UG.bin").write_bytes(cloud)
        names.extend(["db_update_files_data.bin", "tuya_UG.bin"])
        if requested_vm == "40K":
            require("PASS: USB hid upgrade" in log, "HID upgrade check missing")
    elif dual_bank:
        ug = (output / "db_update_files_data.bin").read_bytes()
        require(cloud_ug(tools, ug) == ug, "Unexpected WL82 transport header")
        require(len(ug) <= layout["VM_START_ADDR"] - layout["CODE_BOUNDARY_LINE"], "WL82 UG exceeds bank B")
        require(layout["FLASH_BIN_SIZE"] <= layout["CODE_BOUNDARY_LINE"], "WL82 image exceeds first bank")
        names.append("db_update_files_data.bin")
    for name in names:
        buf = (output / name).read_bytes()
        require(buf and (name == "app.bin" or buf != raw), f"Invalid {name}")
        artifacts[name] = {"size": len(buf), "sha256": hashlib.sha256(buf).hexdigest()}
    warnings = [line.strip() for line in log.splitlines() if "FAIL:" in line or "失败" in line]
    require(all(wl83 and requested_vm == "32K" and "FAIL: USB hid upgrade" in line for line in warnings),
            "Unexpected upgrade check failure, see package.log")
    report = dict(chip=chip, devices=nodes, sections=sections, layout=layout, artifacts=artifacts, unsupported=warnings)
    (output / "layout.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(chip, sections, artifacts["jl_isd.ufw"]["size"], warnings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tools", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("objcopy", type=Path)
    args = parser.parse_args()
    verify(args.tools.resolve(), args.output.resolve(), args.objcopy.resolve())
