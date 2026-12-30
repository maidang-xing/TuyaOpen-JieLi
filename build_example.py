#!/usr/bin/env python3
"""Build and package a TuyaOpen example with a Jieli chip SDK.

The build phase consumes the plan CMake resolved during configure
(``<build-dir>/cache/jieli/build_plan.json``) instead of resolving the chip, the
SDK and the toolchain a second time. Configure and build run in different
processes at different moments, so every value the plan asserts is re-checked
against this host before it is used, and a plan that no longer describes this
build fails loudly instead of falling back to an independent resolution.
"""

from __future__ import annotations

import json
import os
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional

from platform_flash_bridge import build_lock, invalidate_ota
from tools.jieli_build.board_config import flash_image_limit
from tools.jieli_build.build_plan import (
    parse_config as parse_build_params,
    read_evaluated_config,
    resolve_board,
)
from tools.jieli_build.chip_profiles import JIELI_CHIPS, PLATFORM_ROOT, resolve_sdk_root
from tools.jieli_build.errors import BuildError
from tools.jieli_build.packaging import find_qio_artifact, run_postbuild, tuya_qio_name
from tools.jieli_build.staging_fs import require_local
from tools.jieli_build.sdk_overlay import build_make_command, clean_staging_tree, create_staging_tree
from tools.jieli_build.toolchain import resolve_tool_path


# The plan and the evaluated config it digests both live under the CMake binary
# directory. The build hook is handed <binary-dir>/build, so both are one level
# up from the parameter directory it receives.
PLAN_RELATIVE = Path("cache") / "jieli" / "build_plan.json"
CONFIG_RELATIVE = Path("cache") / "using.config"

# What this consumer understands. Deliberately not imported from build_plan: a
# handshake that reads the producer's own constants would accept a producer that
# moved ahead of this consumer without a single line changing here.
SUPPORTED_PLAN_SCHEMA_VERSIONS = (1,)
SUPPORTED_PLAN_PROTOCOL_VERSIONS = (1,)
PLAN_PLATFORM = "JIELI"

# The plan tool paths this consumer reads by name. The build only needs the
# compiler itself and the objdump it exports to the vendor Makefile; the
# archiver and ranlib are CMake's business.
CONSUMED_PLAN_TOOLS = ("c_compiler", "objdump")


def _same_path(left: object, right: object) -> bool:
    """Compare two paths the way the plan records them, not as strings.

    canonical_path resolves a path before rendering a plan field, so a value
    that names the same directory through a symlink or a relative segment would
    not compare equal to it as text. Resolve both sides, and let Path's own
    comparison apply the host's case and separator rules.
    """
    try:
        return Path(str(left)).resolve() == Path(str(right)).resolve()
    except OSError:
        return False


def _is_within(path: Path, root: Path) -> bool:
    """Whether path is root itself or lives underneath it, or within the toolchain distribution."""
    try:
        resolved_path = Path(path).resolve()
        resolved_root = Path(root).resolve()
        return (
            resolved_path.is_relative_to(resolved_root)
            or resolved_path.is_relative_to(resolved_root.parent.parent)
            or Path(path).is_relative_to(Path(root))
        )
    except OSError:
        return False


def _plan_versions(plan: Mapping[str, Any], plan_path: Path) -> None:
    schema = plan.get("schema_version")
    if schema not in SUPPORTED_PLAN_SCHEMA_VERSIONS:
        raise BuildError(
            f"build plan {plan_path} has schema_version {schema!r}; this build "
            f"reads {list(SUPPORTED_PLAN_SCHEMA_VERSIONS)}. The configure step "
            f"wrote a plan this build cannot read; re-run configure."
        )
    protocol = plan.get("protocol_version")
    if protocol not in SUPPORTED_PLAN_PROTOCOL_VERSIONS:
        raise BuildError(
            f"build plan {plan_path} has protocol_version {protocol!r}; this "
            f"build speaks {list(SUPPORTED_PLAN_PROTOCOL_VERSIONS)}. The configure "
            f"step wrote a plan this build cannot read; re-run configure."
        )
    platform = plan.get("platform")
    if platform != PLAN_PLATFORM:
        raise BuildError(
            f"build plan {plan_path} is not a {PLAN_PLATFORM} plan: expected "
            f"platform {PLAN_PLATFORM!r}, found {platform!r}"
        )


def _plan_selection(plan: Mapping[str, Any], params: Mapping[str, str]) -> None:
    """The generated parameters and the plan must name the same build."""
    chip_choice = params.get("CONFIG_CHIP_CHOICE", "").strip()
    if chip_choice != plan.get("chip"):
        raise BuildError(
            f"build parameters and build plan disagree on the chip: "
            f"CONFIG_CHIP_CHOICE is {chip_choice!r}, the plan resolved "
            f"{plan.get('chip')!r}. The plan is stale; re-run configure."
        )
    board_choice = params.get("CONFIG_BOARD_CHOICE", "").strip()
    if board_choice != plan.get("board"):
        raise BuildError(
            f"build parameters and build plan disagree on the board: "
            f"CONFIG_BOARD_CHOICE is {board_choice!r}, the plan resolved "
            f"{plan.get('board')!r}. The plan is stale; re-run configure."
        )


def _verify_paths(plan: Mapping[str, Any], params: Mapping[str, str], build_dir: Path) -> None:
    paths = plan.get("paths")
    expected = {
        "build_dir": build_dir,
        "config": build_dir / CONFIG_RELATIVE,
        "open_root": params.get("OPEN_ROOT"),
        "bin_output_dir": params.get("BIN_OUTPUT_DIR"),
    }
    for key, path in expected.items():
        if not path or not isinstance(paths, dict) or not _same_path(paths.get(key), path):
            raise BuildError(f"build plan paths.{key} disagrees with this build; re-run configure")
    headers = params.get("OPEN_HEADER_DIR", "").strip().replace("\\", "/")
    first = (build_dir / "include").as_posix()
    if not _same_path(headers[:len(first)], first) or headers[len(first):len(first)+1].strip():
        raise BuildError("OPEN_HEADER_DIR must start with this build's include directory")
    if not _same_path(params.get("OPEN_LIBS_DIR"), build_dir / "lib"):
        raise BuildError("OPEN_LIBS_DIR must point to this build's library directory")


def _verify_header(build_dir: Path, open_root: Path) -> None:
    """Compare the evaluated section using TuyaOpen's own conversion rules."""
    header = build_dir / "include" / "tuya_kconfig.h"
    converter = open_root / "tools" / "kconfiglib" / "conf2h.py"
    if not header.is_file() or not converter.is_file():
        raise BuildError("Missing tuya_kconfig.h or conf2h.py; re-run configure")
    # Omit the template and CMake version metadata. Never rewrite a header
    # after TuyaOpen has already compiled its libraries against it.
    with tempfile.TemporaryDirectory() as temp:
        body = Path(temp) / "config.h"
        runpy.run_path(str(converter))["conf2h"]([build_dir / CONFIG_RELATIVE], body, "")
        expected = body.read_text(encoding="utf-8")
    if not expected.strip() or expected not in header.read_text(encoding="utf-8"):
        raise BuildError("tuya_kconfig.h disagrees with using.config; regenerate the project configuration")


def _verified_config(plan: Mapping[str, Any], build_dir: Path) -> dict[str, str]:
    """Reject a plan resolved against a different evaluated config."""
    config_path = build_dir / CONFIG_RELATIVE
    if not config_path.is_file():
        raise BuildError(f"evaluated config is missing: expected {config_path}")
    recorded = plan.get("config_digest")
    values, current = read_evaluated_config(config_path)
    if recorded != current:
        raise BuildError(
            f"build plan is stale: {config_path} changed after the plan was "
            f"resolved. Plan config_digest {recorded}, current config digest "
            f"{current}. Re-run configure."
        )
    if resolve_board(values) != plan["board"] or values.get("CONFIG_CHIP_CHOICE") != plan["chip"]:
        raise BuildError("Evaluated board or chip disagrees with the build plan; re-run configure")
    return values


def _required_plan_path(plan: Mapping[str, Any], key: str) -> Path:
    """Read a plan path field, refusing an absent or empty one.

    An empty string would otherwise resolve to the working directory and be
    reported as a probe failure somewhere further along.
    """
    value = plan.get(key)
    if not value:
        raise BuildError(f"build plan is missing the {key} path: found {value!r}")
    return Path(str(value))


def _plan_locations(plan: Mapping[str, Any], env: Mapping[str, str]) -> None:
    """Back up the SDK and toolchain the plan names before trusting them."""
    chip = JIELI_CHIPS.get(plan.get("chip"))
    if chip is None:
        raise BuildError(f"Unknown SDK chip: {plan.get('chip')!r}")
    checkout = resolve_sdk_root(env, chip_name=chip.name)
    if not _same_path(_required_plan_path(plan, "sdk_checkout_root"), checkout) or not _same_path(
        _required_plan_path(plan, "sdk_source_root"), checkout / chip.sdk_source_relative
    ):
        raise BuildError("JIELI_SDK_ROOT changed since configure. Reconfigure before building.")

    toolchain_root = _required_plan_path(plan, "toolchain_root")
    if not toolchain_root.is_dir():
        raise BuildError(
            f"build plan field toolchain_root does not name a directory: expected "
            f"an existing toolchain root, found {toolchain_root}"
        )
    tools = plan.get("tools") or {}
    for name in CONSUMED_PLAN_TOOLS:
        tool = tools.get(name)
        if not tool or not Path(str(tool)).is_file():
            raise BuildError(
                f"build plan field toolchain_root {toolchain_root} does not provide "
                f"its {name}: plan field tools.{name} is {tool!r}"
            )
    compiler = Path(str(tools["c_compiler"]))
    if not _is_within(compiler, toolchain_root):
        raise BuildError(
            f"build plan field toolchain_root {toolchain_root} does not contain its "
            f"c_compiler: plan field tools.c_compiler is {str(compiler)}"
        )


def _load_build_inputs(
    param_dir: Path,
    params: Mapping[str, str],
    environ: Optional[Mapping[str, str]] = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Load the plan CMake resolved for this build and prove it still applies.

    Reject a stale plan if the SDK selected at configure time has changed.
    """
    env = os.environ if environ is None else environ
    param_dir = Path(param_dir)
    build_dir = param_dir.parent
    plan_path = build_dir / PLAN_RELATIVE
    if not plan_path.is_file():
        raise BuildError(f"Missing build plan {plan_path}. Reconfigure before building.")
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BuildError(f"build plan is not readable JSON: {plan_path}: {exc}") from exc
    if not isinstance(plan, dict):
        raise BuildError(f"build plan is not a JSON object: {plan_path}")

    _plan_versions(plan, plan_path)
    _plan_selection(plan, params)
    _verify_paths(plan, params, build_dir)
    values = _verified_config(plan, build_dir)
    _plan_locations(plan, env)
    _verify_header(build_dir, Path(params["OPEN_ROOT"]))
    return plan, values


def load_build_plan(param_dir: Path, params: Mapping[str, str], environ=None) -> dict[str, Any]:
    """Keep plan-only callers on the same validation path as the build."""
    return _load_build_inputs(param_dir, params, environ)[0]


def _run(command: list[str], cwd: Path, env: dict[str, str]) -> None:
    print(f"[JIELI] run: {shlex.join(command)}")
    result = subprocess.run(command, cwd=cwd, env=env, check=False)
    if result.returncode != 0:
        raise BuildError(f"command failed with exit code {result.returncode}: {command[0]}")


def _ensure_sufficient_nofile() -> None:
    """Ensure sufficient file descriptors for Jieli LTO link on Linux."""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = min(8192, hard)
        if soft < target:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
    except Exception:
        pass


def build(param_dir: Path, params: dict[str, str]) -> Path:
    _ensure_sufficient_nofile()
    plan, config_values = _load_build_inputs(param_dir, params)
    # The plan validated the chip against the profile table, so the layout facts
    # the staging hooks need come from that same table, never from the plan.
    chip = JIELI_CHIPS[plan["chip"]]
    os.environ["JIELI_CHIP"] = chip.name
    sdk_root = Path(plan["sdk_checkout_root"])
    tool_dir = Path(plan["toolchain_root"])
    tuyaopen_root = Path(params.get("OPEN_ROOT", ""))
    if not tuyaopen_root.is_dir():
        raise BuildError("OPEN_ROOT is missing from build parameters")
    output_dir_text = params.get("BIN_OUTPUT_DIR", "").strip()
    if not output_dir_text:
        raise BuildError("BIN_OUTPUT_DIR is missing from build parameters")
    output_dir = Path(output_dir_text)
    staging_root = output_dir.parent / "jieli-staging"
    header_dir = param_dir.parent / "include"
    tuya_lib_dir = Path(params["OPEN_LIBS_DIR"])
    tuya_libs = tuple(
        lib if (lib.startswith("lib") and lib.endswith(".a")) else f"lib{lib}.a"
        for lib in params.get("PLATFORM_NEED_LIBS", "").split()
    )
    require_local(output_dir)
    if output_dir.resolve() != (param_dir.parent / "bin").resolve() or output_dir.resolve().is_relative_to(sdk_root.resolve()):
        raise BuildError(f"Unexpected Jieli output directory: {output_dir}")
    with create_staging_tree(
        sdk_root,
        staging_root,
        tuyaopen_root,
        header_dir,
        tuya_lib_dir=tuya_lib_dir,
        tuya_libs=tuya_libs or None,
        platform_root=PLATFORM_ROOT,
        chip=chip,
        config_values=config_values,
        # The staging step runs the chip toolchain's preprocessor to prove the
        # profile it just wrote really selects the station's power mode.
        tool_dir=tool_dir,
    ) as build_root:
        # The vendor Makefile builds serially at -j1, which leaves most cores idle
        # on the ~130 vendor objects every staging rebuild has to recompile. Default
        # to 8 jobs; JIELI_BUILD_JOBS still overrides it per build.
        jobs = max(1, int(os.environ.get("JIELI_BUILD_JOBS", "8")))
        env = os.environ.copy()
        vendor_source_root = sdk_root / chip.sdk_source_relative
        inherited_path = env.get("PATH", "").split(os.pathsep)
        if os.name == "nt":
            # GnuWin32 make picks sh.exe as its recipe shell when one is on PATH.
            # That shell mangles the Windows paths interpolated by the vendor
            # Makefile; remove those entries so make falls back to cmd.exe.
            inherited_path = [
                entry
                for entry in inherited_path
                if entry and not os.path.exists(os.path.join(entry, "sh.exe"))
            ]
        env["PATH"] = os.pathsep.join(
            (str(tool_dir), str(vendor_source_root / "tools/utils"), *inherited_path)
        )
        # objdump is the one tool path the plan records, so take it from there; the
        # plan does not record objsizedump, so it is still picked by alias inside
        # the toolchain root the plan named.
        env["OBJDUMP"] = str(Path(plan["tools"]["objdump"]))
        env["OBJSIZEDUMP"] = str(resolve_tool_path(tool_dir, "objsizedump"))

        command = build_make_command(build_root, tool_dir, jobs, chip)
        _run(command, build_root, env)

        tools_dir = build_root / chip.sdk_source_relative / chip.tools_relative
        elf = build_root / chip.sdk_source_relative / chip.elf_relative
        if not elf.is_file() or elf.stat().st_size == 0:
            raise BuildError(f"Jieli linker did not produce {elf}")

        run_postbuild(build_root, tool_dir, env, chip)
        package = find_qio_artifact(tools_dir)
        if package.name == "app.bin":
            limit = flash_image_limit(config_values)
            size = package.stat().st_size
            if size > limit:
                raise BuildError(f"Raw application ({size} bytes) exceeds flash layout limit ({limit} bytes)")

        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir / tuya_qio_name(config_values)
        require_local(output)
        if output.parent != output_dir:
            raise BuildError(f"Invalid Jieli artifact name: {output.name}")
        with tempfile.NamedTemporaryFile(dir=output_dir, delete=False) as stream:
            pending = Path(stream.name)
        try:
            shutil.copyfile(package, pending)
            pending.replace(output)
            invalidate_ota(output)
        finally:
            pending.unlink(missing_ok=True)
    print(f"[JIELI] artifact: {output}")
    return output


def clean(param_dir: Path, params: dict[str, str]) -> None:
    """Remove only generated bridge outputs, without shelling into the SDK."""
    del params
    staging_root = param_dir.parent / "jieli-staging"
    if staging_root.is_dir():
        clean_staging_tree(staging_root)
        print(f"[JIELI] removed staging tree: {staging_root}")


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[2] not in ("build", "clean"):
        print(f"usage: {argv[0]} <build-param-dir> <build|clean>", file=sys.stderr)
        return 2
    try:
        param_dir = Path(argv[1])
        param_file = param_dir / "build_param.config"
        params = parse_build_params(param_file)
        with build_lock(param_dir.parent):
            if argv[2] == "clean":
                clean(param_dir, params)
            else:
                build(param_dir, params)
    except (BuildError, OSError, ValueError) as exc:
        print(f"[JIELI] build failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
