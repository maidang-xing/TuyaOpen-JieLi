#include "jieli/jieli_gpio_map.h"
#include "tkl_uart.h"
#include "tkl_semaphore.h"
#include "tkl_system.h"
#include "tkl_thread.h"
#include "tuya_error_code.h"

#include <stdint.h>

#include "device.h"
#include "uart.h"
#include "jieli/jieli_pinmux_internal.h"
#include "system/os/pthread.h"

#if defined(JIELI_SELECTED_CHIP_WL83)
#define TKL_UART_PORT_MAX 5
#else
#define TKL_UART_PORT_MAX 3
#endif

/* The SDK receives into a registered circular buffer. Its uart_test.c uses a
 * 1 KiB, 32-byte-aligned buffer; opening without one leaves RX without storage.
 */
#define TKL_UART_RX_BUFFER_SIZE 1024

static uint8_t s_uart_rx_buffer[TKL_UART_PORT_MAX][TKL_UART_RX_BUFFER_SIZE] __attribute__((aligned(32)));

enum jieli_uart_ioctl_cmd {
    JIELI_UART_IOCTL_SET_CIRCULAR_BUFF_ADDR,
    JIELI_UART_IOCTL_SET_CIRCULAR_BUFF_LENTH,
    JIELI_UART_IOCTL_SET_RECV_BLOCK,
    JIELI_UART_IOCTL_SET_BAUDRATE,
    JIELI_UART_IOCTL_SET_IRQ_EVENT_CB,
    JIELI_UART_IOCTL_START,
    JIELI_UART_IOCTL_GET_RECV_CNT,
};

static void *s_uart_handles[TKL_UART_PORT_MAX];
static pthread_mutex_t s_uart_mutex[TKL_UART_PORT_MAX];
static volatile int s_uart_mutex_state;
static uint8_t s_uart_deinit_pending[TKL_UART_PORT_MAX];
static uint8_t s_uart_deinit_running[TKL_UART_PORT_MAX];
static TKL_THREAD_HANDLE s_uart_rx_thread[TKL_UART_PORT_MAX];
static TUYA_UART_IRQ_CB s_uart_rx_cb[TKL_UART_PORT_MAX];

static OPERATE_RET jieli_uart_lock(uint8_t port_id)
{
    if (s_uart_mutex_state != 2) {
        if (__sync_bool_compare_and_swap(&s_uart_mutex_state, 0, 1)) {
            int i;
            for (i = 0; i < TKL_UART_PORT_MAX; i++) {
                if (pthread_mutex_init(&s_uart_mutex[i], NULL) != 0) {
                    s_uart_mutex_state = -1;
                    return OPRT_COM_ERROR;
                }
            }
            s_uart_mutex_state = 2;
        } else {
            while (s_uart_mutex_state == 1) (void)tkl_system_sleep(1u);
        }
    }
    if (s_uart_mutex_state != 2) return OPRT_COM_ERROR;
    return pthread_mutex_lock(&s_uart_mutex[port_id]) == 0 ? OPRT_OK : OPRT_COM_ERROR;
}

static void jieli_uart_unlock(uint8_t port_id)
{
    (void)pthread_mutex_unlock(&s_uart_mutex[port_id]);
}

static int jieli_uart_worker_running(uint8_t port_id)
{
    int running;
    if (jieli_uart_lock(port_id) != OPRT_OK) return 1;
    running = s_uart_rx_thread[port_id] != NULL;
    jieli_uart_unlock(port_id);
    return running;
}

static TUYA_UART_IRQ_CB jieli_uart_rx_callback(uint8_t port_id)
{
    TUYA_UART_IRQ_CB callback;
    if (jieli_uart_lock(port_id) != OPRT_OK) return NULL;
    callback = s_uart_deinit_pending[port_id] ? NULL : s_uart_rx_cb[port_id];
    jieli_uart_unlock(port_id);
    return callback;
}

/* Set while the receive task should keep running; shared by both chips because
 * tkl_uart_deinit() clears it whichever backend is built. */
static volatile uint8_t s_uart_rx_active[TKL_UART_PORT_MAX];

/* Decide to retire and unpublish atomically with callback registration. */
static int jieli_uart_worker_active(uint8_t port_id)
{
    if (jieli_uart_lock(port_id) != OPRT_OK) return 0;
    int active = s_uart_rx_active[port_id];
    if (!active) s_uart_rx_thread[port_id] = NULL;
    jieli_uart_unlock(port_id);
    return active;
}

#if defined(JIELI_SELECTED_CHIP_WL83)
/* Only register application UARTs. The staged SDK registers the log port. */
#define JIELI_UART_DEVICE(n, tx, rx)                                                                                   \
    static struct uart_platform_data s_uart##n##_pd = {                                                               \
        .irq = IRQ_UART##n##_IDX, .rx_thresh = 80, .tx_pin_hd_level = GPIO_DRIVE_STRENGTH_8p0mA,                       \
        .tx_pin = (tx), .rx_pin = (rx), .rts_pin = -1, .cts_pin = -1, .baudrate = 1000000,                            \
        .max_continue_recv_cnt = 1024, .idle_sys_clk_cnt = 500000, .parity = UART_PARITY_DISABLE,                       \
    };                                                                                                                \
    REGISTER_DEVICE(uart##n##_node) = {"uart" #n, &uart_dev_ops, &s_uart##n##_pd}

#if JIELI_BOARD_LOG_UART_PORT != 0
JIELI_UART_DEVICE(0, -1, -1);
#endif
#if JIELI_BOARD_LOG_UART_PORT != 1 && defined(JIELI_BOARD_UART1_TX_PIN)
JIELI_CHECK_PIN(JIELI_BOARD_UART1_TX_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_UART1_RX_PIN);
_Static_assert(JIELI_BOARD_UART1_TX_PIN != JIELI_BOARD_UART1_RX_PIN, "UART1 needs distinct pins");
JIELI_UART_DEVICE(1, JIELI_BOARD_UART1_TX_PIN, JIELI_BOARD_UART1_RX_PIN);
#endif
#if JIELI_BOARD_LOG_UART_PORT != 2 && defined(JIELI_BOARD_UART2_TX_PIN)
JIELI_CHECK_PIN(JIELI_BOARD_UART2_TX_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_UART2_RX_PIN);
_Static_assert(JIELI_BOARD_UART2_TX_PIN != JIELI_BOARD_UART2_RX_PIN, "UART2 needs distinct pins");
JIELI_UART_DEVICE(2, JIELI_BOARD_UART2_TX_PIN, JIELI_BOARD_UART2_RX_PIN);
#endif
#if JIELI_BOARD_LOG_UART_PORT != 3
JIELI_UART_DEVICE(3, -1, -1);
#endif
#if JIELI_BOARD_LOG_UART_PORT != 4
JIELI_UART_DEVICE(4, -1, -1);
#endif
#undef JIELI_UART_DEVICE

static struct uart_platform_data *jieli_wl83_uart_pd(TUYA_UART_NUM_E port_id)
{
    switch (port_id) {
#if JIELI_BOARD_LOG_UART_PORT != 0
    case TUYA_UART_NUM_0: return &s_uart0_pd;
#endif
#if JIELI_BOARD_LOG_UART_PORT != 1 && defined(JIELI_BOARD_UART1_TX_PIN)
    case TUYA_UART_NUM_1: return &s_uart1_pd;
#endif
#if JIELI_BOARD_LOG_UART_PORT != 2 && defined(JIELI_BOARD_UART2_TX_PIN)
    case TUYA_UART_NUM_2: return &s_uart2_pd;
#endif
#if JIELI_BOARD_LOG_UART_PORT != 3
    case TUYA_UART_NUM_3: return &s_uart3_pd;
#endif
#if JIELI_BOARD_LOG_UART_PORT != 4
    case TUYA_UART_NUM_4: return &s_uart4_pd;
#endif
    default: return NULL; /* SDK-owned debug UART */
    }
}

/* ISR only posts a semaphore: dev_read() takes a mutex and is unsafe in IRQ
 * context. Separate trampolines identify the port; RX and OT cover bursts and
 * single-character input respectively.
 */
#define TKL_UART_RX_TASK_STACK 2048

static TKL_SEM_HANDLE s_uart_rx_sem[TKL_UART_PORT_MAX];

static void jieli_uart_irq_dispatch(uint8_t port_id, uart_irq_event_t event)
{
    if (event != UART_IRQ_EVENT_RX && event != UART_IRQ_EVENT_OT) {
        return;
    }
    if (s_uart_rx_sem[port_id] != NULL) {
        (void)tkl_semaphore_post(s_uart_rx_sem[port_id]);
    }
}

static void jieli_uart_irq_event_cb_0(uart_irq_event_t event) { jieli_uart_irq_dispatch(0u, event); }
static void jieli_uart_irq_event_cb_1(uart_irq_event_t event) { jieli_uart_irq_dispatch(1u, event); }
#if defined(JIELI_SELECTED_CHIP_WL83)
static void jieli_uart_irq_event_cb_2(uart_irq_event_t event) { jieli_uart_irq_dispatch(2u, event); }
static void jieli_uart_irq_event_cb_3(uart_irq_event_t event) { jieli_uart_irq_dispatch(3u, event); }
static void jieli_uart_irq_event_cb_4(uart_irq_event_t event) { jieli_uart_irq_dispatch(4u, event); }
#endif

static void (*const s_uart_irq_event_cb[TKL_UART_PORT_MAX])(uart_irq_event_t) = {
    jieli_uart_irq_event_cb_0,
    jieli_uart_irq_event_cb_1,
#if defined(JIELI_SELECTED_CHIP_WL83)
    jieli_uart_irq_event_cb_2,
    jieli_uart_irq_event_cb_3,
    jieli_uart_irq_event_cb_4,
#endif
};

/* Runs the TAL receive callback in task context. TAL's callback drains the port
 * with tkl_uart_read(), which is why the port is opened non-blocking. */
static void jieli_uart_rx_task(void *arg)
{
    uint8_t port_id = (uint8_t)(uintptr_t)arg;

    while (jieli_uart_worker_active(port_id)) {
        if (tkl_semaphore_wait(s_uart_rx_sem[port_id], TKL_SEM_WAIT_FOREVER) != OPRT_OK) {
            continue;
        }
        if (!s_uart_rx_active[port_id]) {
            continue;
        }
        TUYA_UART_IRQ_CB callback = jieli_uart_rx_callback(port_id);
        if (callback != NULL) {
            callback((TUYA_UART_NUM_E)port_id);
        }
    }
}
#else /* JIELI_SELECTED_CHIP_WL82 */
/* WL82 UART2 uses PH2/PH3 and interrupts vendor debug output. */
#include "asm/gpio.h"
#include "asm/uart.h"
#include "system/generic/printf.h"

#if JIELI_BOARD_LOG_UART_PORT != 0 && (!defined(JIELI_BOARD_SERVICE_UART_PORT) || JIELI_BOARD_SERVICE_UART_PORT != 0)
#define JIELI_WL82_APP_UART0
static struct uart_platform_data s_uart0_pd = {
    .baudrate = 115200,
    .tx_pin = -1,
    .rx_pin = -1,
    .max_continue_recv_cnt = 1024,
    .idle_sys_clk_cnt = 500000,
    .clk_src = PLL_48M,
    .irq = IRQ_UART0_IDX,
    .rts_pin = -1,
    .cts_pin = -1,
};
REGISTER_DEVICE(uart0_node) = {"uart0", &uart_dev_ops, (void *)&s_uart0_pd};
#endif

#if JIELI_BOARD_LOG_UART_PORT != 1 && defined(JIELI_BOARD_UART1_TX_PIN) && JIELI_BOARD_SERVICE_UART_PORT != 1
#if defined(ENABLE_UART) && defined(ENABLE_PWM)
#define JIELI_UART1_USES_OUTPUT2
#endif
JIELI_CHECK_PIN(JIELI_BOARD_UART1_TX_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_UART1_RX_PIN);
_Static_assert(JIELI_BOARD_UART1_TX_PIN != JIELI_BOARD_UART1_RX_PIN, "UART1 needs distinct pins");
static const struct uart_platform_data s_uart1_pd = {
    .baudrate = 115200,
    .port = PORT_REMAP,
    .output_channel = OUTPUT_CHANNEL2,
    .input_channel = INPUT_CHANNEL2,
    .tx_pin = JIELI_BOARD_UART1_TX_PIN,
    .rx_pin = JIELI_BOARD_UART1_RX_PIN,
    .max_continue_recv_cnt = 1024,
    .idle_sys_clk_cnt = 500000,
    .clk_src = PLL_48M,
    .irq = IRQ_UART1_IDX,
    .rts_pin = -1,
    .cts_pin = -1,
};
REGISTER_DEVICE(uart1_node) = {"uart1", &uart_dev_ops, (void *)&s_uart1_pd};
#endif

#if defined(ENABLE_JIELI_UART2)

#if JIELI_BOARD_UART2_TX_PIN != IO_PORTH_02 || JIELI_BOARD_UART2_RX_PIN != IO_PORTH_03
#error "WL82 uart2 only drives its PH2/PH3 group; JIELI_BOARD_UART2_TX/RX_PIN cannot move it"
#endif

static const struct uart_platform_data s_uart2_pd = {
    .baudrate = 115200,
    .port = PORTH_2_3,
    .tx_pin = JIELI_BOARD_UART2_TX_PIN,
    .rx_pin = JIELI_BOARD_UART2_RX_PIN,
    .max_continue_recv_cnt = 1024,
    .idle_sys_clk_cnt = 500000,
    .clk_src = PLL_48M,
    .flags = 0,
    .irq = IRQ_UART2_IDX,
    .rts_pin = -1,
    .cts_pin = -1,
};
REGISTER_DEVICE(uart2_node) = {"uart2", &uart_dev_ops, (void *)&s_uart2_pd};
#endif /* ENABLE_JIELI_UART2 */

/* WL82 exposes no IRQ-event callback. Poll unread-byte count every 10 ms and
 * notify TAL in task context; the SDK's awtk caller confirms GET_RECV_CNT uses
 * a pointer argument. This adds polling latency; bytes remain buffered until
 * TAL drains them. The timeout callback is unused because its context is not
 * established and TAL callbacks take a mutex.
 */
#define TKL_UART_RX_POLL_PERIOD_MS 10
#define TKL_UART_RX_TASK_STACK     2048


/* jieli_uart_wl82_recv_cnt() and jieli_uart_poll_task() are defined after
 * jieli_uart_ioctl(), which they call. */
#endif

static uint32_t jieli_uart_ioctl(enum jieli_uart_ioctl_cmd cmd)
{
#if defined(JIELI_SELECTED_CHIP_WL83)
    switch (cmd) {
    case JIELI_UART_IOCTL_SET_CIRCULAR_BUFF_ADDR:
        return IOCTL_UART_SET_CIRCULAR_BUFF_ADDR;
    case JIELI_UART_IOCTL_SET_CIRCULAR_BUFF_LENTH:
        return IOCTL_UART_SET_CIRCULAR_BUFF_LENTH;
    case JIELI_UART_IOCTL_SET_RECV_BLOCK:
        return IOCTL_UART_SET_RECV_BLOCK;
    case JIELI_UART_IOCTL_SET_BAUDRATE:
        return IOCTL_UART_SET_BAUDRATE;
    case JIELI_UART_IOCTL_SET_IRQ_EVENT_CB:
        return IOCTL_UART_SET_IRQ_EVENT_CB;
    case JIELI_UART_IOCTL_START:
        return IOCTL_UART_START;
    case JIELI_UART_IOCTL_GET_RECV_CNT:
        return IOCTL_UART_GET_RECV_CNT;
    default:
        return 0u;
    }
#elif defined(JIELI_SELECTED_CHIP_WL82)
    switch (cmd) {
    case JIELI_UART_IOCTL_SET_CIRCULAR_BUFF_ADDR:
        return UART_SET_CIRCULAR_BUFF_ADDR;
    case JIELI_UART_IOCTL_SET_CIRCULAR_BUFF_LENTH:
        return UART_SET_CIRCULAR_BUFF_LENTH;
    case JIELI_UART_IOCTL_SET_RECV_BLOCK:
        return UART_SET_RECV_BLOCK;
    case JIELI_UART_IOCTL_SET_BAUDRATE:
        return UART_SET_BAUDRATE;
    case JIELI_UART_IOCTL_START:
        return UART_START;
    case JIELI_UART_IOCTL_GET_RECV_CNT:
        return UART_GET_RECV_CNT;
    default:
        return 0u;
    }
#else
#error "Jieli UART mapping requires a selected chip"
#endif
}

#if defined(JIELI_SELECTED_CHIP_WL82)
static int jieli_uart_wl82_recv_cnt(TUYA_UART_NUM_E port_id, uint32_t *cnt)
{
    if (s_uart_handles[port_id] == NULL) {
        return -1;
    }
    return dev_ioctl(s_uart_handles[port_id], jieli_uart_ioctl(JIELI_UART_IOCTL_GET_RECV_CNT),
                     (u32)(uintptr_t)cnt);
}

static void jieli_uart_poll_task(void *arg)
{
    uint8_t port_id = (uint8_t)(uintptr_t)arg;

    while (jieli_uart_worker_active(port_id)) {
        uint32_t cnt = 0;

        if (jieli_uart_wl82_recv_cnt((TUYA_UART_NUM_E)port_id, &cnt) != 0) {
            /* The query is not answering; leave the notifier idle rather than
             * spin on it. */
            (void)tkl_system_sleep(TKL_UART_RX_POLL_PERIOD_MS);
            continue;
        }
        TUYA_UART_IRQ_CB callback = jieli_uart_rx_callback(port_id);
        /* UART_GET_RECV_CNT reports pending bytes. Retry on the next
         * timed poll if TAL could not drain them or new bytes arrived. */
        if (cnt != 0 && callback != NULL) {
            callback((TUYA_UART_NUM_E)port_id);
        }
        (void)tkl_system_sleep(TKL_UART_RX_POLL_PERIOD_MS);
    }
}
#endif

OPERATE_RET tkl_uart_init(TUYA_UART_NUM_E port_id, TUYA_UART_BASE_CFG_T *cfg)
{
#if defined(JIELI_SELECTED_CHIP_WL83)
    static const char *const devices[TKL_UART_PORT_MAX] = {"uart0", "uart1", "uart2", "uart3", "uart4"};
#else
    static const char *const devices[TKL_UART_PORT_MAX] = {
        [0] = "uart0",
#if JIELI_BOARD_LOG_UART_PORT == 1 || JIELI_BOARD_SERVICE_UART_PORT == 1 || defined(JIELI_BOARD_UART1_TX_PIN)
        [1] = "uart1",
#endif
#if JIELI_BOARD_LOG_UART_PORT == 2 || JIELI_BOARD_SERVICE_UART_PORT == 2 || defined(ENABLE_JIELI_UART2)
        [2] = "uart2",
#endif
    };
#endif

    if ((unsigned)port_id >= TUYA_UART_NUM_MAX || (unsigned)port_id >= TKL_UART_PORT_MAX || cfg == NULL) {
        return OPRT_INVALID_PARM;
    }
    if (cfg->baudrate == 0u || cfg->databits != TUYA_UART_DATA_LEN_8BIT ||
        cfg->stopbits != TUYA_UART_STOP_LEN_1BIT) {
        return OPRT_NOT_SUPPORTED;
    }
#if defined(JIELI_SELECTED_CHIP_WL83)
    {
        struct uart_platform_data *pd = jieli_wl83_uart_pd(port_id);
        if (pd == NULL) {
            if (port_id != JIELI_BOARD_LOG_UART_PORT) return OPRT_NOT_SUPPORTED;
            if (cfg->parity != TUYA_UART_PARITY_TYPE_NONE || cfg->flowctrl != TUYA_UART_FLOWCTRL_NONE) {
                return OPRT_NOT_SUPPORTED;
            }
        } else {
            if (cfg->parity != TUYA_UART_PARITY_TYPE_NONE &&
                cfg->parity != TUYA_UART_PARITY_TYPE_ODD &&
                cfg->parity != TUYA_UART_PARITY_TYPE_EVEN) {
                return OPRT_NOT_SUPPORTED;
            }
            if (cfg->flowctrl != TUYA_UART_FLOWCTRL_NONE &&
                !(cfg->flowctrl == TUYA_UART_FLOWCTRL_RTSCTS && pd->rts_pin >= 0 && pd->cts_pin >= 0)) {
                return OPRT_NOT_SUPPORTED;
            }
        }
    }
#else
    if (!devices[port_id]) return OPRT_NOT_SUPPORTED;
    if (cfg->parity != TUYA_UART_PARITY_TYPE_NONE || cfg->flowctrl != TUYA_UART_FLOWCTRL_NONE) {
        return OPRT_NOT_SUPPORTED;
    }
#endif
    /* Never let an application re-clock the live debug console. */
    if (port_id == JIELI_BOARD_LOG_UART_PORT && cfg->baudrate != JIELI_UART_LOG_BAUDRATE) {
        return OPRT_NOT_SUPPORTED;
    }
    if (jieli_uart_lock((uint8_t)port_id) != OPRT_OK) return OPRT_COM_ERROR;
    if (s_uart_deinit_pending[port_id]) {
        jieli_uart_unlock((uint8_t)port_id);
        return OPRT_COM_ERROR;
    }
    if (s_uart_handles[port_id] != NULL) {
#if defined(JIELI_SELECTED_CHIP_WL83)
        struct uart_platform_data *pd = jieli_wl83_uart_pd(port_id);
        if (pd != NULL) {
            uint8_t want_parity = UART_PARITY_DISABLE;
            uint8_t want_flow = (cfg->flowctrl == TUYA_UART_FLOWCTRL_RTSCTS) ? 1u : 0u;
            if (cfg->parity == TUYA_UART_PARITY_TYPE_ODD) {
                want_parity = UART_PARITY_ODD;
            } else if (cfg->parity == TUYA_UART_PARITY_TYPE_EVEN) {
                want_parity = UART_PARITY_EVEN;
            }
            if (pd->parity != want_parity || pd->flow_ctl_enable != want_flow) {
                jieli_uart_unlock((uint8_t)port_id);
                return OPRT_NOT_SUPPORTED;
            }
        }
#endif
        /* Re-init applies the requested baud instead of claiming a changed
         * configuration succeeded while leaving the old baud in place. */
        OPERATE_RET ret = dev_ioctl(s_uart_handles[port_id],
                                    jieli_uart_ioctl(JIELI_UART_IOCTL_SET_BAUDRATE), cfg->baudrate) == 0
                              ? OPRT_OK
                              : OPRT_COM_ERROR;
        jieli_uart_unlock((uint8_t)port_id);
        return ret;
    }

#if defined(JIELI_SELECTED_CHIP_WL83)
    {
        struct uart_platform_data *pd = jieli_wl83_uart_pd(port_id);
        if (pd != NULL) {
            /* Resolve on every open so releasing a custom route restores the default. */
            int claim = 1;
#if defined(TUYA_UART_CLI_PORT)
            if (port_id == TUYA_UART_CLI_PORT) {
                /* UART1/2 already have their board pins in the device record. */
#ifdef JIELI_BOARD_CLI_TX_PIN
                JIELI_CHECK_PIN(JIELI_BOARD_CLI_TX_PIN);
                JIELI_CHECK_PIN(JIELI_BOARD_CLI_RX_PIN);
                pd->tx_pin = JIELI_BOARD_CLI_TX_PIN;
                pd->rx_pin = JIELI_BOARD_CLI_RX_PIN;
#endif
                claim = 0;
            }
#endif
            if (claim && jieli_pinmux_uart_claim(port_id, &pd->tx_pin, &pd->rx_pin) != OPRT_OK) {
                jieli_uart_unlock((uint8_t)port_id);
                return OPRT_INVALID_PARM;
            }
#if defined(TUYA_UART_CLI_PORT)
            if (port_id != TUYA_UART_CLI_PORT && (jieli_console_pin(pd->tx_pin) || jieli_console_pin(pd->rx_pin))) {
                jieli_uart_unlock((uint8_t)port_id);
                return OPRT_NOT_SUPPORTED;
            }
#endif
            if (jieli_media_pin_reserved((unsigned)pd->tx_pin) ||
                jieli_media_pin_reserved((unsigned)pd->rx_pin)) {
                jieli_uart_unlock((uint8_t)port_id);
                return OPRT_NOT_SUPPORTED;
            }
            switch (cfg->parity) {
            case TUYA_UART_PARITY_TYPE_NONE: pd->parity = UART_PARITY_DISABLE; break;
            case TUYA_UART_PARITY_TYPE_ODD:  pd->parity = UART_PARITY_ODD; break;
            case TUYA_UART_PARITY_TYPE_EVEN: pd->parity = UART_PARITY_EVEN; break;
            default: break;
            }
            if (cfg->flowctrl == TUYA_UART_FLOWCTRL_RTSCTS) {
                pd->flow_ctl_enable = 1;
                pd->rts_hw_enable = 1;
            } else {
                pd->flow_ctl_enable = 0;
                pd->rts_hw_enable = 0;
            }
        }
    }
#endif
#ifdef JIELI_WL82_APP_UART0
    if (port_id == TUYA_UART_NUM_0) {
        int group = jieli_wl82_uart0_claim(&s_uart0_pd.tx_pin, &s_uart0_pd.rx_pin);
        if (group < 0) {
            jieli_uart_unlock(0);
            return OPRT_INVALID_PARM;
        }
        s_uart0_pd.port = PORT_MIN_NUM + group;
    }
#endif
#ifdef JIELI_UART1_USES_OUTPUT2
    if (port_id == TUYA_UART_NUM_1 && !__sync_bool_compare_and_swap(&jieli_output2_busy, 0, 1)) {
        jieli_uart_unlock((uint8_t)port_id);
        return OPRT_RESOURCE_NOT_READY;
    }
#endif
    s_uart_handles[port_id] = dev_open(devices[port_id], NULL);
    /* dev_open() may apply board defaults. Replay a saved TKL selection after
     * open and before START on both SDK families. */
    if (s_uart_handles[port_id] != NULL && jieli_pinmux_uart_apply(port_id) != OPRT_OK) {
        if (dev_close(s_uart_handles[port_id]) < 0) {
            s_uart_deinit_pending[port_id] = 1u;
            jieli_uart_unlock((uint8_t)port_id);
            return OPRT_COM_ERROR;
        }
        s_uart_handles[port_id] = NULL;
    }
    if (s_uart_handles[port_id] != NULL &&
        (dev_ioctl(s_uart_handles[port_id], jieli_uart_ioctl(JIELI_UART_IOCTL_SET_CIRCULAR_BUFF_ADDR),
                   (u32)(uintptr_t)s_uart_rx_buffer[port_id]) != 0 ||
         dev_ioctl(s_uart_handles[port_id], jieli_uart_ioctl(JIELI_UART_IOCTL_SET_CIRCULAR_BUFF_LENTH),
                   (u32)sizeof(s_uart_rx_buffer[port_id])) != 0 ||
         /* Non-blocking: TAL's receive callback drains the port with
          * tkl_uart_read() until it returns no more bytes, so a blocking
          * dev_read would hang on the second iteration. TAL's own
          * tal_uart_read() blocks on its semaphore instead. */
         dev_ioctl(s_uart_handles[port_id], jieli_uart_ioctl(JIELI_UART_IOCTL_SET_RECV_BLOCK), 0u) != 0 ||
         dev_ioctl(s_uart_handles[port_id], jieli_uart_ioctl(JIELI_UART_IOCTL_SET_BAUDRATE), cfg->baudrate) != 0 ||
         dev_ioctl(s_uart_handles[port_id], jieli_uart_ioctl(JIELI_UART_IOCTL_START), 0u) != 0)) {
        if (dev_close(s_uart_handles[port_id]) < 0) {
            s_uart_deinit_pending[port_id] = 1u;
            jieli_uart_unlock((uint8_t)port_id);
            return OPRT_COM_ERROR;
        }
        s_uart_handles[port_id] = NULL;
    }
    if (s_uart_handles[port_id] == NULL) {
#ifdef JIELI_WL82_APP_UART0
        if (port_id == TUYA_UART_NUM_0) jieli_wl82_uart0_release();
#endif
#ifdef JIELI_UART1_USES_OUTPUT2
        if (port_id == TUYA_UART_NUM_1) __sync_lock_release(&jieli_output2_busy);
#elif defined(JIELI_SELECTED_CHIP_WL83)
        jieli_pinmux_uart_release(port_id);
#endif
        jieli_uart_unlock((uint8_t)port_id);
        return OPRT_OS_ADAPTER_UART_INIT_FAILED;
    }
    jieli_uart_unlock((uint8_t)port_id);
    return OPRT_OK;
}

OPERATE_RET tkl_uart_deinit(TUYA_UART_NUM_E port_id)
{
#if defined(JIELI_SELECTED_CHIP_WL83)
    void *handle;
#endif
    if ((unsigned)port_id >= TUYA_UART_NUM_MAX || (unsigned)port_id >= TKL_UART_PORT_MAX) {
        return OPRT_INVALID_PARM;
    }
    if (jieli_uart_lock((uint8_t)port_id) != OPRT_OK) return OPRT_COM_ERROR;
    if (s_uart_handles[port_id] == NULL) {
        jieli_uart_unlock((uint8_t)port_id);
        return OPRT_INVALID_PARM;
    }
    if (s_uart_deinit_running[port_id]) {
        jieli_uart_unlock((uint8_t)port_id);
        return OPRT_COM_ERROR;
    }
    s_uart_deinit_running[port_id] = 1u;
    s_uart_deinit_pending[port_id] = 1u;
#if defined(JIELI_SELECTED_CHIP_WL83)
    handle = s_uart_handles[port_id];
#endif

    /* Stop the receive task before the handle goes away. Without this the wl83
     * task waits forever on a semaphore the closed port can no longer post,
     * and the wl82 poll task keeps waking every 10 ms against a NULL handle -
     * a leaked thread in both cases, and a callback that could still fire into
     * a caller that believes it has deinitialised. */
    s_uart_rx_active[port_id] = 0;
    s_uart_rx_cb[port_id] = NULL;
#if defined(JIELI_SELECTED_CHIP_WL83)
    /* The task is blocked in tkl_semaphore_wait(); post once so it wakes, sees
     * the flag and exits. The vendor callback is cleared too, so no further
     * posts arrive after close. */
    TKL_SEM_HANDLE sem = s_uart_rx_sem[port_id];
#endif
    jieli_uart_unlock((uint8_t)port_id);
#if defined(JIELI_SELECTED_CHIP_WL83)
    if (sem != NULL) (void)tkl_semaphore_post(sem);
    /* Do not hold the lifecycle mutex while the SDK disables its callback. */
    (void)dev_ioctl(handle, jieli_uart_ioctl(JIELI_UART_IOCTL_SET_IRQ_EVENT_CB), 0u);
#endif

    /* Wait (bounded) for the task to actually exit before the handle goes away.
     * Without a join, a quick init+register inside the task's exit window sees
     * a non-NULL thread handle, skips creating a new task, and leaves the port
     * with a callback registered but no task to service it - received bytes are
     * then silently dropped. The task clears its own handle on the way out. */
    {
        uint32_t spins = 0;
        while (jieli_uart_worker_running((uint8_t)port_id) && spins < 20u) {
            (void)tkl_system_sleep(5);
            spins++;
        }
        /* The callback runs in this worker and may still be using the UART
         * handle. Keep the handle alive if it does not exit in time; callers
         * can retry deinit after the worker observes the stop request. */
        if (jieli_uart_worker_running((uint8_t)port_id)) {
            if (jieli_uart_lock((uint8_t)port_id) == OPRT_OK) {
                s_uart_deinit_running[port_id] = 0u;
                jieli_uart_unlock((uint8_t)port_id);
            }
            return OPRT_COM_ERROR;
        }
    }

    if (jieli_uart_lock((uint8_t)port_id) != OPRT_OK) return OPRT_COM_ERROR;
    if (dev_close(s_uart_handles[port_id]) < 0) {
        s_uart_deinit_running[port_id] = 0u;
        jieli_uart_unlock((uint8_t)port_id);
        return OPRT_COM_ERROR;
    }
    s_uart_handles[port_id] = NULL;
#ifdef JIELI_WL82_APP_UART0
    if (port_id == TUYA_UART_NUM_0) jieli_wl82_uart0_release();
#endif
#ifdef JIELI_UART1_USES_OUTPUT2
    if (port_id == TUYA_UART_NUM_1) __sync_lock_release(&jieli_output2_busy);
#elif defined(JIELI_SELECTED_CHIP_WL83)
    jieli_pinmux_uart_release(port_id);
#endif
    s_uart_deinit_pending[port_id] = 0u;
    s_uart_deinit_running[port_id] = 0u;
    jieli_uart_unlock((uint8_t)port_id);
    return OPRT_OK;
}

int tkl_uart_write(TUYA_UART_NUM_E port_id, void *buff, uint16_t len)
{
    if ((unsigned)port_id >= TUYA_UART_NUM_MAX || (unsigned)port_id >= TKL_UART_PORT_MAX || buff == NULL) {
        return OPRT_INVALID_PARM;
    }
    if (jieli_uart_lock((uint8_t)port_id) != OPRT_OK) return OPRT_COM_ERROR;
    if (s_uart_deinit_pending[port_id] || s_uart_handles[port_id] == NULL) {
        jieli_uart_unlock((uint8_t)port_id);
        return OPRT_INVALID_PARM;
    }
#if defined(JIELI_SELECTED_CHIP_WL82)
    /* The WL82 debug console polls TX completion. A second DMA writer can
     * clear that flag and race the SDK logger. Share its text output path. */
    if (port_id == JIELI_BOARD_LOG_UART_PORT) {
        const uint8_t *p = buff;
        for (uint16_t i = 0; i < len; ++i) {
            putchar(p[i]);
        }
        jieli_uart_unlock((uint8_t)port_id);
        return len;
    }
#endif
    int ret = dev_write(s_uart_handles[port_id], buff, len);
    jieli_uart_unlock((uint8_t)port_id);
    return ret < 0 ? OPRT_OS_ADAPTER_UART_SEND_FAILED : ret;
}

void tkl_uart_rx_irq_cb_reg(TUYA_UART_NUM_E port_id, TUYA_UART_IRQ_CB rx_cb)
{
    if ((unsigned)port_id >= TUYA_UART_NUM_MAX || (unsigned)port_id >= TKL_UART_PORT_MAX) {
        return;
    }
    if (jieli_uart_lock((uint8_t)port_id) != OPRT_OK) return;
    if (s_uart_deinit_pending[port_id]) {
        jieli_uart_unlock((uint8_t)port_id);
        return;
    }
#if defined(JIELI_SELECTED_CHIP_WL83)
    /* TAL calls this after tkl_uart_init(), so the handle is already open and
     * START has already run; the vendor ioctl only stores the callback pointer.
     * The wl82 SDK exposes no interrupt-event callback at all, so receive
     * notification stays unwired on that chip. */
    s_uart_rx_cb[port_id] = rx_cb;
    if (rx_cb == NULL || s_uart_handles[port_id] == NULL) {
        s_uart_rx_active[port_id] = 0u;
        if (s_uart_handles[port_id] != NULL) {
            (void)dev_ioctl(s_uart_handles[port_id],
                            jieli_uart_ioctl(JIELI_UART_IOCTL_SET_IRQ_EVENT_CB), 0u);
        }
        if (s_uart_rx_sem[port_id] != NULL) {
            (void)tkl_semaphore_post(s_uart_rx_sem[port_id]);
        }
        jieli_uart_unlock((uint8_t)port_id);
        return;
    }
    /* Publish "should run" before anything else: if a previous task is still
     * exiting, it re-reads this flag and keeps running rather than leaving the
     * port with no consumer. */
    s_uart_rx_active[port_id] = 1;
    if (s_uart_rx_sem[port_id] == NULL &&
        tkl_semaphore_create_init(&s_uart_rx_sem[port_id], 0u, 1u) != OPRT_OK) {
        s_uart_rx_sem[port_id] = NULL;
        s_uart_rx_active[port_id] = 0;
        jieli_uart_unlock((uint8_t)port_id);
        return;
    }
    if (s_uart_rx_thread[port_id] == NULL) {
        if (tkl_thread_create(&s_uart_rx_thread[port_id], "tuya_uart_rx", TKL_UART_RX_TASK_STACK, 3u,
                              jieli_uart_rx_task, (void *)(uintptr_t)port_id) != OPRT_OK) {
            s_uart_rx_active[port_id] = 0;
            s_uart_rx_thread[port_id] = NULL;
            s_uart_rx_cb[port_id] = NULL;
            jieli_uart_unlock((uint8_t)port_id);
            return;
        }
    }
    if (dev_ioctl(s_uart_handles[port_id], jieli_uart_ioctl(JIELI_UART_IOCTL_SET_IRQ_EVENT_CB),
                  (u32)(uintptr_t)s_uart_irq_event_cb[port_id]) < 0) {
        s_uart_rx_active[port_id] = 0;
        s_uart_rx_cb[port_id] = NULL;
        (void)tkl_semaphore_post(s_uart_rx_sem[port_id]);
    }
#else
    s_uart_rx_cb[port_id] = rx_cb;
    if (rx_cb == NULL || s_uart_handles[port_id] == NULL) {
        s_uart_rx_active[port_id] = 0u;
        jieli_uart_unlock((uint8_t)port_id);
        return;
    }
    if (s_uart_rx_thread[port_id] == NULL) {
        s_uart_rx_active[port_id] = 1;
        if (tkl_thread_create(&s_uart_rx_thread[port_id], "tuya_uart_rx", TKL_UART_RX_TASK_STACK, 4u,
                              jieli_uart_poll_task, (void *)(uintptr_t)port_id) != OPRT_OK) {
            s_uart_rx_active[port_id] = 0;
            s_uart_rx_thread[port_id] = NULL;
        }
    } else {
        /* A previous task is still winding down; keep it alive rather than
         * leaving the port with a callback and no poller. */
        s_uart_rx_active[port_id] = 1;
    }
#endif
    jieli_uart_unlock((uint8_t)port_id);
}

void tkl_uart_tx_irq_cb_reg(TUYA_UART_NUM_E port_id, TUYA_UART_IRQ_CB tx_cb)
{
    (void)port_id;
    (void)tx_cb;
}

int tkl_uart_read(TUYA_UART_NUM_E port_id, void *buff, uint16_t len)
{
    if ((unsigned)port_id >= TUYA_UART_NUM_MAX || (unsigned)port_id >= TKL_UART_PORT_MAX || buff == NULL) {
        return OPRT_INVALID_PARM;
    }
    if (jieli_uart_lock((uint8_t)port_id) != OPRT_OK) return OPRT_COM_ERROR;
    if (s_uart_deinit_pending[port_id] || s_uart_handles[port_id] == NULL) {
        jieli_uart_unlock((uint8_t)port_id);
        return OPRT_INVALID_PARM;
    }
    int ret = dev_read(s_uart_handles[port_id], buff, len);
    jieli_uart_unlock((uint8_t)port_id);
    return ret < 0 ? OPRT_OS_ADAPTER_UART_READ_FAILED : ret;
}

OPERATE_RET tkl_uart_set_tx_int(TUYA_UART_NUM_E port_id, BOOL_T enable)
{
    (void)port_id;
    (void)enable;
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_uart_set_rx_flowctrl(TUYA_UART_NUM_E port_id, BOOL_T enable)
{
    (void)port_id;
    (void)enable;
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_uart_wait_for_data(TUYA_UART_NUM_E port_id, int timeout_ms)
{
    (void)port_id;
    (void)timeout_ms;
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_uart_ioctl(TUYA_UART_NUM_E port_id, uint32_t cmd, void *arg)
{
    (void)port_id;
    (void)cmd;
    (void)arg;
    return OPRT_NOT_SUPPORTED;
}
