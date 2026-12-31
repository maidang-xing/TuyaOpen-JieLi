"""SDK checkout, source and staged tool directory contracts."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import build_example
import platform_flash_bridge as bridge
from tools.jieli_build.chip_profiles import JIELI_CHIPS, PLATFORM_ROOT, resolve_sdk_root
from tools.jieli_build.errors import BuildError


class SdkPaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project/platform/JIELI"
        self.root.mkdir(parents=True)

    @staticmethod
    def sdk(root, chip):
        source = root / ("sdk" if chip == "wl83" else ".")
        board = source / "apps/demo/demo_hello/board" / chip
        board.mkdir(parents=True)
        (board / "Makefile").touch()
        return source

    def test_old_wl82_locations_are_not_searched(self):
        for parent in (self.root, self.root.parents[2]):
            self.sdk(parent / "AC79_AIoT_SDK", "wl82")
        with self.assertRaisesRegex(BuildError, "JIELI_SDK_ROOT"):
            resolve_sdk_root({}, self.root, "wl82")

    def test_checkout_and_override(self):
        for chip, name in (("wl82", "AC79_AIoT_SDK"), ("wl83", "AC792_SDK")):
            with self.subTest(chip=chip):
                root = self.root / "chip" / chip / name
                self.sdk(root, chip)
                self.assertEqual(resolve_sdk_root({}, self.root, chip), root)
                custom = self.root / ("external sdk " + chip)
                self.sdk(custom, chip)
                for value in (str(custom), custom.name):
                    self.assertEqual(resolve_sdk_root({"JIELI_SDK_ROOT": value}, self.root, chip), custom)
                for invalid in (custom / "sdk", self.root / "missing"):
                    with self.assertRaisesRegex(BuildError, chip):
                        resolve_sdk_root({"JIELI_SDK_ROOT": str(invalid)}, self.root, chip)

    def test_stale_plan_rejected(self):
        root = self.root / "external"
        source = self.sdk(root, "wl83")
        other = self.root / "other"
        self.sdk(other, "wl83")
        plan = dict(chip="wl83", sdk_checkout_root=str(root), sdk_source_root=str(source))
        with self.assertRaisesRegex(BuildError, "Reconfigure"):
            build_example._plan_locations(plan, {"JIELI_SDK_ROOT": str(other)})
        plan["sdk_source_root"] = str(root)
        with self.assertRaisesRegex(BuildError, "Reconfigure"):
            build_example._plan_locations(plan, {"JIELI_SDK_ROOT": str(root)})

    @unittest.skipUnless(shutil.which("cmake"), "requires cmake")
    def test_cmake_uses_checkout_override(self):
        script = self.root / "test.cmake"
        output = self.root / "source.txt"
        script.write_text(f'include("{PLATFORM_ROOT.as_posix()}/sdk_root.cmake")\n'
                          f'file(WRITE "{output.as_posix()}" "${{JIELI_SDK_SOURCE_ROOT}}")\n')
        for chip in JIELI_CHIPS:
            root = self.root / ("external sdk " + chip)
            source = self.sdk(root, chip)
            command = ["cmake", f"-DTOS_PYTHON={sys.executable}", f"-DCONFIG_CHIP_CHOICE={chip}",
                       "-P", str(script)]
            for selected in (root, root / "missing"):
                result = subprocess.run(command, env=dict(os.environ, JIELI_SDK_ROOT=str(selected)),
                                        capture_output=True, timeout=60)
                if selected == root:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(Path(output.read_text(encoding="utf-8")), source)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"JIELI_SDK_ROOT", result.stderr)

    def test_flash_uses_image_staging_only(self):
        image = self.root / "bin/image.bin"
        image.parent.mkdir()
        image.touch()
        for chip, relative in (("wl82", "cpu/wl82/tools"), ("wl83", "sdk/cpu/wl83/tools")):
            tools = self.root / "jieli-staging/build" / relative
            with self.assertRaises(bridge.StagingLookupError):
                bridge._default_flash_command(image, chip)
            tools.mkdir(parents=True)
            (tools / "isd_config.ini").touch()
            self.assertEqual(bridge._staging_tools_dir(image, chip), tools)
