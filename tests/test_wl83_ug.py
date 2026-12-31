"""Check OTA publication without starting a downloader."""

import json
import struct
import tempfile
import unittest
from pathlib import Path

from wl83_fixture import embedded_ug, normal_ug
from unittest.mock import Mock, patch

import platform_flash_bridge as bridge

from platform_flash_bridge import _ota_snapshot, _publish_ota_artifacts, cloud_ug


class UpgradeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.tools = root / "build/sdk/cpu/wl83/tools"
        self.tools.mkdir(parents=True)
        self.ini = self.tools / "isd_config.ini"
        self.image = root / "demo_QIO_1.bin"
        self.layout = [0x700000, 4096, 65536, 524288, 196608, 65536]
        self.state = root / ".jieli-staging-state.json"
        self.raw = embedded_ug()
        self.prepare(40)

    def prepare(self, vm):
        self.ini.write_text(f"VM_LEN={vm}K;\nFLASH_SIZE=8M;\nBR22_TWS_DB=YES;\n"
                            "TUYAOPEN_ADR=0x700000;\nTUYAOPEN_LEN=0xD1000;\nTUYAOPEN_OPT=1;\n")
        self.state.write_text(json.dumps({"version": 3, "components": {
            "board": "demo", "flash_mib": "8", "chip": "wl83", "vm_kib": str(vm), "flash_layout": json.dumps([self.layout, True])}}))

    def test_cross_chip_ug(self):
        wl82 = self.state.parent / "build/cpu/wl82/tools"
        normal = normal_ug()
        with patch.object(bridge, "_check_layout", return_value=b"") as layout:
            with self.assertRaises(ValueError):
                cloud_ug(wl82, self.raw)
            with self.assertRaises(ValueError):
                cloud_ug(self.tools, normal)
            with self.assertRaises(ValueError):
                cloud_ug(wl82, normal[:-1])
            layout.assert_not_called()
            self.assertEqual(cloud_ug(wl82, normal), normal)

    def test_wl83_windows_download_profile(self):
        (self.tools / "isd_download.exe").touch()
        with patch.object(bridge, "_staging_tools_dir", return_value=self.tools), \
                patch.dict("os.environ", {"JIELI_USE_PY_FLASHER": ""}), \
                patch.object(bridge.os, "name", "nt"):
            command, _ = bridge._default_flash_command(self.image, "wl83")
            self.assertEqual(command[command.index("-res")+1:command.index("-reboot")], ["cfg", "stream.bin"])
            self.assertEqual(command[command.index("-update_files")+1], "embedded")
            self.ini.write_text("BR22_TWS_DB=NO;\n")
            command, _ = bridge._default_flash_command(self.image, "wl83")
            self.assertNotIn("-update_files", command)

    def test_reject_normal_truncated_and_inconsistent_embedded_ug(self):
        for offset in (4, 8, 16, 36, 40, 48, 68, 72, 80):
            damaged = bytearray(self.raw)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                cloud_ug(self.tools, bytes(damaged))
        for bad in (self.raw[:96], self.raw[:-1], self.raw[:64] + self.raw[96:]):
            with self.assertRaises(ValueError):
                cloud_ug(self.tools, bad)

    def test_bank_limit_before_layout_prefix(self):
        for chip, vm in (("wl83", 32), ("wl83", 40), ("wl82", 32)):
            with self.subTest(chip=chip, vm=vm):
                self.tools = self.state.parent / bridge._staged_tools_path(chip)
                self.tools.mkdir(parents=True, exist_ok=True)
                self.ini = self.tools / "isd_config.ini"
                self.prepare(vm)
                self.state.write_text(self.state.read_text().replace("wl83", chip))
                limit = 0x37C000 if chip == "wl82" else (0x36C000 if vm == 32 else 0x36B000)
                package = normal_ug if chip == "wl82" else embedded_ug
                raw = package(limit)
                self.assertTrue(cloud_ug(self.tools, raw).endswith(raw))
                with self.assertRaisesRegex(ValueError, "bank capacity"):
                    cloud_ug(self.tools, package(limit + 1))

    def test_legacy_and_hid(self):
        with self.assertRaises(ValueError):
            cloud_ug(self.tools, self.raw[:31])
        wrapped = cloud_ug(self.tools, self.raw)
        self.assertEqual(wrapped, struct.pack("<4sHH6I", b"TJL1", 8, 40, *self.layout)+self.raw)
        self.prepare(32)
        self.assertEqual(cloud_ug(self.tools, self.raw), self.raw)
        self.state.unlink()
        with self.assertRaises(FileNotFoundError):
            cloud_ug(self.tools, self.raw)

    def test_repartitioned_legacy_vm(self):
        self.layout[3:5] = [0x70000, 0x40000]
        self.prepare(32)
        expected = struct.pack("<4sHH6I", b"TJL1", 8, 32, *self.layout)
        self.assertEqual(cloud_ug(self.tools, self.raw), expected + self.raw)
        self.ini.write_text(self.ini.read_text().replace("0xD1000", "0xD2000"))
        with self.assertRaises(ValueError):
            cloud_ug(self.tools, self.raw)

    def test_staging_version(self):
        self.state.write_text(self.state.read_text().replace('"version": 3', '"version": 2'))
        with self.assertRaisesRegex(ValueError, "stale staging"):
            cloud_ug(self.tools, self.raw)

    def test_stale_layout(self):
        for old, new in (("40K", "32K"), ("YES", "NO"), ("0xD1000", "0xD2000")):
            self.prepare(40)
            self.ini.write_text(self.ini.read_text().replace(old, new))
            with self.assertRaises(ValueError):
                cloud_ug(self.tools, self.raw)
        self.prepare(40)
        with self.assertRaises(ValueError):
            cloud_ug(self.tools, b"bad package")
        self.state.unlink()
        with self.assertRaises(FileNotFoundError):
            cloud_ug(self.tools, self.raw)

    def _config(self):
        cfg = {"CONFIG_CHIP_CHOICE": "wl83", "CONFIG_BOARD_CHOICE": "demo",
               "CONFIG_JIELI_BOARD_DUAL_BANK": True, "CONFIG_JIELI_BOARD_FLASH_MIB": "8",
               "CONFIG_JIELI_VM_KIB": "40"}
        for name, value in zip(("TUYAOPEN_BASE", "KV_KEY_SIZE", "KV_DATA_SIZE", "UF_SIZE",
                                "RCD_SIZE", "USER0_SIZE"), self.layout):
            cfg["CONFIG_JIELI_" + name] = hex(value)
        return cfg

    def test_downloader_cannot_disable_preflight(self):
        self.image.write_bytes(b"same")
        (self.tools / "app.bin").write_bytes(b"same")
        for old, new in (("YES", "NO"), ("8M", "16M"), ("OPT=1", "OPT=0"), ("8M;", "8M;\nFLASH_SIZE=8M;")):
            self.prepare(40)
            self.ini.write_text(self.ini.read_text().replace(old, new))
            with self.subTest(new=new), patch.dict("os.environ", {"JIELI_FLASH_CMD": ""}), \
                    patch.object(bridge, "_default_flash_command", return_value=(["fake"], self.tools)), \
                    patch.object(bridge.subprocess, "run") as run:
                result = bridge.platform_flash(using_data=self._config(), binfile=str(self.image),
                                               port="", baud=0, boards_root="", logger=Mock())
                self.assertFalse(result["success"])
                run.assert_not_called()

    def test_current_board_and_split_must_match(self):
        cfg = self._config()
        self.assertEqual(bridge._check_layout(self.tools, cfg)[:4], b"TJL1")
        for patch_cfg in ({"CONFIG_BOARD_CHOICE": "other"}, {"CONFIG_CHIP_CHOICE": "wl82"},
                          {"CONFIG_JIELI_BOARD_FLASH_MIB": "16"}, {"CONFIG_JIELI_BOARD_DUAL_BANK": "n"},
                          {"CONFIG_JIELI_UF_SIZE": "0x70000", "CONFIG_JIELI_RCD_SIZE": "0x40000"}):
            with self.assertRaises(ValueError):
                bridge._check_layout(self.tools, {**cfg, **patch_cfg})

    def test_wl82_single_bank(self):
        tools = self.state.parent / "build/cpu/wl82/tools"
        tools.mkdir(parents=True)
        self.prepare(32)
        (tools / self.ini.name).write_text(self.ini.read_text().replace("BR22_TWS_DB=YES;", ""))
        state = json.loads(self.state.read_text())
        state["components"].update(chip="wl82", flash_layout=json.dumps([self.layout, False]))
        self.state.write_text(json.dumps(state))
        cfg = self._config()
        cfg.update(CONFIG_CHIP_CHOICE="wl82", CONFIG_JIELI_VM_KIB="32")
        del cfg["CONFIG_JIELI_BOARD_DUAL_BANK"]
        self.assertEqual(bridge._check_layout(tools, cfg), b"")
        cfg["CONFIG_BOARD_CHOICE"] = "stale"
        with self.assertRaises(ValueError):
            bridge._check_layout(tools, cfg)

    def test_missing_fresh_upgrade_is_not_success(self):
        def recovery_only(*args, **kwargs):
            (self.tools / "jl_isd.ufw").write_bytes(b"partial")
            return Mock(returncode=0)

        self.image.write_bytes(b"same")
        (self.tools / "app.bin").write_bytes(b"same")
        old = [self.image.with_name(f"demo_{tag}_1.bin") for tag in ("UA", "UG")]
        for path in old:
            path.write_bytes(b"old")
        with patch.dict("os.environ", {"JIELI_FLASH_CMD": ""}), \
                patch.object(bridge, "_default_flash_command", return_value=(["fake", "-update_files"], self.tools)), \
                patch.object(bridge.subprocess, "run", side_effect=recovery_only):
            result = bridge.platform_flash(using_data=self._config(), binfile=str(self.image),
                                           port="", baud=0, boards_root="", logger=Mock())
            self.assertFalse(result["success"])
            self.assertIn("fresh UG", result["message"])
            self.assertFalse(any(path.exists() for path in old))
            self.assertEqual(self.image.read_bytes(), b"same")

    def test_wrong_image_stops_before_upload(self):
        self.image.write_bytes(b"older firmware")
        (self.tools / "app.bin").write_bytes(b"newer firmware")
        with patch.dict("os.environ", {"JIELI_FLASH_CMD": ""}), \
                patch.object(bridge, "_default_flash_command", return_value=(["fake"], self.tools)), \
                patch.object(bridge.subprocess, "run") as run:
            result = bridge.platform_flash(using_data={"CONFIG_CHIP_CHOICE": "wl83"}, binfile=str(self.image),
                                           port="", baud=0, boards_root="", logger=Mock())
            self.assertFalse(result["success"])
            self.assertIn("QIO", result["message"])
            run.assert_not_called()

    def test_second_output_failure_removes_partial_package(self):
        (self.tools / "jl_isd.ufw").write_bytes(b"recovery")
        (self.tools / "db_update_files_data.bin").write_bytes(self.raw)
        blocked = self.image.with_name("demo_UG_1.bin")
        blocked.mkdir()
        with self.assertRaises(OSError):
            _publish_ota_artifacts(self.image, self.tools, {}, require_ug=True)
        self.assertFalse(self.image.with_name("demo_UA_1.bin").exists())
        self.assertTrue(blocked.is_dir())

    def test_publish_only_fresh(self):
        (self.tools / "jl_isd.ufw").write_bytes(b"previous")
        before = _ota_snapshot(self.tools)
        self.assertEqual(_publish_ota_artifacts(self.image, self.tools, before), [])
        ug = self.tools / "db_update_files_data.bin"
        ug.write_bytes(self.raw)
        paths = _publish_ota_artifacts(self.image, self.tools, before)
        self.assertEqual(paths, [self.image.with_name("demo_UG_1.bin")])
        self.assertEqual(paths[0].read_bytes(), cloud_ug(self.tools, self.raw))
        self.assertEqual(ug.read_bytes(), self.raw)
        self.ini.write_text("BR22_TWS_DB=NO;\n")
        self.assertEqual(_publish_ota_artifacts(self.image, self.tools, before), [])
