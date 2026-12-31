"""Exercise real board choices and TuyaOpen's C header generator."""

import runpy
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.jieli_build.sdk_overlay import read_staging_state

PLATFORM = Path(__file__).resolve().parents[1]
ROOT = PLATFORM.parents[1]
KCONFIG = ROOT / "boards/JIELI/Kconfig"
TOOLS = ROOT / "tools/kconfiglib"


@unittest.skipUnless(KCONFIG.is_file(), "requires a TuyaOpen checkout")
class BoardPins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kconfig = runpy.run_path(str(TOOLS / "kconfiglib.py"))["Kconfig"]
        cls.convert = staticmethod(runpy.run_path(str(TOOLS / "conf2h.py"))["conf2h"])

    def setUp(self):
        self.k = self.kconfig(str(KCONFIG), warn=False)

    def select(self, **settings):
        for name, value in settings.items():
            self.assertTrue(self.k.syms[name].set_value(value), name)
            self.assertEqual(self.k.syms[name].str_value, value, name)

    def header(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "using.config"
            output = Path(tmp) / "tuya_kconfig.h"
            self.k.write_config(str(config))
            self.convert([config], output, "")
            return output.read_text(encoding="utf-8")

    def test_wl82_lcd_control_pins(self):
        self.select(BOARD_CHOICE_AC79_DEVKITBOARD="y")
        self.assertIn("#define JIELI_BOARD_LCD_DC_PIN 41", self.header())
        self.assertIn("#define JIELI_BOARD_LCD_RST_PIN 16", self.header())
        self.assertIn("#define JIELI_BOARD_LCD_TE_PIN 32", self.header())
        self.select(JIELI_BOARD_LCD_DC_PIN="42", JIELI_BOARD_LCD_RST_PIN="21", JIELI_BOARD_LCD_TE_PIN="33")
        self.assertIn("#define JIELI_BOARD_LCD_TE_PIN 33", self.header())
        self.assertIn("#define JIELI_BOARD_LCD_DC_PIN 42", self.header())
        self.assertIn("#define JIELI_BOARD_LCD_RST_PIN 21", self.header())

    def test_audio_defaults_and_algorithm_dependency(self):
        for board, algorithms in (("AC79_DEVKITBOARD", "y"), ("AC792N_DEVELOP_BOARD", "n")):
            with self.subTest(board=board):
                self.select(**{"BOARD_CHOICE_" + board: "y"})
                self.assertEqual(self.k.syms["ENABLE_AUDIO"].str_value, "y")
                self.assertEqual(self.k.syms["ENABLE_TAL_AUDIO"].str_value, algorithms)
                self.select(ENABLE_TAL_AUDIO="n")
                header = self.header()
                self.assertIn("#define ENABLE_AUDIO 1", header)
                self.assertNotIn("#define ENABLE_TAL_AUDIO ", header)
                self.select(ENABLE_TAL_AUDIO="y", ENABLE_AUDIO="n")
                self.assertEqual(self.k.syms["ENABLE_TAL_AUDIO"].visibility, 0)
                self.assertEqual(self.k.syms["ENABLE_TAL_AUDIO"].str_value, "n")
                self.assertNotIn("#define ENABLE_AUDIO ", self.header())
                self.k.syms["ENABLE_AUDIO"].unset_value()
                self.k.syms["ENABLE_TAL_AUDIO"].unset_value()

    def test_menu_hierarchy(self):
        spi = self.k.syms["ENABLE_SPI"]
        self.assertTrue(spi.nodes[0].is_menuconfig)
        self.assertIs(self.k.named_choices["JIELI_BOARD_SPI1_ROUTE"].nodes[0].parent.item, spi)
        self.assertIs(self.k.syms["JIELI_BOARD_SPI0_CLK_PIN"].nodes[0].parent.item, spi)
        audio = self.k.syms["ENABLE_AUDIO"]
        self.assertTrue(any(n.is_menuconfig for n in audio.nodes))
        self.assertTrue(any(n.parent.item is audio for n in self.k.syms["ENABLE_TAL_AUDIO"].nodes))

    def test_wl82_pwm_and_spi_routes(self):
        header = self.header()
        self.assertIn("#define JIELI_BOARD_PWM0_PIN 114\n", header)
        self.assertIn("#define JIELI_BOARD_PWM1_PIN 38\n", header)
        self.select(ENABLE_SPI="y", ENABLE_JIELI_UART2="y", JIELI_BOARD_PWM0_PIN="0",
                    JIELI_BOARD_SPI1_GROUP_A="y")
        header = self.header()
        self.assertIn("#define JIELI_BOARD_PWM0_PIN 0\n", header)
        self.assertIn("#define JIELI_BOARD_SPI2_GROUP_C 1\n", header)
        self.assertNotIn("#define JIELI_BOARD_SPI2_GROUP_A ", header)
        self.assertNotIn("#define JIELI_BOARD_SPI1_GROUP_B ", header)

    def test_spi2_camera_ownership_switches_both_ways(self):
        self.select(ENABLE_SPI="y")
        for sensor, route in (("GC2145", "DVP"), ("GC0310", "SPI"), ("NONE", None), ("GC2145", "DVP")):
            self.select(**{"JIELI_BOARD_CAMERA_" + sensor: "y"})
            text = self.header()
            self.assertEqual("#define JIELI_BOARD_SPI2_RESERVED 1" in text, route is not None)
            self.assertEqual("#define JIELI_BOARD_SPI2_GROUP_" in text, route is None)
            self.assertIn("#define JIELI_BOARD_SPI1_GROUP_", text)
            for backend in ("SPI", "DVP"):
                self.assertEqual(f"#define JIELI_BOARD_CAMERA_{backend} 1" in text, backend == route)
            if sensor == "GC0310":
                self.assertIn("#define JIELI_BOARD_IIC1_SCL_PIN 112", text)
                self.assertIn("#define JIELI_BOARD_IIC1_SDA_PIN 113", text)

    def test_wl83_optional_pins_and_board_switch(self):
        self.select(BOARD_CHOICE_AC792N_DEVELOP_BOARD="y")
        header = self.header()
        self.assertIn("#define TUYA_UART_CLI_PORT 2\n", header)
        for name in ("IIC3_SCL", "IIC3_SDA", "PWM6", "PWM7", "SPI0_CLK", "UART2_TX", "UART2_RX"):
            self.assertNotIn(f"#define JIELI_BOARD_{name}_PIN ", header)
        # The auxiliary UART2 pin options only apply when SDK uart2 is free.
        self.select(JIELI_BOARD_LOG_UART_PORT="0", JIELI_BOARD_LOG_UART_TX_PIN="IO_PORTD_01",
                    JIELI_BOARD_LOG_UART_RX_PIN="")
        self.select(ENABLE_SPI="y", JIELI_BOARD_SPI0_CLK_PIN="15", ENABLE_JIELI_IIC3="y",
                    JIELI_BOARD_IIC3_SCL_PIN="0", JIELI_BOARD_IIC3_SDA_PIN="9",
                    ENABLE_JIELI_PWM6_PIN="y", JIELI_BOARD_PWM6_PIN="40",
                    ENABLE_JIELI_PWM7_PIN="y", JIELI_BOARD_PWM7_PIN="41",
                    JIELI_BOARD_UART2_TX_PIN="23")
        header = self.header()
        for name, value in (("IIC3_SCL", 0), ("IIC3_SDA", 9), ("PWM6", 40), ("PWM7", 41),
                            ("SPI0_CLK", 15), ("UART2_TX", 23)):
            self.assertIn(f"#define JIELI_BOARD_{name}_PIN {value}\n", header)
        self.select(BOARD_CHOICE_AC79_DEVKITBOARD="y")
        self.assertNotIn("#define JIELI_BOARD_IIC3_SCL_PIN ", self.header())
        self.assertIn("#define TUYA_UART_CLI_PORT 1\n", self.header())


class PinChecks(unittest.TestCase):
    def test_old_staging_is_not_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / ".jieli-staging-state.json").write_text('{"version": 1, "digest": "old"}')
            self.assertIsNone(read_staging_state(path))

    @unittest.skipUnless(shutil.which("gcc"), "requires host gcc")
    def test_chip_pin_domain(self):
        adapter_include = PLATFORM / "tuyaos/tuyaos_adapter/include"
        for chip, pins in (("WL82", range(128)), ("WL83", [*range(46), *range(48, 86), 96, 97, 112, 113])):
            source = '#include "jieli/jieli_gpio_map.h"\n'
            for pin in range(-1, 129):
                source += f'_Static_assert(JIELI_PIN_EXISTS({pin}) == {int(pin in pins)}, "pin {pin}");\n'
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "tuya_kconfig.h").touch()
                subprocess.run(["gcc", "-std=c11", "-fsyntax-only", "-x", "c", "-I", str(adapter_include),
                                "-I", tmp, f"-DJIELI_SELECTED_CHIP_{chip}", "-"], input=source, text=True, check=True)
