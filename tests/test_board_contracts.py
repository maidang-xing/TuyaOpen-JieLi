"""Regression checks for board media routing and the deployed WL83 wire format."""

import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from wl83_fixture import embedded_ug
from types import SimpleNamespace
from unittest.mock import patch

from platform_flash_bridge import cloud_ug
from tools.jieli_build.staging_fs import staging_candidate
from tools.jieli_build.board_config import camera_path, configure_lcd_board_header, configure_wl83_video, configure_wl82_camera
from tools.jieli_build.board_facts import _parse_display, _validate_pins
from tools.jieli_build.errors import BuildError
from tools.jieli_build.sdk_overlay import check_board_directory

PLATFORM = Path(__file__).resolve().parents[1]
ADAPTER_INCLUDE = PLATFORM / "tuyaos/tuyaos_adapter/include"


class BoardContracts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()

        def cleanup():
            # Windows can retain the executable mapping after process exit.
            for delay in (0.05, 0.1, 0.2, 0.4, 0.8, 1.6, 3.2):
                try:
                    temp.cleanup()
                    return
                except PermissionError as exc:
                    if getattr(exc, "winerror", None) not in (5, 32):
                        raise
                    time.sleep(delay)
            temp.cleanup()

        self.addCleanup(cleanup)
        self.root = Path(temp.name)

    def test_staging_retries_only_transient_windows_errors(self):
        dest = self.root / "staging"
        dest.mkdir()
        (dest / "old").touch()
        original = Path.rename
        for failures in (6, 1):
            attempts = []

            def rename(path, target):
                if target == dest and not path.name.endswith(".previous"):
                    attempts.append(path)
                    if len(attempts) <= failures:
                        error = PermissionError("busy")
                        error.winerror = 5
                        raise error
                return original(path, target)

            with patch.object(Path, "rename", rename), patch("tools.jieli_build.staging_fs.time.sleep"):
                if failures == 6:
                    with self.assertRaises(PermissionError), staging_candidate(dest):
                        pass
                    self.assertTrue((dest / "old").is_file())
                    self.assertEqual(len(attempts), 6)
                else:
                    with staging_candidate(dest) as candidate:
                        (candidate / "new").touch()
                    self.assertTrue((dest / "new").is_file())
                    self.assertEqual(len(attempts), 2)

    def test_board_directory_exact_case(self):
        (self.root / "My_Board").mkdir()
        check_board_directory(self.root, "My_Board")
        for name in ("MY_BOARD", "My_Board/..", "Missing"):
            with self.assertRaises(BuildError):
                check_board_directory(self.root, name)

    def test_camera_route_is_not_a_sensor_name(self):
        for kind in ("SPI", "DVP"):
            values = {"CONFIG_JIELI_BOARD_CAMERA_" + kind: "y"}
            self.assertEqual(camera_path(values), kind.lower())
            with self.assertRaises(BuildError):
                camera_path(dict(values, CONFIG_ENABLE_BOARD_CAMERA_CSI2="y"))

    def test_panel_pins_and_validation(self):
        def display(reset, backlight):
            params = dict(HAS_DISPLAY="y", DISPLAY_PANEL="Test_Panel", DISPLAY_RESET_PIN=str(reset),
                          DISPLAY_BACKLIGHT_PIN=str(backlight))
            facts = SimpleNamespace(log_uart=SimpleNamespace(port=0, tx_pin=None, rx_pin=None), service_uart=None,
                                    display=_parse_display({"CONFIG_JIELI_BOARD_"+k:v for k,v in params.items()}))
            _validate_pins(facts, "wl83")
            return facts
        for pair in ((16, 16), (-1, 2), (46, 3), (1, 86)):
            with self.assertRaises(BuildError):
                display(*pair)
        board = self.root / "board_demo.h"
        board.write_text("#ifndef DEMO\n#define DEMO\n#endif\n")
        configure_lcd_board_header(board, display(0, 43))
        self.assertRegex(board.read_text(), r"TCFG_LCD_RESET_IO\s+0\n")
        self.assertRegex(board.read_text(), r"TCFG_LCD_BL_IO\s+43\n")

    def test_video_combinations(self):
        app = self.root / "app_config.h"
        board = self.root / "board_demo.h"
        for lcd in (False, True):
            for route in (None, "wl83_dvp0", "wl83_csi2"):
                with self.subTest(lcd=lcd, route=route):
                    for target in (app, board):
                        target.write_text("#ifndef SAMPLE\n#define SAMPLE\n/* TCFG_VIDEO_CLK */\n#endif\n")
                    for _ in range(2):
                        configure_wl83_video(app, board, lcd, route)
                    text = app.read_text()
                    self.assertEqual(text.count("#define TCFG_VIDEO_CLK"), int(lcd or bool(route)))
                    self.assertEqual("#define CONFIG_UI_ENABLE" in text, lcd)
                    for key in ("W 640", "H 480"):
                        self.assertEqual(text.count("#define CONFIG_VIDEO_IMAGE_" + key), int(route == "wl83_dvp0"))
                    self.assertEqual(board.read_text().count('#include "jieli_media.h"'), int(lcd or bool(route)))

    def test_spi_bus_uses_board_pins(self):
        app = self.root / "app_config.h"
        app.write_text("#ifndef APP\n#define APP\n#endif\n")
        configure_wl82_camera(app, "spi", {"CONFIG_JIELI_BOARD_CAMERA_WIDTH": 320,
                                           "CONFIG_JIELI_BOARD_CAMERA_HEIGHT": 240,
                                           "CONFIG_JIELI_BOARD_CAMERA_FPS": 12,
                                           "CONFIG_JIELI_BOARD_IIC1_SCL_PIN": 7,
                                           "CONFIG_JIELI_BOARD_IIC1_SDA_PIN": 8})
        self.assertIn("TCFG_IIC1_CLK 7", app.read_text())
        self.assertIn("TCFG_IIC1_DAT 8", app.read_text())
        self.assertNotIn("IO_PORTH", app.read_text())

    def compile_probe(self, source):
        (self.root / "tuya_kconfig.h").touch()
        if not shutil.which("gcc"):
            self.skipTest("host gcc required")
        probe = self.root / "probe.c"
        probe.write_text(source)
        binary = self.root / f"probe{len(list(self.root.glob('*.exe')))}.exe"
        subprocess.run(["gcc", "-std=c11", "-I", str(ADAPTER_INCLUDE), "-I", str(self.root),
                        str(probe), "-o", str(binary)], check=True)
        return subprocess.check_output([str(binary)]).strip()

    def test_wl82_moved_camera_and_uart(self):
        (self.root / "jieli_media.h").write_text("#define JIELI_CAMERA_XCLK 28\n#define JIELI_CAMERA_RESET 29\n")
        for mode in ("#define JIELI_BOARD_CAMERA_SPI 1",
                     "#define ENABLE_JIELI_UART2 1\n#define JIELI_BOARD_UART2_TX_PIN 28\n"
                     "#define JIELI_BOARD_UART2_RX_PIN 29"):
            self.compile_probe(mode + """
#define JIELI_SELECTED_CHIP_WL82 1
#include "jieli/jieli_gpio_map.h"
int main(void) {
    return !JIELI_PWM_PIN_RESERVED(28) || !JIELI_PWM_PIN_RESERVED(29) ||
           JIELI_PWM_PIN_RESERVED(114) || JIELI_PWM_PIN_RESERVED(115);
}
""")

    def test_real_board_reservations(self):
        boards = PLATFORM.parents[1] / "boards/JIELI"
        if not boards.is_dir():
            self.skipTest("requires a TuyaOpen checkout")
        for name, route, pins in [
            ("AC79_DevKitBoard", "JIELI_BOARD_CAMERA_DVP", [0, 3, 7, 8, 10, 112, 114, 115]),
            ("AC79_DevKitBoard", "JIELI_BOARD_CAMERA_SPI", [2, 3, 4, 112, 113, 114, 115]),
            ("AC792N_Develop_Board", "ENABLE_BOARD_CAMERA_CSI2", [74, 75, 76, 77, 78]),
            ("AC792N_Develop_Board", "ENABLE_BOARD_CAMERA_DVP0", [56, 57, 66, 67, 68, 69, 71, 72, 73]),
        ]:
            with self.subTest(route=route):
                shutil.copyfile(boards / name / "jieli_media.h", self.root / "jieli_media.h")
                spi_bus = 112 if name == "AC79_DevKitBoard" else 72
                self.compile_probe(f"""
#define {route} 1
#define JIELI_BOARD_IIC0_SCL_PIN 112
#define JIELI_BOARD_IIC0_SDA_PIN 113
#define JIELI_BOARD_IIC1_SCL_PIN {spi_bus}
#define JIELI_BOARD_IIC1_SDA_PIN {113 if spi_bus==112 else 71}
#define JIELI_BOARD_IIC2_SCL_PIN 78
#define JIELI_BOARD_IIC2_SDA_PIN 77
#include "jieli/jieli_gpio_map.h"
int main(void) {{
    unsigned pins[] = {{{','.join(map(str,pins))}}};
    for(unsigned i=0; i<sizeof(pins)/sizeof(pins[0]); ++i)
        if (!jieli_media_pin_reserved(pins[i])) return 1;
    return jieli_media_pin_reserved(40);
}}
""")

    def test_ota_wire_format_matches_compiled_device(self):
        tools = self.root / "build/sdk/cpu/wl83/tools"
        tools.mkdir(parents=True)
        raw = embedded_ug()
        legacy = [8, 32, 0x700000, 4096, 65536, 524288, 196608, 65536]
        keys = "BOARD_FLASH_MIB VM_KIB TUYAOPEN_BASE KV_KEY_SIZE KV_DATA_SIZE UF_SIZE RCD_SIZE USER0_SIZE".split()
        for variant in (None, *range(len(keys)), "redistribute"):
            values = legacy.copy()
            if variant == "redistribute":
                values[5] -= 65536
                values[6] += 65536
            elif variant is not None:
                values[variant] += 8 if variant < 2 else 4096
            mib, vm, *layout = values
            (tools / "isd_config.ini").write_text(
                f"VM_LEN={vm}K;\nFLASH_SIZE={mib}M;\nBR22_TWS_DB=YES;\nTUYAOPEN_OPT=1;\n"
                f"TUYAOPEN_ADR={layout[0]};\nTUYAOPEN_LEN={sum(layout[1:])};\n")
            (self.root / ".jieli-staging-state.json").write_text(json.dumps({"version": 3, "components": {
                "board": "probe", "chip": "wl83", "vm_kib": str(vm), "flash_mib": str(mib),
                "flash_layout": json.dumps([layout, True])}}))
            macros = "".join(f"#define JIELI_{key} {val}\n" for key, val in zip(keys, values))
            prefix = self.compile_probe(macros + """
#define JIELI_SELECTED_CHIP_WL83 1
#define CONFIG_DOUBLE_BANK_ENABLE 1
#include "jieli/jieli_ota_layout.h"
#include <stdio.h>
int main(void) {
#ifdef JIELI_OTA_LAYOUT_HEADER
    for (unsigned i = 0; i < OTA_PREFIX_SIZE; ++i)
        printf("%02x", ((const unsigned char *)s_layout)[i]);
#endif
    return 0;
}
""")
            self.assertEqual(len(prefix), 0 if variant is None else 64)
            self.assertEqual(cloud_ug(tools, raw), bytes.fromhex(prefix.decode()) + raw)
