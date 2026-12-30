#include "app_config.h"
#include "system/includes.h"
#include "os/os_api.h"

#include "tkl_init.h"
#include "tkl_system.h"
#include "tkl_memory.h"

void tuya_app_main(void);

const struct irq_info irq_info_table[] = {
    { -1, -1, -1 },
};

#if defined(JIELI_SELECTED_CHIP_WL82)
/* Keep the timer context outside the dynamic heap, as in the WL82 media
 * profiles. Stack sizes in the native task table are in 32-bit words. */
#define WL82_SYSTIMER_WORDS 512
static u8 s_systimer_mem[sizeof(StaticTask_t) + WL82_SYSTIMER_WORDS * sizeof(u32)] ALIGNE(4);
#endif

const struct task_info task_info_table[] = {
    { "app_core", 15, 2048, 1024 },
    { "sys_event", 29, 512, 0 },
#if defined(JIELI_SELECTED_CHIP_WL82)
    { "systimer", 14, WL82_SYSTIMER_WORDS, 0, s_systimer_mem },
#else
    { "systimer", 14, 256, 0 },
#endif
    { "sys_timer", 9, 512, 128 },
#if (defined(CONFIG_NET_ENABLE) && CONFIG_NET_ENABLE) || (defined(TCFG_WIFI_ENABLE) && TCFG_WIFI_ENABLE)
    { "tcpip_thread", 16, 800, 0 },
#endif
#if (defined(TCFG_WIFI_ENABLE) && TCFG_WIFI_ENABLE) || defined(CONFIG_WIFI_ENABLE)
#if defined(JIELI_SELECTED_CHIP_WL83)
    /* Let Wi-Fi TX progress during continuous priority-10 PCM polling,
     * while keeping the ADC dispatch task (12) ahead of the tasklet. */
    { "tasklet", 11, 1400, 0 },
    /* Match WL83 wifi_camera. RX must service TCP ACKs even while the
     * Tuya application tasks (priorities 10..15) are runnable. */
    { "RtmpMlmeTask", 17, 900, 0 },
    { "RtmpCmdQTask", 17, 300, 0 },
    { "wl_rx_irq_thread", 16, 256, 0 },
#else
    { "tasklet", 10, 1400, 0 },
    { "RtmpMlmeTask", 17, 700, 0 },
    { "RtmpCmdQTask", 17, 300, 0 },
    { "wl_rx_irq_thread", 5, 256, 0 },
#endif
#endif
#ifdef CONFIG_BT_ENABLE
#if CPU_CORE_NUM > 1
    { "#C0btctrler", 19, 512, 384 },
    { "#C0btstack", 18, 1024, 384 },
#else
    { "btctrler", 19, 512, 384 },
    { "btstack", 18, 768, 384 },
#endif
#endif
    /* Match the vendor task table: WL82 pins usb_msd0 to core 0 on dual-core
     * builds, while WL83 wifi_camera registers the unpinned name even though
     * CPU_CORE_NUM is 2. task_pc.c creates both workers by these names. */
#if defined(TCFG_USB_SLAVE_ENABLE) && TCFG_USB_SLAVE_ENABLE
#if CPU_CORE_NUM > 1 && !defined(JIELI_SELECTED_CHIP_WL83)
    { "#C0usb_msd0", 1, 512, 128 },
#else
    { "usb_msd0", 1, 512, 128 },
#endif
    { "usb_msd1", 1, 512, 128 },
#endif
#ifdef CONFIG_DOUBLE_BANK_ENABLE
    /* tkl_ota drives the vendor dual-bank engine, and
     * dual_bank_passive_update_init() creates this task by name; without the
     * row task_create() fails and OTA start returns -112. The vendor
     * application profiles all declare it. */
    { "dw_update", 21, 512, 32 },
#endif
    /* Both SDK profiles link the vendor audio service, including builds
     * without the application-level TAL audio stack. */
#if defined(CONFIG_AUDIO_ENABLE) && defined(ENABLE_AUDIO)
    { "audio_server", 16, 512, 64 },
    { "audio_mix", 28, 512, 0 },
#if defined(JIELI_SELECTED_CHIP_WL82)
    /* The WL82 encoder calls the Tuya PCM, AEC and wake-word callbacks
     * directly. This native task does not pass through tkl_thread_create. */
    { "audio_encoder", 12, 1024, 64 },
#else
    { "audio_encoder", 12, 384, 64 },
#endif
#if defined(JIELI_SELECTED_CHIP_WL83)
    { "tuya_audio_capture", 14, 768, 64 },
#endif
#endif
    { 0, 0, 0, 0 },
};

void app_main(void)
{
    (void)tkl_init();
    char *label = NULL;
    TUYA_RESET_REASON_E reason = tkl_system_get_reset_reason(&label);
    printf("[JIELI] reset=%s (%d) free_ram=%d free_psram=%d\n", label, (int)reason,
           tkl_system_get_free_heap_size(), tkl_system_psram_get_free_heap_size());
    tuya_app_main();
}
