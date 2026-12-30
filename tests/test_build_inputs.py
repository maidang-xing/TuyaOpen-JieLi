"""Jieli build input contract. Run from platform/JIELI with unittest discover."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import build_example as hook
from tools.jieli_build.board_config import camera_path
from tools.jieli_build.build_plan import config_digest, parse_values, read_evaluated_config
from tools.jieli_build.errors import BuildError
from tools.jieli_build.feature_map import enabled_features
from tools.jieli_build.sdk_overlay import read_adapter_sources


PLATFORM = Path(__file__).resolve().parents[1]
ROOT = PLATFORM.parents[1]
CONVERTER = ROOT / "tools/kconfiglib/conf2h.py"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.build = Path(temp.name)
        self.config = self.build / hook.CONFIG_RELATIVE
        self.config.parent.mkdir()
        self.text = (
            'CONFIG_BOARD_CHOICE="Demo"\nCONFIG_BOARD_CHOICE_DEMO=y\n'
            'CONFIG_CHIP_CHOICE="wl83"\nCONFIG_JIELI_BOARD_IIC0_SCL_PIN=0\n'
            '# CONFIG_ENABLE_MIPI_CSI is not set\n'
        )
        self.config.write_bytes(self.text.encode())
        self.plan = dict(board="Demo", chip="wl83", config_digest=config_digest(self.config))

    def test_config_states_and_line_endings(self):
        self.config.write_bytes(self.text.replace("\n", "\r\n").encode())
        values = hook._verified_config(self.plan, self.build)
        self.assertEqual(values["CONFIG_ENABLE_MIPI_CSI"], "n")
        self.assertEqual(values["CONFIG_JIELI_BOARD_IIC0_SCL_PIN"], "0")
        self.assertNotIn("CONFIG_ENABLE_DMA2D", values)
        self.assertEqual(parse_values('KEY="a=b"\nCONFIG_OFF=n'), {"KEY": "a=b", "CONFIG_OFF": "n"})

    def test_plan_rejects_wrong_board_chip_and_missing_flag(self):
        for replacement in (dict(board="B"), dict(chip="wl82")):
            with self.assertRaises(BuildError):
                hook._verified_config({**self.plan, **replacement}, self.build)
        self.config.write_text(self.text.replace("DEMO=y", "DEMO=n"))
        self.plan["config_digest"] = config_digest(self.config)
        with self.assertRaisesRegex(BuildError, "not confirmed"):
            hook._verified_config(self.plan, self.build)

    def test_pin_change_invalidates_plan(self):
        before = hook._verified_config(self.plan, self.build)
        self.config.write_text(self.text.replace("PIN=0", "PIN=5"))
        after, digest = read_evaluated_config(self.config)
        self.assertNotEqual(before, after)
        with self.assertRaisesRegex(BuildError, "stale"):
            hook._verified_config(self.plan, self.build)
        self.plan["config_digest"] = digest
        self.assertEqual(hook._verified_config(self.plan, self.build), after)

    def test_wrong_project_paths(self):
        paths = dict(build_dir=self.build, config=self.config, open_root=ROOT, bin_output_dir=self.build / "bin")
        params = dict(OPEN_ROOT=str(ROOT), BIN_OUTPUT_DIR=str(self.build / "bin"),
                      OPEN_LIBS_DIR=str(self.build / "lib"), OPEN_HEADER_DIR=str(self.build / "include"))
        hook._verify_paths({"paths": paths}, params, self.build)
        for key in params:
            with self.subTest(key=key), self.assertRaises(BuildError):
                hook._verify_paths({"paths": paths}, {**params, key: "elsewhere"}, self.build)

    @unittest.skipUnless(CONVERTER.is_file(), "requires the TuyaOpen checkout")
    def test_real_conf2h_and_stale_header(self):
        header = self.build / "include/tuya_kconfig.h"
        header.parent.mkdir()
        subprocess.run([sys.executable, str(CONVERTER), "-c", str(self.config), "-o", str(header),
                        "-i", str(CONVERTER.with_name("config.h.in")), "-p", 'PLATFORM_BOARD:::"Demo"***'],
                       check=True)
        hook._verify_header(self.build, ROOT)
        text = header.read_text()
        self.assertIn("#define JIELI_BOARD_IIC0_SCL_PIN 0", text)
        self.assertIn("// CONFIG_ENABLE_MIPI_CSI is not set", text)
        self.config.write_text(self.text.replace("PIN=0", "PIN=3"))
        with self.assertRaisesRegex(BuildError, "tuya_kconfig.h"):
            hook._verify_header(self.build, ROOT)


class AdapterTests(unittest.TestCase):
    def test_camera_selection(self):
        csi = "CONFIG_ENABLE_BOARD_CAMERA_CSI2"
        dvp = "CONFIG_ENABLE_BOARD_CAMERA_DVP0"
        for values, expected in (({csi: "y"}, "wl83_csi2"), ({dvp: "y"}, "wl83_dvp0"),
                                 ({csi: "n", dvp: "n"}, None)):
            camera = camera_path(values)
            self.assertEqual(camera, expected)
            features = enabled_features(values, has_display=False, has_camera=camera is not None)
            self.assertEqual("camera" in features, expected is not None)
        with self.assertRaises(BuildError):
            camera_path({csi: "y", dvp: "y"})

    def test_adapter_gates(self):
        manifest = PLATFORM / "tuyaos/tuyaos_adapter/adapter_sources.txt"
        values = {key: "n" for key in manifest.read_text().split() if key.startswith("CONFIG_")}
        values["CONFIG_ENABLE_DISPLAY"] = "y"
        for name in ("MIPI_CSI", "MIPI_DSI", "DMA2D", "DVP"):
            key = "CONFIG_ENABLE_" + name
            source = "src/driver/tkl_" + name.lower() + ".c"
            self.assertNotIn(source, read_adapter_sources(PLATFORM, "wl83", values))
            self.assertIn(source, read_adapter_sources(PLATFORM, "wl83", {**values, key: "y"}))
        del values["CONFIG_ENABLE_SPI"]
        with self.assertRaisesRegex(BuildError, "CONFIG_ENABLE_SPI"):
            read_adapter_sources(PLATFORM, "wl83", values)
