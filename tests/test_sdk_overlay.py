"""Safety contracts for the JieLi demo_hello integration."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.jieli_build.audio_profile import AUDIO_PROFILES
from tools.jieli_build.board_config import configure_board_startup, configure_flash_reserved_area
from tools.jieli_build.chip_profiles import resolve_chip
from tools.jieli_build.feature_map import KWS_LIBRARIES, feature_sources
from tools.jieli_build.errors import BuildError
from tools.jieli_build.makefile import render_makefile, verify_sdk_inputs
from tools.jieli_build.sdk_overlay import staging_input_components, staging_input_digest
from tools.jieli_build.staging_fs import require_local, staging_candidate


class OverlayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.board = self.root / "board.c"
        self.audio = self.root / "audio.h"
        self.audio.write_bytes(b"/* audio */")
        self.table = "REGISTER_DEVICES(device_table) = {\n"
        self.uart = '\t{"uart2", &uart_dev_ops, (void *)&uart2_data },\n'
        self.demo = self.table + self.uart + "};\ndevices_init();\n\tboard_power_init();\n"

    def test_uart_ownership_and_idempotence(self):
        for enabled in (True, False):
            self.board.write_text(self.demo)
            configure_board_startup(self.board, self.audio, "wl82", enabled)
            text = self.board.read_text()
            self.assertEqual(text.count(self.uart), int(not enabled))
            self.assertEqual(text.count("adc_init();"), 1)
            self.assertEqual(text.count('jieli_devices.inc'), 1)
            configure_board_startup(self.board, self.audio, "wl82", enabled)
            self.assertEqual(self.board.read_text(), text)

    def test_wl83_adc_once_after_startup(self):
        self.board.write_text(self.demo + "#if TCFG_ADKEY_ENABLE || TCFG_RTC_ENABLE\n    adc_init();\n#endif")
        configure_board_startup(self.board, self.audio, "wl83", False)
        text = self.board.read_text()
        self.assertEqual(text.count("adc_init();"), 1)
        self.assertLess(text.index("jieli_board_startup();"), text.index("adc_init();"))

    def test_missing_or_duplicate_anchor_leaves_file_intact(self):
        for token in (self.table, "devices_init();", self.uart, "\tboard_power_init();"):
            for count in (0, 2):
                text = self.demo.replace(token, token * count)
                self.board.write_text(text)
                with self.assertRaises(BuildError):
                    configure_board_startup(self.board, self.audio, "wl82", True)
                self.assertEqual(self.board.read_text(), text)

    def test_unknown_sdk(self):
        (self.root / "Makefile").write_text("all: download")
        with self.assertRaisesRegex(BuildError, "Makefile"):
            verify_sdk_inputs(self.root, "wl83")

    def test_audio_header_invalidates_cache_even_with_same_size_and_mtime(self):
        import os
        platform = Path(__file__).resolve().parents[1]

        def digest(header):
            with patch("tools.jieli_build.sdk_overlay._staged_vendor_fingerprint", return_value="constant"):
                inputs = staging_input_components(
                    sdk_root=self.root, tuyaopen_root=self.root, platform_root=platform,
                    chip=resolve_chip(chip_name="wl82"), board_name="Test", board_facts="fixed",
                    features="audio", audio_config_source=header, header_dir=None, tuya_lib_dir=None)
            return staging_input_digest(**inputs)

        before = digest(self.audio)
        stat = self.audio.stat()
        self.audio.write_bytes(b"/* AUDIO */")
        os.utime(self.audio, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertNotEqual(before, digest(self.audio))
        self.assertNotEqual(before, digest(None))
        self.board.write_text(self.demo)
        configure_board_startup(self.board, self.audio, "wl82", False)
        self.assertEqual((self.root / "tuya_board_audio_config.h").read_bytes(), self.audio.read_bytes())

    def test_failed_build_preserves_last_success(self):
        dest = self.root / "stage"
        with staging_candidate(dest) as candidate:
            (candidate / "elf").write_bytes(b"old")
        with self.assertRaises(BuildError):
            with staging_candidate(dest) as candidate:
                (candidate / "elf").write_bytes(b"partial")
                raise BuildError("link failed")
        self.assertEqual((dest / "elf").read_bytes(), b"old")
        self.assertFalse(candidate.exists())

    def test_redirected_output_rejected(self):
        with patch.object(Path, "resolve", return_value=self.root / "sdk"):
            with self.assertRaises(BuildError):
                require_local(self.root / "stage")

    def test_single_flash_block(self):
        rule = self.root / "isd_config_rule.c"
        anchor = "VM_LEN=32K;\nBTIF_ADR=AUTO; [vendor]\n"
        layout = (0x780000, 0x2000, 0x4000)
        rule.write_text(anchor)
        configure_flash_reserved_area(rule, layout)
        expected = rule.read_text()
        self.assertIn("TUYAOPEN_LEN=0x006000;", expected)
        configure_flash_reserved_area(rule, layout)
        self.assertEqual(rule.read_text(), expected)
        for text in ("", anchor * 2, expected * 2, "// TUYAOPEN_RESERVED_AREA_BEGIN\n" + anchor):
            rule.write_text(text)
            with self.assertRaises(BuildError):
                configure_flash_reserved_area(rule, layout)
            self.assertEqual(rule.read_text(), text)

    def test_wl83_isp_does_not_load_vendor_panel_calibration(self):
        for features in (["display"], ["display", "camera"], ["camera"]):
            with self.subTest(features=features):
                sources = feature_sources(features, chip_name="wl83")
                self.assertEqual(sources.count("apps/common/camera/isp_scenes.c"), 1)
                self.assertNotIn("apps/common/lcd/lcd_driver/lcd_scenes.c", sources)

    def test_external_makefile(self):
        for name, audio, kws in (
            ("wl82", False, False), ("wl82", True, True), ("wl83", False, False), ("wl83", True, False),
        ):
            profile = AUDIO_PROFILES[name]
            mk = render_makefile(
                chip=resolve_chip(chip_name=name), adapter_sources=[], features=[], camera=None,
                config_values={"CONFIG_ENABLE_MEDIA": "n", "CONFIG_ENABLE_AUDIO": "y"}, tal_audio=audio, kws_enabled=kws,
                profile=profile, dual_bank=False, adapter_include=self.root,
                tuyaopen_root=self.root, header_dir=self.root, tuya_lib_dir=self.root,
                tuya_libs=["libtuyaopen.a"], platform_root=self.root,
            )
            self.assertLess(mk.index("override c_SRC_FILES"), mk.index("include Makefile"))
            self.assertEqual(mk.count("jieli_app_entry.c"), 1)
            self.assertNotIn("app_main.c", mk)
            self.assertIn(".DEFAULT_GOAL := pre_build", mk)
            self.assertEqual("tal_cxx_shim.c" in mk, audio)
            self.assertEqual("jl_fft.c" in mk, kws)
            for archive in KWS_LIBRARIES:
                self.assertEqual(archive in mk, kws)
            for obj, flags in profile.per_file_flags:
                self.assertIn(f"{obj}: CFLAGS += {flags}", mk)
