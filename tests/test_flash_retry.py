"""USB state transitions for the stock Windows downloader."""

import subprocess
import unittest
from unittest.mock import Mock, patch

import platform_flash_bridge as bridge


class FlashRetry(unittest.TestCase):
    command = ["isd_download.exe", "-dev", "wl82"]

    def run_upload(self, states, attempts):
        with patch.object(bridge, "_usb_state", side_effect=states), \
             patch.object(bridge, "_native_download", side_effect=attempts) as download, \
             patch.object(bridge.time, "sleep"):
            result = bridge._run_downloader(self.command, ".", Mock())
            self.assertEqual(download.call_count, len(attempts))
            return result

    def test_reenumeration(self):
        offline = subprocess.CompletedProcess([], 4294967285,
            b"INI PATH: x\n---FLASH INFO---\n| ERASE MODE : NONE |\n--- OTA UPDATE INFO ---\nDevice Offline\n")
        ok = subprocess.CompletedProcess([], 0, b"Download completed.")
        self.assertIs(self.run_upload(["udisk", "absent", "uboot"], [offline, ok]), ok)
        with self.assertRaisesRegex(OSError, "offline"):
            self.run_upload(["udisk", "uboot"], [offline, offline])

    def test_no_retry_after_writes_or_unknown_output(self):
        for stage in (b"Write sector: 1", b"| Erasing reserved area VM", b"Start downloading", b"unknown"):
            failed = subprocess.CompletedProcess([], -11, stage + b"\nDevice Offline")
            self.assertIs(self.run_upload(["uboot"], [failed]), failed)
        with self.assertRaisesRegex(OSError, "only"):
            self.run_upload(["ambiguous"], [])

    def test_usb_models(self):
        for devices, expected in [(b"", "absent"), (b"WL82 UBOOT1.00 USB Device", "uboot"),
                                  (b"WL82 UDISK USB Device", "udisk"), (b"WL83 UDISK", "ambiguous"),
                                  (b"WL82 UDISK\r\nWL82 UBOOT", "ambiguous")]:
            with patch.object(bridge.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, devices)):
                self.assertEqual(bridge._usb_state("wl82"), expected)

    def test_custom_command_unchanged(self):
        with patch.object(bridge.subprocess, "run") as run:
            bridge._run_downloader(self.command, None, Mock())
            run.assert_called_once_with(self.command, cwd=None, check=False)
