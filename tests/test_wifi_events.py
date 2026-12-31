"""Replay WL83 association races against the actual TKL event handler."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

DRIVER = Path(__file__).resolve().parents[1] / "tuyaos/tuyaos_adapter/src/driver/tkl_wifi.c"

STUBS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
static uint32_t fake_clock;
static int connected, failed, disconnected, locked, fake_state, configured;
#define DEFINE_SPINLOCK(x) static int x
#define spin_lock(x) assert(!locked++)
#define spin_unlock(x) assert(locked-- == 1)
#define tkl_system_get_millisecond() fake_clock
#define wifi_set_connect_sta_block(x) (assert((x) == 0), ++configured)
#define wifi_set_sta_connect_best_ssid(x) ((void)0)
#define wifi_set_sta_connect_timeout(x) ((void)0)
#define lwip_set_dhcp_timeout(x) ((void)0)
#define wifi_get_sta_connect_state() fake_state
enum { WFE_CONNECTED, WFE_CONNECT_FAILED, WFE_DISCONNECTED };
enum { OPRT_OK, OPRT_INVALID_PARM, WSS_IDLE, WSS_CONNECTING, WSS_GOT_IP, WSS_CONN_SUCCESS, WSS_CONN_FAIL,
       WSS_DHCP_FAIL, WSS_NO_AP_FOUND };
typedef int OPERATE_RET, WF_STATION_STAT_E;
static void report(int event, void *arg) {
    assert(!locked);
    if (event == WFE_CONNECTED) connected++;
    if (event == WFE_CONNECT_FAILED) failed++;
    if (event == WFE_DISCONNECTED) disconnected++;
}
static void (*s_wifi_event_cb)(int, void *) = report;
"""

WORKER = r"""
#include <string.h>
#define WIFI_SSID_LEN 32
#define WIFI_PASSWD_LEN 64
typedef void *TKL_QUEUE_HANDLE, *TKL_THREAD_HANDLE;
static char s_sta_ssid[33], s_sta_passwd[65];
static int running, starts, transitions, start_error, mac_error;
#define wifi_is_on() running
static int radio_writes, netif_writes, write_error;
static uint8_t radio_mac[6], netif_mac[6];
#define jieli_mac_get_wifi(mac) (memset(mac, 2, 6), mac_error)
#define wifi_get_mac(mac) (memcpy(mac, radio_mac, 6), 0)
#define set_wireless_netif_macaddr(mac) (++netif_writes, memcpy(netif_mac, mac, 6))
static int wifi_set_mac(char *mac) {
    radio_writes++;
    if (!write_error) memcpy(radio_mac, mac, 6);
    return write_error;
}
#define wifi_clear_scan_result() ((void)0)
#define wifi_enter_sta_mode(ssid, pwd) (++transitions, -1)
static int wifi_on(void) {
    starts++;
#ifdef JIELI_SELECTED_CHIP_WL83
    assert(s_assoc_phase == JL_STA_JOINING);
    if (!start_error) jieli_wifi_event_cb(NULL, 9);
#endif
    return start_error;
}
static int wifi_set_default_mode(struct jieli_wifi_store_info *info, char force, char store) {
    unsigned slot = (unsigned)info->mode - 1;
    assert(force == 1 && store == 0);
    assert(!strcmp((char *)info->ssid[slot], "test"));
    assert(!strcmp((char *)info->pwd[slot], "sample"));
    return 0;
}
"""

CASES = r"""
#define event(n) jieli_wifi_event_cb(NULL, n)
int main(void) {
    int status;
    jieli_sta_work_t work = { "test", "sample" };
    event(1);
#ifdef JIELI_SELECTED_CHIP_WL83
    assert(configured == 1);
#else
    assert(configured == 0);
    event(0);
    assert(configured == 1);
#endif
    jieli_set_default_mode(JIELI_WIFI_MODE_AP, work.ssid, work.passwd);
    jieli_sta_connect_work(&work);
    assert(starts == 1);
#ifdef JIELI_SELECTED_CHIP_WL83
    assert(sizeof(struct jieli_wifi_store_info) == 237);
    assert(radio_writes == 1 && netif_writes == 1 && !memcmp(netif_mac, radio_mac, 6));
    uint8_t addr[6];
    assert(!jieli_chip_mac_get_wifi(addr));
    assert(!jieli_apply_wifi_mac(addr) && radio_writes == 1 && netif_writes == 2);
    addr[5]++;
    write_error = -1;
    assert(jieli_apply_wifi_mac(addr) == -1 && netif_writes == 2);
    write_error = 0;
    assert(!transitions && s_assoc_phase == JL_STA_LINKED);
    running = 1;
    fake_state = 2;
    fake_clock = 696;
    jieli_sta_set_phase(JL_STA_IDLE);
    jieli_sta_connect_work(&work);
    assert(!transitions && !connected);
    fake_clock = JIELI_WIFI_DHCP_TIMEOUT_SEC * 1000u;
    jieli_sta_connect_work(&work);
    assert(starts == 1 && transitions == 1 && s_assoc_phase == JL_STA_GRACE);
    fake_clock = UINT32_MAX - 200;
    event(9);
    fake_clock = 300;
    jieli_sta_connect_work(&work);
    assert(transitions == 1);
    work.passwd[0] = 'X';
    jieli_sta_connect_work(&work);
    assert(transitions == 2);
    work.ssid[0] = 'X';
    jieli_sta_connect_work(&work);
    assert(transitions == 3);
    work.ssid[0] = 't';
    work.passwd[0] = 's';
    fake_state = fake_clock = 0;
    running = 0;
    start_error = 1;
    jieli_sta_connect_work(&work);
    assert(failed == 1 && s_assoc_phase == JL_STA_IDLE);
    start_error = 0;
    mac_error = 1;
    jieli_sta_connect_work(&work);
    assert(failed == 2 && s_assoc_phase == JL_STA_IDLE);
    failed = 0;
    jieli_sta_set_phase(JL_STA_JOINING);
    event(12);
    assert(!failed);
    fake_state = 1;
    assert(!tkl_wifi_station_get_status(&status) && status == WSS_CONNECTING);
    fake_state = 5;
    fake_clock = 3820;
    event(8);
    jieli_sta_join_poll();
    assert(!failed && !tkl_wifi_station_get_status(&status) && status == WSS_CONNECTING);
    fake_clock = 5104;
    event(9);
    fake_clock = 6000;
    jieli_sta_join_poll();
    assert(!failed && !connected);
    event(18);
    event(12);
    fake_clock += 3000;
    jieli_sta_join_poll();
    assert(!failed && connected == 1);
    event(13);
    assert(disconnected == 1);
    jieli_sta_set_phase(JL_STA_JOINING);
    fake_clock = UINT32_MAX - 300;
    event(12);
    fake_clock += JIELI_ASSOC_GRACE_MS - 1;
    event(12);
    jieli_sta_join_poll();
    assert(!failed);
    fake_clock++;
    jieli_sta_join_poll();
    jieli_sta_join_poll();
    assert(failed == 1);
    assert(!tkl_wifi_station_get_status(&status) && status == WSS_CONN_FAIL);
    for (int e=10; e<=11; ++e) {
        jieli_sta_set_phase(JL_STA_JOINING);
        event(12);
        event(e);
        assert(failed == e-8);
        fake_clock += JIELI_ASSOC_GRACE_MS + 1;
        jieli_sta_join_poll();
        assert(failed == e-8);
    }
    jieli_sta_set_phase(JL_STA_JOINING);
    event(12);
    event(18);
    fake_clock += 3000;
    jieli_sta_join_poll();
    assert(connected == 2 && failed == 3);
    jieli_sta_set_phase(JL_STA_JOINING);
    event(12);
    jieli_sta_set_phase(JL_STA_IDLE);
    fake_clock += 3000;
    jieli_sta_join_poll();
    assert(failed == 3);
    event(19);
    assert(disconnected == 2);
    fake_state=7;
    assert(!tkl_wifi_station_get_status(&status) && status == WSS_DHCP_FAIL);
    fake_state=3;
#else
    assert(sizeof(struct jieli_wifi_store_info) == 204 && transitions == 1);
    event(12);
    assert(failed == 1);
    fake_state=2;
#endif
    assert(!tkl_wifi_station_get_status(&status) && status == WSS_NO_AP_FOUND);
    return 0;
}
"""


class WifiEvents(unittest.TestCase):
    @unittest.skipUnless(shutil.which("gcc"), "requires a host C compiler")
    def test_events(self):
        text = DRIVER.read_text(encoding="utf8")
        events = next(line for line in text.splitlines() if line.startswith("#define JIELI_WIFI_DHCP_TIMEOUT_SEC")) + "\n"
        events += text[text.index("enum jieli_wifi_event"):text.index("enum jieli_wifi_auth_mode")]
        start = text.index('#include "system/spinlock.h"')
        handler = text[text.rindex("#if defined", 0, start):text.index("static uint8_t jieli_auth_mode")]
        status = text[text.index("OPERATE_RET tkl_wifi_station_get_status("):text.index("OPERATE_RET tkl_wifi_send_mgnt(")]
        layout = text[text.index("#define JIELI_WIFI_MODE_STA"):text.index("extern int wifi_set_default_mode")]
        default = text[text.index("static void jieli_set_default_mode"):text.index("\n}", text.index("static void jieli_set_default_mode")) + 2]
        hook = text.index("int jieli_chip_mac_get_wifi(")
        default += "\n" + text[text.rindex("#if defined", 0, hook):text.index("static int jieli_mac_set_wifi")]
        default += text[text.index("static int jieli_apply_wifi_mac("):text.index("OPERATE_RET tkl_wifi_set_mac(")]
        worker = text[text.rindex("typedef struct {", 0, text.index("} jieli_sta_work_t;")):text.index("static void jieli_wifi_worker(void")]
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            (root / "system").mkdir()
            (root / "system/spinlock.h").touch()
            src = root / "wifi.c"
            src.write_text(STUBS + events + handler + status + layout + WORKER + default + worker + CASES, encoding="utf8")
            for chip in ("WL83", "WL82"):
                with self.subTest(chip=chip):
                    exe = root / (chip + ".exe")
                    subprocess.run(["gcc", "-std=c11", "-DJIELI_SELECTED_CHIP_" + chip, str(src),
                                    "-o", str(exe)], check=True)
                    subprocess.run([str(exe)], check=True, stdout=subprocess.DEVNULL, timeout=5)
        finally:
            for delay in (0.1, 0.3, 1, 2):
                try:
                    tmp.cleanup()
                    break
                except PermissionError:
                    time.sleep(delay)
            else:
                tmp.cleanup()
