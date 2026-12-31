"""Run from platform/JIELI with python -m unittest discover -s tests."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.jieli_build.board_config import configure_flash_reserved_area, flash_image_limit, flash_layout
from tools.jieli_build.board_facts import BoardFacts, LogUart, Memory, _parse_memory
from tools.jieli_build.errors import BuildError
from tools.jieli_build.sdk_overlay import _ignore_cpu_build_outputs


class FlashLayoutTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {
            "CONFIG_CHIP_CHOICE": "wl83",
            "CONFIG_JIELI_VM_KIB": "32",
            "CONFIG_JIELI_BOARD_FLASH_MIB": "8",
            "CONFIG_JIELI_BOARD_SDRAM_MIB": "16",
            "CONFIG_JIELI_BOARD_DUAL_BANK": "y",
            "CONFIG_JIELI_TUYAOPEN_BASE": "0x700000",
            "CONFIG_JIELI_KV_KEY_SIZE": "0x1000",
            "CONFIG_JIELI_KV_DATA_SIZE": "0x10000",
            "CONFIG_JIELI_UF_SIZE": "0x80000",
            "CONFIG_JIELI_RCD_SIZE": "0x30000",
            "CONFIG_JIELI_USER0_SIZE": "0x10000",
        }
        self.facts = BoardFacts("test", "", Memory(8, 16, False), LogUart(0, None, 115200), None, None)

    def test_default_and_nondefault(self):
        self.assertEqual(flash_layout(self.cfg, self.facts), (0x700000, 4096, 65536, 524288, 196608, 65536))
        self.assertEqual(flash_image_limit(self.cfg), 0x36C000)
        self.cfg["CONFIG_JIELI_TUYAOPEN_BASE"] = "0x600000"
        self.assertEqual(flash_image_limit(self.cfg), 0x2EC000)
        self.cfg["CONFIG_JIELI_BOARD_DUAL_BANK"] = "n"
        self.assertEqual(flash_image_limit(self.cfg), 0x5F8000)

    def test_invalid_base(self):
        for base in ("0", "0x8000", "0x9000", "0x600001", "0x100000000", "-4096", None):
            with self.subTest(base=base), self.assertRaises(BuildError):
                flash_layout(dict(self.cfg, CONFIG_JIELI_TUYAOPEN_BASE=base), self.facts)

    def test_individual_alignment_even_when_sum_aligned(self):
        self.cfg.update(CONFIG_JIELI_KV_KEY_SIZE="0x1800", CONFIG_JIELI_KV_DATA_SIZE="0xf800")
        with self.assertRaisesRegex(BuildError, "KV_KEY_SIZE"):
            flash_layout(self.cfg, self.facts)

    def test_every_partition_required(self):
        for symbol in (k for k in self.cfg if k.endswith("_SIZE")):
            for value in (0, -4096, "0x1001", "invalid", None, "0x100000000"):
                with self.subTest(symbol=symbol, value=value), self.assertRaises(BuildError):
                    flash_layout({**self.cfg, symbol: value}, self.facts)

    def test_vendor_tail_and_exact_fit(self):
        self.cfg["CONFIG_JIELI_USER0_SIZE"] = "0x3d000"
        flash_layout(self.cfg, self.facts)
        self.cfg["CONFIG_JIELI_USER0_SIZE"] = "0x3e000"
        with self.assertRaisesRegex(BuildError, "BTIF"):
            flash_layout(self.cfg, self.facts)

    def test_memory_profile_and_stale_board(self):
        self.assertEqual(_parse_memory(self.cfg).sdram_mib, 16)
        self.cfg["CONFIG_CHIP_CHOICE"] = "wl82"
        with self.assertRaisesRegex(BuildError, "SDRAM"):
            _parse_memory(self.cfg)
        self.cfg["CONFIG_JIELI_BOARD_SDRAM_MIB"] = "8"
        self.assertEqual(_parse_memory(self.cfg).sdram_mib, 8)
        with self.assertRaisesRegex(BuildError, "differs"):
            flash_layout(self.cfg, self.facts)
        self.cfg["CONFIG_JIELI_BOARD_FLASH_MIB"] = "3"
        with self.assertRaisesRegex(BuildError, "FLASH"):
            _parse_memory(self.cfg)

    def test_same_span_different_boundaries(self):
        old = flash_layout(self.cfg, self.facts)
        self.cfg.update(CONFIG_JIELI_UF_SIZE="0x70000", CONFIG_JIELI_RCD_SIZE="0x40000")
        new = flash_layout(self.cfg, self.facts)
        self.assertEqual(sum(old), sum(new))
        self.assertNotEqual(old, new)

    def test_hid_layout(self):
        self.cfg["CONFIG_JIELI_VM_KIB"] = "40"
        self.assertEqual(flash_image_limit(self.cfg), 0x36B000)
        for key, value in (("CONFIG_CHIP_CHOICE", "wl82"), ("CONFIG_JIELI_BOARD_DUAL_BANK", "n"),
                           ("CONFIG_JIELI_VM_KIB", "48")):
            with self.assertRaises(BuildError):
                flash_image_limit({**self.cfg, key: value})
        layout = flash_layout(self.cfg, self.facts)
        with tempfile.TemporaryDirectory() as directory:
            rule = Path(directory) / "isd_config_rule.c"
            rule.write_text("VM_LEN=32K;\nBTIF_ADR=AUTO;\n")
            for vm in (40, 40, 32):
                configure_flash_reserved_area(rule, layout, vm)
                self.assertIn(f"VM_LEN={vm}K;", rule.read_text())
            for marker in ("", "VM_LEN=32K;\nVM_LEN=40K;", "VM_LEN=64K;"):
                rule.write_text(marker+"\nBTIF_ADR=AUTO;\n")
                with self.assertRaises(BuildError):
                    configure_flash_reserved_area(rule, layout, 40)

    def test_rule_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "isd_config_rule.c"
            path.write_text("VM_LEN=32K;\nBTIF_ADR=AUTO;\n", encoding="utf-8")
            configure_flash_reserved_area(path, flash_layout(self.cfg, self.facts))
            self.cfg.update(CONFIG_JIELI_TUYAOPEN_BASE="0x600000", CONFIG_JIELI_UF_SIZE="0x40000")
            for _ in range(2):
                configure_flash_reserved_area(path, flash_layout(self.cfg, self.facts))
            rule = path.read_text(encoding="utf-8")
            self.assertEqual(rule.count("TUYAOPEN_ADR="), 1)
            self.assertIn("TUYAOPEN_ADR=0x600000;", rule)
            self.assertIn("TUYAOPEN_LEN=0x091000;", rule)
            self.assertIn("TUYAOPEN_OPT=1;", rule)

    @unittest.skipUnless(os.name == "nt", "Windows staging only")
    def test_raw_build_omits_optional_resource_packer(self):
        with patch.dict(os.environ, {"JIELI_POSTBUILD_CMD": ""}), patch("shutil.which") as which:
            which.return_value = None
            self.assertEqual(_ignore_cpu_build_outputs("cpu/wl83/tools", ["packres", "keep"]), {"packres"})
            which.return_value = "host-client"
            self.assertFalse(_ignore_cpu_build_outputs("cpu/wl83/tools", ["packres"]))
            which.return_value = None
            os.environ["JIELI_POSTBUILD_CMD"] = "custom"
            self.assertFalse(_ignore_cpu_build_outputs("cpu/wl83/tools", ["packres"]))

    @unittest.skipUnless(shutil.which("gcc"), "requires a host C compiler")
    def test_c_layout_matches_evaluated_values(self):
        adapter_include = Path(__file__).resolve().parents[1] / "tuyaos/tuyaos_adapter/include"
        self.cfg.update(CONFIG_JIELI_TUYAOPEN_BASE="0x600000", CONFIG_JIELI_KV_KEY_SIZE="0x2000")
        with tempfile.TemporaryDirectory() as directory:
            header = Path(directory) / "tuya_kconfig.h"
            # conf2h.py strips CONFIG_ from the project header.
            header.write_text("".join(
                f"#define {k[7:]} {v}\n" for k, v in self.cfg.items()
                if k.startswith("CONFIG_JIELI_") and v != "y"
            ), encoding="ascii")
            checks = ["#define JIELI_SELECTED_CHIP_WL83 1", "#define CONFIG_DOUBLE_BANK_ENABLE 1",
                      '#include "jieli/jieli_ota_layout.h"']
            base, *sizes = flash_layout(self.cfg, self.facts)
            for name, size in zip(("KV_KEY", "KV_DATA", "UF", "RCD", "USER0"), sizes):
                checks.append(f'_Static_assert(JIELI_{name}_START == {base}, "{name}");')
                base += size
            checks.append(f'_Static_assert(JIELI_OTA_IMAGE_MAX == {flash_image_limit(self.cfg)}, "OTA");')
            cmd = ["gcc", "-std=c11", "-fsyntax-only", "-I", str(adapter_include), "-I", directory, "-x", "c", "-"]
            subprocess.run(cmd, input="\n".join(checks), text=True, check=True)
