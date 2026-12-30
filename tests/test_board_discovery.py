"""Board directories should work without a per-board platform entry."""

import runpy
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.jieli_build.board_config import configure_wl83_uart, configure_wl82_uarts
from tools.jieli_build.board_facts import load_board_facts, board_facts_digest
from tools.jieli_build.build_plan import resolve_board
from tools.jieli_build.errors import BuildError
from tools.jieli_build.sdk_overlay import audio_board_config_path, read_adapter_sources


PLATFORM = Path(__file__).resolve().parents[1]
ROOT = PLATFORM.parents[1]


class BoardDiscovery(unittest.TestCase):
    def test_audio_belongs_to_selected_board(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "boards/JIELI/AC792N_Develop_Board/audio_config.h"
            ref.parent.mkdir(parents=True)
            ref.touch()
            self.assertIsNone(audio_board_config_path(Path(tmp), "NewBoard", False))
            with self.assertRaisesRegex(BuildError, "NewBoard"):
                audio_board_config_path(Path(tmp), "NewBoard", True)
            self.assertEqual(audio_board_config_path(Path(tmp), ref.parent.name, True), ref)

    def test_audio_hardware_and_tal_sources(self):
        manifest = PLATFORM / "tuyaos/tuyaos_adapter/adapter_sources.txt"
        cfg = {key: "n" for key in manifest.read_text().split() if key.startswith("CONFIG_")}
        del cfg["CONFIG_ENABLE_TAL_AUDIO"]
        cfg["CONFIG_ENABLE_MEDIA"] = "y"
        self.assertNotIn("src/driver/tkl_audio.c", read_adapter_sources(PLATFORM, "wl83", cfg))
        cfg["CONFIG_ENABLE_AUDIO"] = "y"
        cfg["CONFIG_ENABLE_TAL_AUDIO"] = "n"
        self.assertNotIn("src/port/tuya_audio_aec.c", read_adapter_sources(PLATFORM, "wl83", cfg))
        cfg["CONFIG_ENABLE_TAL_AUDIO"] = "y"
        self.assertIn("src/port/tuya_audio_aec.c", read_adapter_sources(PLATFORM, "wl83", cfg))
        self.assertIn("src/driver/tkl_audio.c", read_adapter_sources(PLATFORM, "wl83", cfg))


    @unittest.skipUnless((ROOT / "boards/JIELI/Kconfig").is_file(), "requires TuyaOpen")
    def test_log_uart_routing(self):
        Kconfig = runpy.run_path(str(ROOT / "tools/kconfiglib/kconfiglib.py"))["Kconfig"]
        boards = ROOT / "boards/JIELI"
        with tempfile.TemporaryDirectory() as tmp:
            for board, count in (("AC79_DevKitBoard", 3), ("AC792N_Develop_Board", 5)):
                tree = Kconfig(str(boards / "Kconfig"), warn=False)
                tree.load_config(str(boards / "config" / (board + ".config")))
                for port in range(count):
                    with self.subTest(board=board, port=port):
                        tree.syms["JIELI_BOARD_LOG_UART_PORT"].set_value(str(port))
                        tree.syms["JIELI_BOARD_LOG_UART_TX_PIN"].set_value("IO_PORTC_03")
                        tree.syms["JIELI_BOARD_LOG_UART_RX_PIN"].set_value("IO_PORTC_04")
                        values = {"CONFIG_" + name: sym.str_value for name, sym in tree.syms.items()}
                        facts = load_board_facts(values)
                        self.assertEqual(facts.log_uart.port, port)
                        if count == 5 and port == 0:
                            with self.assertRaisesRegex(BuildError, "PWM4_PIN"):
                                load_board_facts(dict(values, CONFIG_ENABLE_JIELI_PWM4_PIN="y"))
                            with self.assertRaisesRegex(BuildError, "conflicts"):
                                load_board_facts(dict(values, CONFIG_JIELI_BOARD_PWM1_L_PIN=values["CONFIG_JIELI_BOARD_PWM0_H_PIN"]))
                        source = Path(tmp) / "board.c"
                        if count == 3:
                            source.write_text('UART2_PLATFORM_DATA_BEGIN(uart2_data)\nUART2_PLATFORM_DATA_END();\n'
                                              'REGISTER_DEVICES(device_table) = {\n'
                                              '{"uart2", &uart_dev_ops, (void *)&uart2_data },\n'
                                              'uart_init(&uart2_data);\n')
                            configure_wl82_uarts(source, facts)
                            text = source.read_text()
                            self.assertIn(f"uart_init(&uart{port}_data);", text)
                            self.assertEqual(text.count("UART_DEBUG"), 1)
                            self.assertIn(".rx_pin = IO_PORTC_04", text)
                            log_record = text.split(f"UART{port}_PLATFORM_DATA_BEGIN(", 1)[1].split(
                                f"UART{port}_PLATFORM_DATA_END", 1)[0]
                            self.assertIn(f".input_channel = INPUT_CHANNEL{port + 1},", log_record)
                            self.assertNotIn("INPUT_CHANNEL0", text)
                        else:
                            header = Path(tmp) / "board_demo.h"
                            header.write_text("#define TCFG_UART0_BAUDRATE 115200\n#define TCFG_DEBUG_PORT IO_PORTD_01\n"
                                              "#define TCFG_UART0_RX_IO IO_PORTE_11\n")
                            source.write_text('UART0_PLATFORM_DATA_BEGIN(uart0_data)\nUART0_PLATFORM_DATA_END();\n'
                                              '{"uart0", &uart_dev_ops, &uart0_data}\n')
                            configure_wl83_uart(source, header, facts.log_uart)
                            text = source.read_text()
                            self.assertIn("TCFG_DEBUG_PORT IO_PORTC_03", header.read_text())
                            self.assertIn("TCFG_UART0_RX_IO IO_PORTC_04", header.read_text())
                        self.assertIn(f"UART{port}_PLATFORM_DATA_BEGIN", text)
                        self.assertEqual(text.count(f'"uart{port}", &uart_dev_ops'), 1)
                        values["CONFIG_JIELI_BOARD_LOG_UART_RX_PIN"] = "IO_PORTC_03"
                        with self.assertRaisesRegex(BuildError, "distinct"):
                            load_board_facts(values)
                        values["CONFIG_JIELI_BOARD_LOG_UART_PORT"] = str(count)
                        with self.assertRaisesRegex(BuildError, "Unsupported"):
                            load_board_facts(values)

    def test_invalid_board_name(self):
        for board in ("../Demo", "Bad-Name", "Bad Name"):
            with self.assertRaisesRegex(BuildError, "Invalid Jieli board"):
                resolve_board({"CONFIG_BOARD_CHOICE": board, "CONFIG_BOARD_CHOICE_" + board.upper(): "y"})

    @unittest.skipUnless((ROOT / "boards/JIELI/Kconfig").is_file(), "requires TuyaOpen")
    def test_copy_board_and_switch_without_editing_common_files(self):
        Kconfig = runpy.run_path(str(ROOT / "tools/kconfiglib/kconfiglib.py"))["Kconfig"]
        with tempfile.TemporaryDirectory() as tmp:
            boards = Path(tmp) / "JIELI"
            shutil.copytree(ROOT / "boards/JIELI", boards)
            donor = boards / "AC79_DevKitBoard"
            board = boards / "Fixture_82"
            board.mkdir()
            for filename in ("Kconfig.choice", "Kconfig", "Kconfig.spi"):
                text = (donor / filename).read_text(encoding="utf-8")
                text = text.replace(donor.name, board.name).replace(donor.name.upper(), board.name.upper())
                text = text.replace("default 38\n", "default 39\n")
                (board / filename).write_text(text, encoding="utf-8")
            tree = Kconfig(str(boards / "Kconfig"), warn=False)
            def check(name, chip, port):
                self.assertEqual(tree.syms["BOARD_CHOICE"].str_value, name)
                self.assertEqual(tree.syms["CHIP_CHOICE"].str_value, chip)
                self.assertEqual(tree.syms["JIELI_BOARD_LOG_UART_PORT"].str_value, str(port))
            check(donor.name, "wl82", 1)
            for name, chip, port in ((board.name, "wl82", 1), ("AC792N_Develop_Board", "wl83", 2),
                                     (donor.name, "wl82", 1)):
                self.assertTrue(tree.syms["BOARD_CHOICE_" + name.upper()].set_value("y"))
                check(name, chip, port)
                if chip == "wl82":
                    self.assertEqual(tree.syms["JIELI_BOARD_PWM1_PIN"].str_value,
                                     "39" if name == board.name else "38")

    @unittest.skipUnless((ROOT / "boards/JIELI/Kconfig").is_file(), "requires TuyaOpen")
    def test_cli_port_preset_and_pin_conflicts(self):
        Kconfig = runpy.run_path(str(ROOT / "tools/kconfiglib/kconfiglib.py"))["Kconfig"]
        boards = ROOT / "boards/JIELI"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Kconfig"
            root.write_text(f'source "{(boards / "Kconfig").as_posix()}"\n'
                            f'source "{(ROOT / "src/system/tal_cli/Kconfig").as_posix()}"\n')
            preset = Path(tmp) / "cli.config"
            for board, port in (("AC79_DevKitBoard", 0), ("AC792N_Develop_Board", 3)):
                tree = Kconfig(str(root), warn=False)
                preset.write_text(f"CONFIG_BOARD_CHOICE_{board.upper()}=y\nCONFIG_TUYA_UART_CLI_PORT={port}\n")
                tree.load_config(str(preset))
                values = {"CONFIG_" + name: sym.str_value for name, sym in tree.syms.items()}
                self.assertEqual(values["CONFIG_TUYA_UART_CLI_PORT"], str(port))
                if port == 0:
                    with self.assertRaisesRegex(BuildError, "SERVICE_UART_"):
                        load_board_facts(values)
                    values.update(CONFIG_JIELI_BOARD_SERVICE_UART_TX_PIN="IO_PORTH_00",
                                  CONFIG_JIELI_BOARD_SERVICE_UART_RX_PIN="IO_PORTH_01")
                facts = load_board_facts(values)
                if port == 0:
                    self.assertEqual(facts.service_uart.port, 0)
                    self.assertEqual(facts.service_uart.tx_pin, "IO_PORTH_00")
                    values["CONFIG_JIELI_BOARD_SERVICE_UART_RX_PIN"] = facts.log_uart.rx_pin
                else:
                    self.assertEqual(values["CONFIG_JIELI_BOARD_CLI_TX_PIN"], "18")
                    with self.assertRaisesRegex(BuildError, "distinct"):
                        load_board_facts(dict(values, CONFIG_JIELI_BOARD_CLI_RX_PIN="18"))
                    values["CONFIG_JIELI_BOARD_CLI_RX_PIN"] = "21"
                with self.assertRaisesRegex(BuildError, "pins overlap"):
                    load_board_facts(values)

    @unittest.skipUnless((ROOT / "boards/JIELI/Kconfig").is_file(), "requires TuyaOpen")
    def test_default_log_port_and_configurable_baudrate(self):
        Kconfig = runpy.run_path(str(ROOT / "tools/kconfiglib/kconfiglib.py"))["Kconfig"]
        boards = ROOT / "boards/JIELI"
        with tempfile.TemporaryDirectory() as tmp:
            for board, port in (("AC79_DevKitBoard", 1), ("AC792N_Develop_Board", 2)):
                with self.subTest(board=board):
                    preset = Path(tmp) / "legacy.config"
                    config = boards / "config" / (board + ".config")
                    preset.write_text(config.read_text() + "\nCONFIG_JIELI_UART_LOG_PORT=0\n")
                    tree = Kconfig(str(boards / "Kconfig"), warn=False)
                    tree.load_config(str(preset))
                    values = {"CONFIG_" + name: sym.str_value for name, sym in tree.syms.items()}
                    default = load_board_facts(values)
                    self.assertEqual(default.log_uart.port, port)
                    self.assertEqual(default.log_uart.baudrate, 115200)
                    self.assertEqual(values["CONFIG_TUYA_UART_CLI_PORT"], str(port))
                    self.assertIsNone(default.service_uart)
                    if port == 1:
                        self.assertEqual(default.log_uart.tx_pin, "IO_PORTB_03")
                        self.assertEqual(default.log_uart.rx_pin, "IO_PORTB_07")
                    with self.assertRaisesRegex(BuildError, "LOG_UART_RX_PIN"):
                        load_board_facts(dict(values, CONFIG_JIELI_BOARD_LOG_UART_RX_PIN=""))
                    with self.assertRaisesRegex(BuildError, "115200"):
                        load_board_facts(dict(values, CONFIG_JIELI_UART_LOG_BAUDRATE="230400"))
                    tree.syms["JIELI_BOARD_LOG_UART_PORT"].set_value("0")
                    values = {"CONFIG_" + name: sym.str_value for name, sym in tree.syms.items()}
                    with self.assertRaisesRegex(BuildError, "pins overlap"):
                        load_board_facts(values)
                    values["CONFIG_JIELI_BOARD_LOG_UART_TX_PIN"] = "IO_PORTD_01"
                    values["CONFIG_JIELI_BOARD_LOG_UART_RX_PIN"] = "IO_PORTD_02"
                    self.assertEqual(load_board_facts(values).log_uart.port, 0)
                    values["CONFIG_JIELI_UART_LOG_BAUDRATE"] = "230400"
                    facts = load_board_facts(values)
                    self.assertNotEqual(board_facts_digest(default), board_facts_digest(facts))
                    profile = Path(tmp) / "board.h"
                    if values["CONFIG_CHIP_CHOICE"] == "wl82":
                        profile.write_text("UART2_PLATFORM_DATA_BEGIN(uart2_data)\n"
                                           "UART2_PLATFORM_DATA_END();\n"
                                           "REGISTER_DEVICES(device_table) = {\n"
                                           "uart_init(&uart2_data);\n")
                        template = profile.read_text()
                        configure_wl82_uarts(profile, default)
                        self.assertIn("uart_init(&uart1_data);", profile.read_text())
                        self.assertIn("IO_PORTB_07", profile.read_text())
                        self.assertNotIn("uart0_data", profile.read_text())
                        profile.write_text(template)
                        configure_wl82_uarts(profile, facts)
                        self.assertIn("uart_init(&uart0_data);", profile.read_text())
                        self.assertIn(".baudrate = 230400,", profile.read_text())
                    else:
                        profile.write_text("#define TCFG_UART0_BAUDRATE 115200\n#define TCFG_DEBUG_PORT IO_PORTD_01\n"
                                           "#define TCFG_UART0_RX_IO IO_PORTE_11\n")
                        source = profile.with_suffix(".c")
                        source.write_text('UART0_PLATFORM_DATA_BEGIN(uart0_data)\nUART0_PLATFORM_DATA_END();\n'
                                          '{"uart0", &uart_dev_ops, &uart0_data}\n')
                        configure_wl83_uart(source, profile, facts.log_uart)
                        self.assertIn("TCFG_UART0_BAUDRATE 230400", profile.read_text())
                        self.assertIn("TCFG_DEBUG_PORT IO_PORTD_01", profile.read_text())
                        self.assertIn("TCFG_UART0_RX_IO IO_PORTD_02", profile.read_text())
                        self.assertIn("UART0_PLATFORM_DATA_BEGIN", source.read_text())
                        self.assertEqual(values["CONFIG_TUYA_UART_CLI_PORT"], "2")
                    for invalid in ("0", "4000001", "invalid"):
                        values["CONFIG_JIELI_UART_LOG_BAUDRATE"] = invalid
                        with self.assertRaises(BuildError):
                            load_board_facts(values)
