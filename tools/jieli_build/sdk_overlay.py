"""Create and clean an isolated Jieli SDK staging tree.

The staging tree is kept across builds rather than deleted and recreated. The
vendor make's objects live inside it, so deleting it costs a full recompile of
every vendor source -- tens of seconds, and the largest single cost of a build
that changed nothing. Instead the tree records what it was built from, in a
state file beside it, and a tree whose inputs all still match is left exactly as
it was. Any input that cannot be shown to match forces a full rebuild: a stale
staging tree produces a wrong image silently, which is far worse than a slow
build.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterator, Iterable, Mapping, Optional

from .audio_profile import AUDIO_PROFILES
from .board_config import (
    camera_path, configure_board_startup, configure_board_memory, configure_wl82_camera,
    configure_dual_bank_app_config,
    configure_flash_reserved_area, dual_bank_enabled, flash_layout,
    configure_full_stack_app_config, configure_wl83_video,
    configure_lcd_board_header, configure_wl83_uart,
    configure_wl82_uarts, configure_lowpower,
    configure_usb_download_app_config,
    configure_usb_download_board_header,
)
from .board_facts import board_facts_digest, load_board_facts
from .chip_profiles import JIELI_CHIPS, PLATFORM_ROOT, resolve_chip
from .errors import BuildError
from .staging_fs import STAGING_STATE_VERSION, require_local, staging_candidate, write_staged_text
from .toolchain import resolve_tool_path
from .feature_map import TRUTHY, enabled_features
from .makefile import render_makefile, verify_sdk_inputs

# Kconfiglib omits this bool when ENABLE_DISPLAY is off. When display is on,
# write_config emits an explicit n for the visible default, so only an
# explicitly disabled display permits this gate to be absent.
OPTIONAL_ADAPTER_SOURCE_GATES = frozenset({"CONFIG_ENABLE_MIPI_DSI", "CONFIG_ENABLE_MIPI_CSI", "CONFIG_ENABLE_DMA2D"})

def check_board_directory(boards: Path, name: str) -> None:
    """Enforce the same spelling on case-sensitive and case-insensitive hosts."""
    if not any(entry.name == name and entry.is_dir() for entry in boards.iterdir()):
        raise BuildError(f"BOARD_CHOICE={name!r} must match a directory under {boards} exactly")


def audio_board_config_path(tuyaopen_root: Path, board_name: str, enabled: bool) -> Optional[Path]:
    """Only the selected board can supply microphone and amplifier routing."""
    if not enabled:
        return None
    header = tuyaopen_root / "boards" / "JIELI" / board_name / "audio_config.h"
    if not header.is_file():
        raise BuildError(f"{board_name} declares ENABLE_AUDIO but is missing {header}")
    return header


def link_directory(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
        return
    except OSError:
        if os.name != "nt":
            raise

    result = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(link), str(target)],
        check=False,
        capture_output=True,
        # cmd.exe writes localized messages even under PYTHONUTF8=1.
        encoding="oem",
        errors="replace",
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise OSError(result.returncode, f"cannot link {link} to {target}: {detail}")


def _ignore_cpu_build_outputs(directory: str, names: list[str]) -> set[str]:
    generated = {
        "app.bin",
        "download.bat",
        "download.sh",
        "isd_config.ini",
        "isd_config_loader.ini",
        "jl_isd.fw",
        "jl_isd.ufw",
        "sdk.elf",
        "sdk.elf.objs.txt",
        "sdk.ld",
        "sdk.map",
        "sdk_used_list.used",
        "section.txt",
    }
    ignored = {name for name in names if name in generated or name.endswith((".bc", ".o", ".d"))}
    if Path(directory).parent.name == "cpu" and "liba" in names:
        ignored.add("liba")
    # The Windows objcopy path never runs the optional audio/UI resource packer.
    # Keep it for explicit post-build workflows. The fingerprint uses this filter too.
    if (os.name == "nt" and "packres" in names and Path(directory).name == "tools"
            and not os.environ.get("JIELI_POSTBUILD_CMD", "").strip()
            and not shutil.which("host-client")):
        ignored.add("packres")
    return ignored


def _ignore_demo_build_outputs(directory: str, names: list[str]) -> set[str]:
    return {
        name
        for name in names
        if name in {"objs", "dist", ".build", "section.txt"} or name.endswith((".o", ".d"))
    }


def stage_sdk_inputs(sdk_root: Path, build_root: Path, chip) -> Path:
    """Copy writable SDK paths and link SDK directories used only as inputs."""
    vendor_root = sdk_root / chip.sdk_source_relative
    source_root = build_root / chip.sdk_source_relative
    source_root.mkdir(parents=True, exist_ok=True)

    for name in ("include_lib", "lib", "tools"):
        source = vendor_root / name
        if not source.is_dir():
            raise BuildError(f"Jieli SDK input directory is missing: {source}")
        # The make/post-build flow reads these trees; generated artifacts are
        # written under cpu/<chip>/tools, which is part of the copied CPU tree.
        link_directory(source_root / name, source)

    vendor_cpu_root = vendor_root / "cpu" / chip.cpu
    staged_cpu_root = source_root / "cpu" / chip.cpu
    if not vendor_cpu_root.is_dir():
        raise BuildError(f"Jieli SDK CPU profile is missing: {vendor_cpu_root}")
    shutil.copytree(vendor_cpu_root, staged_cpu_root, ignore=_ignore_cpu_build_outputs)
    vendor_liba = vendor_cpu_root / "liba"
    if vendor_liba.is_dir():
        # The linker consumes the prebuilt archives without modifying them.
        link_directory(staged_cpu_root / "liba", vendor_liba)

    vendor_common = vendor_root / "apps" / "common"
    staged_apps = source_root / "apps"
    staged_common = staged_apps / "common"
    staged_common.mkdir(parents=True, exist_ok=True)
    for item in vendor_common.iterdir():
        destination = staged_common / item.name
        if item.name == "movable" and item.is_dir():
            # pre_build writes section.txt here, so keep this tree local.
            shutil.copytree(item, destination, ignore=_ignore_demo_build_outputs)
        elif item.is_dir():
            link_directory(destination, item)
        else:
            shutil.copy2(item, destination)

    demo_source = vendor_root / "apps" / "demo" / "demo_hello"
    shutil.copytree(demo_source, staged_apps / "demo" / "demo_hello", ignore=_ignore_demo_build_outputs)
    return source_root


def stage_audio_sdk_sources(source_overlay_root: Path, vendor_root: Path, chip_name: str) -> None:
    """Expose the vendor audio trees the audio profile's inputs reference.

    The minimal staging tree copies only cpu, apps, include_lib, lib and tools;
    trees the profile lists under staged_vendor_trees live outside them, so
    link those in read-only.
    """
    profile = AUDIO_PROFILES.get(chip_name)
    if profile is None:
        return
    missing = [
        required for required in profile.staged_vendor_files
        if not (vendor_root / required).is_file()
    ]
    if missing:
        raise BuildError(f"{chip_name} audio SDK configuration is missing: {missing[0]}")
    for tree in profile.staged_vendor_trees:
        destination = source_overlay_root / tree
        if not destination.exists():
            link_directory(destination, vendor_root / tree)


def clean_staging_tree(staging_root: Path) -> None:
    """Remove only generated staging files, never files under the vendor SDK."""
    require_local(staging_root)
    if staging_root.is_dir():
        shutil.rmtree(staging_root)


# The state file lives inside the tree it describes, so anything that removes
# the tree -- clean_staging_tree, a manual rm -rf, a fresh .build -- removes the
# record with it and the next build stages from scratch.
STAGING_STATE_NAME = ".jieli-staging-state.json"


def _ignore_python_caches(directory: str, names: list[str]) -> set[str]:
    """Keep interpreter caches out of a content digest.

    ``__pycache__`` is rewritten by every test run with a fresh embedded
    timestamp, so digesting it would make the staging tree look stale on every
    build that follows a test run.
    """
    del directory
    return {name for name in names if name == "__pycache__" or name.endswith((".pyc", ".pyo"))}


def _absolute(path: Optional[Path]) -> str:
    """Render a path the way the staging hooks consume it, or "" for none."""
    return Path(path).resolve().as_posix() if path is not None else ""


def _file_digest(path: Optional[Path]) -> str:
    """Digest one input file's bytes, or say that the file is absent.

    Absent is a distinct value rather than an empty digest, so adding or
    removing a file the staging hooks read always changes the result.
    """
    if path is None:
        return "<none>"
    try:
        content = Path(path).read_bytes()
    except OSError:
        return "<absent>"
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _walk(root: Path, ignore):
    """Yield (relative posix path, entry) pairs, in a stable order.

    The order has to be independent of the filesystem's, or two runs over the
    same tree would digest differently.
    """
    for dirpath, dirnames, filenames in os.walk(root):
        ignored = ignore(dirpath, list(dirnames) + list(filenames)) if ignore else set()
        dirnames[:] = sorted(name for name in dirnames if name not in ignored)
        for name in sorted(filenames):
            if name in ignored:
                continue
            path = Path(dirpath) / name
            yield path.relative_to(root).as_posix(), path


def _tree_metadata_digest(root: Path, ignore=None) -> str:
    """Digest a tree from file sizes and mtimes, never from file contents.

    The vendor SDK is most of a gigabyte, so reading it on every build would
    cost more than the compile this guard exists to skip. Size plus mtime is the
    same evidence make itself compares, and it notices every edit a checkout, an
    editor or a build leaves behind. Its weak boundary is a file rewritten to
    exactly the same length inside one filesystem timestamp tick: that is
    invisible here, and the tree is then treated as unchanged. The tick is
    100 ns on NTFS and 2 s on FAT, so the window is narrow but not empty.
    """
    digest = hashlib.sha256()
    if not root.is_dir():
        digest.update(b"<absent>\n")
        return "sha256:" + digest.hexdigest()
    for relative, path in _walk(root, ignore):
        try:
            info = path.stat()
        except OSError:
            continue
        digest.update(f"{relative}\0{info.st_size}\0{info.st_mtime_ns}\n".encode("utf-8"))
    return "sha256:" + digest.hexdigest()


def _tree_content_digest(root: Path, ignore=_ignore_python_caches) -> str:
    """Digest a small tree by content, for trees where a miss would be silent.

    Used for the trees the staging hooks themselves live in and for the sources
    copied in from TuyaOpen: they are kilobytes, so reading them costs nothing,
    and they have no metadata blind spot.
    """
    digest = hashlib.sha256()
    if not root.is_dir():
        digest.update(b"<absent>\n")
        return "sha256:" + digest.hexdigest()
    for relative, path in _walk(root, ignore):
        digest.update(f"{relative}\0".encode("utf-8"))
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
        digest.update(b"\n")
    return "sha256:" + digest.hexdigest()


def _loose_entries_digest(root: Path) -> str:
    """Digest a directory's own files, and the names of its subdirectories.

    ``stage_sdk_inputs`` copies a directory's loose files but links its
    subdirectories, so a change inside a linked subdirectory reaches the vendor
    make directly and can never go stale in the staging tree. Only the loose
    files can, so only they are covered; the subdirectory names are recorded so
    that adding or removing one is noticed.
    """
    digest = hashlib.sha256()
    if not root.is_dir():
        digest.update(b"<absent>\n")
        return "sha256:" + digest.hexdigest()
    for entry in sorted(root.iterdir(), key=lambda path: path.name):
        if entry.is_dir():
            digest.update(f"{entry.name}/\n".encode("utf-8"))
            continue
        try:
            info = entry.stat()
        except OSError:
            continue
        digest.update(f"{entry.name}\0{info.st_size}\0{info.st_mtime_ns}\n".encode("utf-8"))
    return "sha256:" + digest.hexdigest()


def _staged_vendor_fingerprint(vendor_root: Path, chip) -> str:
    """Fingerprint every vendor path the staging tree copies rather than links.

    ``stage_sdk_inputs`` links include_lib, lib, tools and the apps/common
    subdirectories, so the compiler reads those straight from the vendor
    checkout and they can never be stale in staging. What it copies -- the CPU
    profile, the demo profile, apps/common's loose files and its movable tree --
    can be, so that is what this covers. ``liba`` is linked too, but covering a
    linked path only ever costs an unnecessary rebuild, never correctness, and
    the CPU tree is small enough that separating it out would not pay.

    Everything here is covered by the same ignore rules the copy itself uses, so
    a file the copy would skip cannot invalidate the tree either.
    """
    parts = (
        _tree_metadata_digest(vendor_root / "cpu" / chip.cpu, _ignore_cpu_build_outputs),
        _tree_metadata_digest(
            vendor_root / "apps" / "common" / "movable", _ignore_demo_build_outputs
        ),
        _tree_metadata_digest(
            vendor_root / "apps" / "demo" / "demo_hello", _ignore_demo_build_outputs
        ),
        _loose_entries_digest(vendor_root / "apps" / "common"),
    )
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8"))
        digest.update(b"\n")
    return "sha256:" + digest.hexdigest()


def staging_input_components(
    *,
    sdk_root: Path,
    tuyaopen_root: Path,
    platform_root: Path,
    chip,
    board_name: Optional[str],
    board_facts: str,
    features: str,
    audio_config_source: Optional[Path],
    header_dir: Optional[Path],
    tuya_lib_dir: Optional[Path],
    tuya_libs: str = "",
    adapter_source_selection: str = "",
    usb_cdc_log: str = "n",
) -> dict[str, str]:
    """Name every input the staged bytes depend on, one digest each.

    Kept as named components rather than a single hash so a rebuild can say
    which input moved. The set is complete by construction: it covers each
    value ``create_staging_tree`` is handed, each file it reads to decide what
    to write, each tree it copies in, and the vendor trees it copies from.
    Everything else it reads -- the adapter include directories, the TuyaOpen
    sources CMake compiles -- is consumed by the compiler, not by staging, and
    the vendor make's own dependency files track those.
    """
    vendor_root = Path(sdk_root) / chip.sdk_source_relative
    return {
        "chip": chip.name,
        "sdk_root": _absolute(sdk_root),
        "tuyaopen_root": _absolute(tuyaopen_root),
        "platform_root": _absolute(platform_root),
        "header_dir": _absolute(header_dir),
        "tuya_lib_dir": _absolute(tuya_lib_dir),
        "tuya_libs": tuya_libs,
        "board": board_name or "",
        # The board's own facts, and the audio header the board brings. Both are
        # read to decide what to write into the staged board files.
        "board_facts": board_facts,
        "features": features,
        "adapter_sources": adapter_source_selection,
        # Written into the staged USB board header, so it is staged bytes.
        "usb_cdc_log": usb_cdc_log,
        "audio_config": _file_digest(audio_config_source),
        # The staging hooks themselves. An edit to any of them can change the
        # staged bytes without changing any other input.
        "staging_scripts": _tree_content_digest(platform_root / "tools" / "jieli_build"),
        "build_example": _file_digest(platform_root / "build_example.py"),
        # Trees copied into staging, so their content is staged bytes.
        "platform_entry": _tree_content_digest(platform_root / "tuyaos" / "entry"),
        "platform_adapter": _tree_content_digest(platform_root / "tuyaos" / "tuyaos_adapter"),
        # The vendor SDK, which the rest of the staging tree is copied from.
        "vendor": _staged_vendor_fingerprint(vendor_root, chip),
    }


def staging_input_digest(**components) -> str:
    """Combine named components into the digest the state file records."""
    digest = hashlib.sha256()
    for name in sorted(components):
        digest.update(f"{name}={components[name]}\n".encode("utf-8"))
    return "sha256:" + digest.hexdigest()


def read_staging_state(staging_root: Path) -> Optional[dict]:
    """Read a staging tree's recorded inputs, or None if it has none.

    A state file this code cannot read -- truncated, hand-edited, written by a
    different version -- is treated as no state at all, which forces a rebuild.
    """
    state_path = staging_root / STAGING_STATE_NAME
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get("version") != STAGING_STATE_VERSION:
        return None
    return state


def staging_tree_is_current(staging_root: Path, digest: str) -> bool:
    """Whether the staging tree can be reused as it stands.

    The build root has to be there as well as the record: a tree someone
    partially deleted still carries its state file, and reusing it would fail
    somewhere further along instead of restaging.
    """
    if not (staging_root / "build").is_dir():
        return False
    state = read_staging_state(staging_root)
    return state is not None and state.get("digest") == digest


def write_staging_state(staging_root: Path, components: dict[str, str]) -> None:
    """Record what the staging tree was built from, once it is complete."""
    state = {
        "version": STAGING_STATE_VERSION,
        "digest": staging_input_digest(**components),
        "components": components,
    }
    write_staged_text(
        staging_root / STAGING_STATE_NAME,
        json.dumps(state, indent=2, sort_keys=True) + "\n",
    )


def read_adapter_sources(
    platform_root: Path,
    chip_name: str,
    config_values: Optional[Mapping[str, str]] = None,
) -> list[str]:
    """Read the source manifest shared by CMake and the SDK Makefile bridge."""
    if chip_name not in JIELI_CHIPS:
        raise BuildError(f"unsupported Jieli chip '{chip_name}'")
    manifest = platform_root / "tuyaos" / "tuyaos_adapter" / "adapter_sources.txt"
    if not manifest.is_file():
        raise BuildError(f"Jieli adapter source manifest is missing: {manifest}")

    selected: list[str] = []
    seen: set[str] = set()
    for line_number, raw_line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), 1):
        fields = raw_line.partition("#")[0].split()
        if not fields:
            continue
        if len(fields) > 2:
            raise BuildError(f"invalid adapter source at {manifest}:{line_number}: {' '.join(fields)}")
        source = fields[0]
        gate = fields[1] if len(fields) == 2 else None
        path = Path(source)
        if (
            not source.startswith("src/")
            or "\\" in source
            or path.is_absolute()
            or ".." in path.parts
            or not source.endswith(".c")
        ):
            raise BuildError(f"invalid adapter source at {manifest}:{line_number}: {source}")
        include_source = True
        if gate is not None:
            suffix = gate[7:] if gate.startswith("CONFIG_") else ""
            if not suffix or any(
                not ("A" <= character <= "Z" or "0" <= character <= "9" or character == "_")
                for character in suffix
            ):
                raise BuildError(f"invalid adapter source gate at {manifest}:{line_number}: {gate}")
            if (gate == "CONFIG_ENABLE_TAL_AUDIO" and config_values is not None
                    and config_values.get("CONFIG_ENABLE_AUDIO") == "n"):
                value = "n"
            elif config_values is None or gate not in config_values:
                if (
                    gate in OPTIONAL_ADAPTER_SOURCE_GATES
                    and config_values is not None
                    and config_values.get("CONFIG_ENABLE_DISPLAY") == "n"
                ):
                    value = "n"
                else:
                    detail = ""
                    if gate in OPTIONAL_ADAPTER_SOURCE_GATES:
                        display_value = (
                            "undefined"
                            if config_values is None
                            else config_values.get("CONFIG_ENABLE_DISPLAY", "undefined")
                        )
                        detail = f" (CONFIG_ENABLE_DISPLAY={display_value}; expected n when omitted)"
                    raise BuildError(
                        f"undefined adapter source gate at {manifest}:{line_number}: {gate}{detail}"
                    )
            else:
                value = str(config_values[gate])
            if value not in ("y", "n"):
                raise BuildError(f"invalid boolean adapter source gate value at {manifest}:{line_number}: {gate}={value}")
            if chip_name == "wl83" and gate == "CONFIG_ENABLE_MCU8080" and value == "y":
                raise BuildError(
                    "CONFIG_ENABLE_MCU8080 is unsupported on WL83; the Jieli MCU8080 adapter "
                    "requires the WL82 EMI controller"
                )
            include_source = value == "y"
        if source in seen:
            raise BuildError(f"duplicate adapter source at {manifest}:{line_number}: {source}")
        seen.add(source)

        if not (manifest.parent / source).is_file():
            raise BuildError(f"adapter source does not exist at {manifest}:{line_number}: {source}")

        parts = path.parts
        if len(parts) >= 3 and parts[:2] == ("src", "chip"):
            if parts[2] not in ("common", chip_name):
                continue
        if include_source:
            selected.append(source)

    if not selected:
        raise BuildError(f"Jieli adapter source manifest has no sources for {chip_name}: {manifest}")
    return selected


def _make_path(path: Path) -> str:
    """Render host paths in a form that survives Makefile shell expansion."""
    return path.as_posix()


def build_make_command(sdk_root: Path, tool_dir: Path, jobs: int = 1, chip=None) -> list[str]:
    if jobs < 1:
        raise ValueError("jobs must be at least 1")
    chip = chip or resolve_chip()
    board_dir = sdk_root / chip.sdk_source_relative / chip.board_build_relative
    elf_target = "../../../../../" + chip.elf_relative.as_posix()
    command = [
        "make",
        "-C",
        str(board_dir),
        "-f", "tuya.mk",
        f"TOOL_DIR={_make_path(tool_dir)}",
        f"-j{jobs}",
        "pre_build",
        elf_target,
    ]
    if os.name == "nt":
        command.insert(6, "LINK_AT=0")
        helper = Path(__file__).resolve().parent / "mkdir.py"
        command.insert(7, f'MKDIR="{Path(sys.executable).as_posix()}" "{helper.as_posix()}" -p')
    return command

def _resolve_tuya_libs(
    tuya_libs: Optional[Iterable[str]],
) -> tuple[str, ...]:
    resolved: list[str] = []
    if tuya_libs is not None:
        for lib in tuya_libs:
            name = str(lib).strip()
            if not name:
                continue
            if not (name.startswith("lib") and name.endswith(".a")):
                name = f"lib{name}.a"
            if name not in resolved:
                resolved.append(name)
    if resolved:
        return tuple(resolved)
    return ("libtuyaapp.a", "libtuyaopen.a")


def _check_staged_files(staging_root, chip, wrapper, vendor_board):
    """Refuse links in writable paths before reusing a staged SDK."""
    root = staging_root / "build" / chip.sdk_source_relative
    board = root / chip.board_build_relative
    for directory in (board, root / "apps/common/movable", root / "cpu" / chip.cpu / "tools"):
        require_local(directory)
        for parent, dirs, files in os.walk(directory):
            for name in dirs + files:
                path = Path(parent) / name
                if path.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(path):
                    raise BuildError(f"Unexpected link in writable SDK directory: {path}")
    for name in ("sdk.ld", "sdk_used_list.used"):
        require_local(root / "cpu" / chip.cpu / name)
    external = board / "tuya.mk"
    return (external.is_file() and external.read_text(encoding="utf-8") == wrapper
            and _file_digest(board / "Makefile") == _file_digest(vendor_board / "Makefile"))


@contextmanager
def create_staging_tree(
    sdk_root: Path,
    staging_root: Path,
    tuyaopen_root: Path,
    header_dir: Optional[Path] = None,
    tuya_lib_dir: Optional[Path] = None,
    platform_root: Path = PLATFORM_ROOT,
    chip=None,
    config_values: Optional[Mapping[str, str]] = None,
    tool_dir: Optional[Path] = None,
    tuya_libs: Optional[Iterable[str]] = None,
) -> Iterator[Path]:
    """Create a small overlay tree without modifying the vendor checkout.

    A tree whose inputs all still match the ones it was built from is returned
    untouched, so the vendor make inside it stays incremental. Anything else --
    no tree, no record, an unreadable record, or any input that moved -- restages
    from scratch.
    """
    chip = chip or resolve_chip()
    if config_values is None:
        raise BuildError("The evaluated project config is required to stage a Jieli build")
    facts = load_board_facts(config_values)
    camera = camera_path(config_values)
    features = enabled_features(config_values, has_display=facts.display is not None, has_camera=camera is not None)
    # The USB class list is compiled into the vendor header, so the switch has
    # to be resolved here from the evaluated config: the vendor make is handed
    # no TuyaOpen -D, and a #if on a Kconfig symbol there is always false.
    usb_cdc_log = (
        str(config_values.get("CONFIG_ENABLE_JIELI_USB_CDC_LOG", "")).strip()
        in TRUTHY
    )
    tal_audio = config_values.get("CONFIG_ENABLE_TAL_AUDIO") == "y"
    adapter_sources = read_adapter_sources(platform_root, chip.name, config_values)
    board_name = facts.board
    check_board_directory(tuyaopen_root / "boards/JIELI", board_name)
    profile = AUDIO_PROFILES[chip.name]
    audio_config_source = audio_board_config_path(
        tuyaopen_root, board_name, config_values.get("CONFIG_ENABLE_AUDIO") == "y"
    )
    resolved_tuya_libs = _resolve_tuya_libs(tuya_libs)
    kws_enabled = (
        tal_audio and chip.name == "wl82"
        and (
            config_values.get("CONFIG_ENABLE_COMP_AI_MODE_WAKEUP") == "y"
            or config_values.get("CONFIG_ENABLE_COMP_AI_MODE_FREE") == "y"
        )
    )
    layout = flash_layout(config_values, facts)
    if header_dir is None or tuya_lib_dir is None:
        raise BuildError("TuyaOpen header and library directories are required")
    wrapper = render_makefile(
        chip=chip, adapter_sources=adapter_sources, features=features, camera=camera,
        config_values=config_values, tal_audio=tal_audio, kws_enabled=kws_enabled,
        profile=profile, dual_bank=dual_bank_enabled(config_values),
        adapter_include=platform_root / "tuyaos/tuyaos_adapter/include", tuyaopen_root=tuyaopen_root,
        header_dir=header_dir, tuya_lib_dir=tuya_lib_dir, tuya_libs=resolved_tuya_libs, platform_root=platform_root,
    )
    components = staging_input_components(
        sdk_root=sdk_root,
        tuyaopen_root=tuyaopen_root,
        platform_root=platform_root,
        chip=chip,
        board_name=board_name,
        board_facts=board_facts_digest(facts),
        features=','.join(features),
        audio_config_source=audio_config_source,
        header_dir=header_dir,
        tuya_lib_dir=tuya_lib_dir,
        tuya_libs=','.join(resolved_tuya_libs),
        adapter_source_selection="\n".join(adapter_sources),
        usb_cdc_log="y" if usb_cdc_log else "n",
    )
    vm_kib = int(config_values["CONFIG_JIELI_VM_KIB"])
    components["flash_mib"] = str(facts.memory.flash_mib)
    components["vm_kib"] = str(vm_kib)
    components["flash_layout"] = json.dumps((layout, dual_bank_enabled(config_values)))
    uart2_enabled = chip.name == "wl82" and config_values.get("CONFIG_ENABLE_JIELI_UART2") in TRUTHY
    components["uart2_enabled"] = str(uart2_enabled)
    media = None
    if camera or facts.display or config_values.get("CONFIG_ENABLE_MIPI_DSI") == "y":
        media = tuyaopen_root / "boards/JIELI" / board_name / "jieli_media.h"
        if not media.is_file():
            raise BuildError(f"Missing board media routing: {media}")
        components["media"] = _file_digest(media)
    components["camera_path"] = camera or ""
    if camera in ("spi", "dvp"):
        components["camera_options"] = json.dumps([
            config_values.get("CONFIG_JIELI_BOARD_CAMERA_" + key) for key in ("WIDTH", "HEIGHT", "FPS")
        ])
    if camera == "spi":
        components["camera_bus"] = json.dumps([config_values.get("CONFIG_JIELI_BOARD_IIC1_" + pin)
                                                for pin in ("SCL_PIN", "SDA_PIN")])
    components["makefile"] = hashlib.sha256(wrapper.encode()).hexdigest()
    require_local(staging_root)
    if staging_root.resolve().is_relative_to(sdk_root.resolve()):
        raise BuildError(f"Cannot stage inside the SDK: {staging_root}")
    vendor_board = sdk_root / chip.sdk_source_relative / chip.board_build_relative
    verify_sdk_inputs(vendor_board, chip.name)
    staged_media = staging_root / "build" / chip.sdk_source_relative / "tuyaos_adapter/include/jieli_media.h"
    media_current = not media or (staged_media.is_file() and _file_digest(staged_media) == components["media"])
    if (media_current and staging_tree_is_current(staging_root, staging_input_digest(**components))
            and _check_staged_files(staging_root, chip, wrapper, vendor_board)):
        yield staging_root / "build"
        return

    with staging_candidate(staging_root) as staging_root:
        build_root = staging_root / "build"
        vendor_root = sdk_root / chip.sdk_source_relative
        stage_sdk_inputs(sdk_root, build_root, chip)
        source_overlay_root = build_root / chip.sdk_source_relative
        stage_audio_sdk_sources(source_overlay_root, vendor_root, chip.name)
        board_file = source_overlay_root / chip.board_build_relative / "board.c"
        app_config_file = source_overlay_root / "apps/demo/demo_hello/include/app_config.h"
        # board_demo.h is the wl83 demo profile's board header; the wl82 demo has
        # none. Which SDK file carries which setting is a chip-layout fact.
        board_header = board_file.with_name("board_demo.h")
        if facts.display is not None and chip.name != "wl83":
            raise BuildError(
                f"{facts.board} declares a display panel, but the platform stages the "
                f"MIPI-DSI panel path only into the wl83 SDK"
            )
        if chip.name == "wl82":
            configure_board_memory(app_config_file, facts)
            if uart2_enabled and (facts.log_uart.port == 2 or
                                  (facts.service_uart and facts.service_uart.port == 2)):
                raise BuildError("WL82 UART2 is already used by logs or the service UART")
            configure_wl82_uarts(board_file, facts)
        else:
            if facts.service_uart is not None:
                raise BuildError("WL83 uses the native UART map; no separate service UART")
            configure_wl83_uart(board_file, board_header, facts.log_uart)
        # Only when the product asked for the power manager: without it the board
        # profile keeps the vendor's sleep-closed macro, and the firmware behaves
        # exactly as it did before this feature existed.
        #
        # The STA power mode is checked against the staged wifi_conf.c, because
        # that is the file that turns these macros into PSMode= - a sleep mask
        # alone leaves the station in CAM.
        if "power" in features:
            configure_lowpower(
                chip.name,
                app_config_file,
                board_header,
                wifi_conf=source_overlay_root / "apps/common/net/wifi_conf.c",
                compiler=resolve_tool_path(tool_dir, "clang") if tool_dir is not None else None,
                sdk_root=sdk_root,
            )
        configure_full_stack_app_config(app_config_file)
        configure_dual_bank_app_config(app_config_file, config_values)
        configure_flash_reserved_area(
            source_overlay_root / "cpu" / chip.cpu / "tools" / "isd_config_rule.c",
            layout, vm_kib,
        )
        if chip.name == "wl83":
            configure_usb_download_board_header(board_header, facts, usb_cdc_log)
            configure_board_memory(
                board_file.with_name("chip_cfg.h"),
                facts,
                ddr_config_file=board_header,
            )
            if facts.display is not None:
                configure_lcd_board_header(board_header, facts)
                # Standard tkl_mipi_dsi drives DSI/DMM directly from tdd_display_mipi,
                # so skip registering the vendor "lcd" device in board.c to prevent
                # lcd_early_init_task() from racing panel reset and DCS init.
            configure_wl83_video(app_config_file, board_header, facts.display is not None, camera)
        else:
            configure_usb_download_app_config(app_config_file, usb_cdc_log)
            if camera is not None:
                configure_wl82_camera(app_config_file, camera, config_values)
        # WL83's test devices are already disabled by the demo_hello profile.
        configure_board_startup(board_file, audio_config_source, chip.name, uart2_enabled)
        for name in ("jieli_board_init.h", "jieli_devices.inc"):
            shutil.copy2(platform_root / "tuyaos/entry" / name, board_file.parent)
        shutil.copytree(
            platform_root / "tuyaos" / "entry",
            source_overlay_root / "tuyaos" / "entry",
        )
        shutil.copytree(
            platform_root / "tuyaos/tuyaos_adapter",
            source_overlay_root / "tuyaos_adapter",
        )
        if media:
            shutil.copy2(media, source_overlay_root / "tuyaos_adapter/include/jieli_media.h")
        # JIELI vendors the utilities module inside the adapter, so the staged
        # vendor build copies this platform's own tree rather than the shared
        # tools/porting one.
        utilities_root = platform_root / "tuyaos" / "tuyaos_adapter" / "include" / "utilities"
        if utilities_root.is_dir():
            shutil.copytree(utilities_root, source_overlay_root / "tuya_utilities")

        write_staged_text(board_file.with_name("tuya.mk"), wrapper)
        # Recorded last, so a staging run that failed partway leaves no claim that
        # the tree is complete.
        yield build_root
        write_staging_state(staging_root, components)
