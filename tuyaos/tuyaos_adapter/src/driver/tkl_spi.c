#include "jieli/jieli_gpio_map.h"
#include "tkl_spi.h"
#include "jieli/jieli_pinmux_internal.h"
#include "tuya_error_code.h"

#include <stdint.h>

#include "device.h"
#include "system/spinlock.h"
#include "asm/spi.h"

#if defined(JIELI_SELECTED_CHIP_WL83)
#include "asm/gpio.h"

JIELI_CHECK_PIN(JIELI_BOARD_SPI0_CLK_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_SPI0_DO_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_SPI0_DI_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_SPI1_CLK_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_SPI1_DO_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_SPI1_DI_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_SPI2_CLK_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_SPI2_DO_PIN);
JIELI_CHECK_PIN(JIELI_BOARD_SPI2_DI_PIN);

/* The adapter owns all three controllers: the platform strips the vendor
 * board's spi nodes, so these are the only registrations of those names.
 *
 * The pins come from the board header and can be moved at run time with
 * tkl_io_pinmux_config(pin, TUYA_SPIn_CLK/MOSI/MISO) before the first
 * tkl_spi_init(): the vendor driver latches whatever is in this struct at
 * dev_open(), so the request has to be in place by then. Port A holds the IIC
 * adapter's pins, PB4/PB5 are this adapter's UART2 pads and PB8..PB13 carry
 * the MCPWM channels, which is why the board defaults avoid them.
 *
 * CS is left unconnected: the vendor driver has no automatic chip-select on a
 * dev_write/dev_read, and the vendor master example drives CS as a plain GPIO
 * around each transfer. tkl_spi_send/tkl_spi_recv keep the same contract. */
static const spi_io_t s_spi_defaults[] = {
    {
        .cs_pin  = -1,
        .di_pin  = JIELI_BOARD_SPI0_DI_PIN,
        .do_pin  = JIELI_BOARD_SPI0_DO_PIN,
        .clk_pin = JIELI_BOARD_SPI0_CLK_PIN,
        .d2_pin  = -1,
        .d3_pin  = -1,
    },
    {
        .cs_pin  = -1,
        .di_pin  = JIELI_BOARD_SPI1_DI_PIN,
        .do_pin  = JIELI_BOARD_SPI1_DO_PIN,
        .clk_pin = JIELI_BOARD_SPI1_CLK_PIN,
        .d2_pin  = -1,
        .d3_pin  = -1,
    },
    {
        .cs_pin  = -1,
        .di_pin  = JIELI_BOARD_SPI2_DI_PIN,
        .do_pin  = JIELI_BOARD_SPI2_DO_PIN,
        .clk_pin = JIELI_BOARD_SPI2_CLK_PIN,
        .d2_pin  = -1,
        .d3_pin  = -1,
    },
};

static struct spi_platform_data s_spi0_pd = {
    .clk                = 1000000,
    .mode               = SPI_STD_MODE,
    .priority           = 6,
    .cpu_id             = 1,
    .hd_level           = 0,
    .attr               = SPI_SCLK_L_UPL_SMPH,
    .role               = SPI_MODE_MASTER,
    .sync_wait_timeout  = 1000,
    .irq                = IRQ_SPI0_IDX,
    .reg                = JL_SPI0,
};

static struct spi_platform_data s_spi1_pd = {
    .clk                = 1000000,
    .mode               = SPI_STD_MODE,
    .priority           = 6,
    .cpu_id             = 1,
    .hd_level           = 0,
    .attr               = SPI_SCLK_L_UPL_SMPH,
    .role               = SPI_MODE_MASTER,
    .sync_wait_timeout  = 1000,
    .irq                = IRQ_SPI1_IDX,
    .reg                = JL_SPI1,
};

static struct spi_platform_data s_spi2_pd = {
    .clk                = 1000000,
    .mode               = SPI_STD_MODE,
    .priority           = 6,
    .cpu_id             = 1,
    .hd_level           = 0,
    .attr               = SPI_SCLK_L_UPL_SMPH,
    .role               = SPI_MODE_MASTER,
    .sync_wait_timeout  = 1000,
    .irq                = IRQ_SPI2_IDX,
    .reg                = JL_SPI2,
};

REGISTER_DEVICE(spi1_node) = { "spi1", &spi_dev_ops, (void *)&s_spi1_pd };
REGISTER_DEVICE(spi0_node) = { "spi0", &spi_dev_ops, (void *)&s_spi0_pd };
REGISTER_DEVICE(spi2_node) = { "spi2", &spi_dev_ops, (void *)&s_spi2_pd };

static struct spi_platform_data *s_spi_pd[3] = {&s_spi0_pd, &s_spi1_pd, &s_spi2_pd};

/* Fold in whatever tkl_io_pinmux_config() recorded for this port. Must run
 * before dev_open() because that is where the vendor driver muxes the pins. */
static void jieli_spi_apply_requested_pins(TUYA_SPI_NUM_E port)
{
    uint32_t clk_pin;
    uint32_t do_pin;
    uint32_t di_pin;
    struct spi_platform_data *pd;

    if ((uint32_t)port >= sizeof(s_spi_pd) / sizeof(s_spi_pd[0])) {
        return;
    }
    pd = s_spi_pd[port];
    pd->io = s_spi_defaults[port];
    jieli_pinmux_spi_pins_get(port, &clk_pin, &do_pin, &di_pin);
    if (clk_pin != UINT32_MAX) pd->io.clk_pin = (int)clk_pin;
    if (do_pin != UINT32_MAX) pd->io.do_pin = (int)do_pin;
    if (di_pin != UINT32_MAX) pd->io.di_pin = (int)di_pin;
}
#else

/* WL82 picks one pin group out of the SDK's fixed table, and reads the clock
 * from platform data at dev_open(). The board selects a complete SDK route.
 *
 * asm/spi.h needs the pin macros and the register map from the chip headers,
 * and its own SPI_STD_MODE enum is commented out, so the mode comes from
 * device/spiflash.h's identical enum value. */
#include "asm/gpio.h"
#include "asm/WL82.h"
#include "asm/hwi.h"
#include "asm/clock.h"
#define SPI_STD_MODE 1

/* SDK macros emit const templates. Register stable RAM copies: spi_init keeps
 * the pointer and spi_open reads its fields. Never write to the templates. */
static struct spi_platform_data s_wl82_pd[3];

SPI1_PLATFORM_DATA_BEGIN(s_spi1_pd)
    .clk    = 1000000,
    .mode   = SPI_STD_MODE,
#if defined(JIELI_BOARD_SPI1_GROUP_A) == defined(JIELI_BOARD_SPI1_GROUP_B)
#error "Select exactly one SPI1 pin group"
#elif defined(JIELI_BOARD_SPI1_GROUP_A)
    .port   = 'A',
#else
    .port   = 'B',
#endif
    .attr   = SPI_SCLK_L_UPL_SMPH | SPI_BIDIR_MODE,
SPI1_PLATFORM_DATA_END()


/* SPI0 and SPI2 are the other two controllers WL82 exposes. WL82 has no
 * per-pin SPI mux: each controller carries a fixed group table in asm/spi.h and
 * `port` picks the group. The defaults below are the groups this board can
 * actually use, and jieli_wl82_spi_pinmux_select() moves a controller to
 * another group before it is opened. */
SPI0_PLATFORM_DATA_BEGIN(s_spi0_pd)
    .clk    = 1000000,
    .mode   = SPI_STD_MODE,
    .port   = 'B',
    .attr   = SPI_SCLK_L_UPL_SMPH | SPI_BIDIR_MODE,
SPI0_PLATFORM_DATA_END()
REGISTER_DEVICE(spi0_node) = { "spi0", &spi_dev_ops, &s_wl82_pd[0] };

#if !JIELI_SPI2_UNAVAILABLE
SPI2_PLATFORM_DATA_BEGIN(s_spi2_pd)
    .clk    = 1000000,
    .mode   = SPI_STD_MODE,
#if defined(JIELI_BOARD_SPI2_GROUP_A) == defined(JIELI_BOARD_SPI2_GROUP_C)
#error "Select exactly one SPI2 pin group"
#elif defined(JIELI_BOARD_SPI2_GROUP_A)
    .port   = 'A',
#else
    .port   = 'C',
#endif
    .attr   = SPI_SCLK_L_UPL_SMPH | SPI_BIDIR_MODE,
SPI2_PLATFORM_DATA_END()
REGISTER_DEVICE(spi2_node) = { "spi2", &spi_dev_ops, &s_wl82_pd[2] };
#endif
REGISTER_DEVICE(spi1_node) = { "spi1", &spi_dev_ops, &s_wl82_pd[1] };

static const struct spi_platform_data *const s_wl82_template[] = {
    &s_spi0_pd, &s_spi1_pd,
#if !JIELI_SPI2_UNAVAILABLE
    &s_spi2_pd,
#endif
};
#endif

/* Keep the logical port numbers stable even when the board owns SPI2. */
#define TKL_SPI_PORT_MAX 3

static void *s_spi_handles[TKL_SPI_PORT_MAX];
static uint8_t s_spi_lsb_first[TKL_SPI_PORT_MAX];
static uint8_t s_spi_close_pending[TKL_SPI_PORT_MAX];

/* Never hold a spinlock across a blocking SDK call. One claim covers both
 * phases of a transfer, including all software bit-reversal chunks. */
DEFINE_SPINLOCK(s_spi_lock);
static uint8_t s_spi_busy[TKL_SPI_PORT_MAX];

static int spi_claim(unsigned port)
{
    int available;
    spin_lock(&s_spi_lock);
    available = !s_spi_busy[port];
    if (available) s_spi_busy[port] = 1;
    spin_unlock(&s_spi_lock);
    return available;
}

static void spi_release(unsigned port)
{
    spin_lock(&s_spi_lock);
    s_spi_busy[port] = 0;
    spin_unlock(&s_spi_lock);
}

/* Do not lose a handle on an SDK close failure or transfer on a failed open. */
static OPERATE_RET jieli_spi_close(TUYA_SPI_NUM_E port)
{
    if (s_spi_handles[port] != NULL && dev_close(s_spi_handles[port]) != 0) {
        s_spi_close_pending[port] = 1u;
        return OPRT_COM_ERROR;
    }
    s_spi_handles[port] = NULL;
    s_spi_lsb_first[port] = 0u;
    s_spi_close_pending[port] = 0u;
    return OPRT_OK;
}

int jieli_spi_port_is_open(TUYA_SPI_NUM_E port)
{
    if ((uint32_t)port >= TKL_SPI_PORT_MAX) return 0;
    /* Pinmux must not release pins during dev_open or dev_close. */
    spin_lock(&s_spi_lock);
    int in_use = s_spi_busy[port] || s_spi_handles[port] != NULL;
    spin_unlock(&s_spi_lock);
    return in_use;
}

#if defined(JIELI_SELECTED_CHIP_WL82)
static int8_t s_wl82_spi_pin_group[TKL_SPI_PORT_MAX] = {-1, -1, -1};

static OPERATE_RET spi_select_group(uint32_t spi_port, uint32_t group)
{
    if ((spi_port == 2u && JIELI_SPI2_UNAVAILABLE) || spi_port >= TKL_SPI_PORT_MAX ||
        (spi_port == 0u && group != 1u) ||
        (spi_port == 1u && group > 1u) ||
        (spi_port == 2u && group != 0u && group != 2u)) {
        return OPRT_NOT_SUPPORTED;
    }
    if (s_spi_close_pending[spi_port]) return OPRT_COM_ERROR;
    if (s_wl82_spi_pin_group[spi_port] >= 0 && s_wl82_spi_pin_group[spi_port] != (int8_t)group) {
        /* Pinmux is configured one signal at a time. Do not let a later signal
         * silently move the whole peripheral away from the earlier one. */
        return OPRT_INVALID_PARM;
    }
    /* Pinmux holds its IRQ lock. A live port already has the selected
     * group, so only init may issue IOCTL_SPI_SET_PORT. */
    if (s_spi_handles[spi_port] != NULL) {
        return s_wl82_spi_pin_group[spi_port] == (int8_t)group ? OPRT_OK : OPRT_RESOURCE_NOT_READY;
    }
    s_wl82_spi_pin_group[spi_port] = (int8_t)group;
    return OPRT_OK;
}

OPERATE_RET jieli_wl82_spi_pinmux_select(uint32_t port, uint32_t group)
{
    if (port >= TKL_SPI_PORT_MAX) return OPRT_NOT_SUPPORTED;
    if (!spi_claim(port)) return OPRT_RESOURCE_NOT_READY;
    OPERATE_RET rt = spi_select_group(port, group);
    spi_release(port);
    return rt;
}
#endif

static const char *jieli_spi_device_name(TUYA_SPI_NUM_E port)
{
    switch (port) {
    case TUYA_SPI_NUM_0: return "spi0";
    case TUYA_SPI_NUM_1: return "spi1";
    case TUYA_SPI_NUM_2: return "spi2";
    default:             return NULL;
    }
}

static int jieli_spi_valid(TUYA_SPI_NUM_E port)
{
    return port < TUYA_SPI_NUM_MAX && port < TKL_SPI_PORT_MAX &&
           jieli_spi_device_name(port) != NULL;
}

/* The vendor path is byte oriented and clocks MSB first; the SDK offers no
 * bit-order register, and its own LSB demo reverses the bits in software. Do
 * the same here so TUYA_SPI_ORDER_LSB2MSB means what it says.
 *
 * Only LSB-first writes need a scratch buffer. Reverse reads in place. */
#define JIELI_SPI_REVERSE_CHUNK 64u

static uint8_t jieli_spi_reverse_byte(uint8_t value)
{
    value = (uint8_t)(((value & 0xF0u) >> 4) | ((value & 0x0Fu) << 4));
    value = (uint8_t)(((value & 0xCCu) >> 2) | ((value & 0x33u) << 2));
    value = (uint8_t)(((value & 0xAAu) >> 1) | ((value & 0x55u) << 1));
    return value;
}

static void jieli_spi_reverse_bits(const uint8_t *from, uint8_t *to, uint32_t size)
{
    uint32_t i;

    for (i = 0u; i < size; i++) {
        to[i] = jieli_spi_reverse_byte(from[i]);
    }
}

static OPERATE_RET spi_io_result(int ret, uint32_t size)
{
#if defined(JIELI_SELECTED_CHIP_WL82)
    if (ret == 0) return OPRT_OK;
#endif
    return ret == (int)size ? OPRT_OK : OPRT_OS_ADAPTER_SPI_BUS_ERR;
}

static OPERATE_RET jieli_spi_write(void *handle, uint8_t *data, uint32_t size, int lsb_first)
{
    if (!lsb_first) return spi_io_result(dev_write(handle, data, size), size);

    uint8_t scratch[JIELI_SPI_REVERSE_CHUNK];
    while (size) {
        uint32_t chunk = size < sizeof(scratch) ? size : sizeof(scratch);
        jieli_spi_reverse_bits(data, scratch, chunk);
        OPERATE_RET rt = spi_io_result(dev_write(handle, scratch, chunk), chunk);
        if (rt != OPRT_OK) return rt;
        data += chunk;
        size -= chunk;
    }
    return OPRT_OK;
}

static OPERATE_RET jieli_spi_read(void *handle, uint8_t *data, uint32_t size, int lsb_first)
{
    OPERATE_RET rt = spi_io_result(dev_read(handle, data, size), size);
    if (rt == OPRT_OK && lsb_first) jieli_spi_reverse_bits(data, data, size);
    return rt;
}

static OPERATE_RET spi_open_port(TUYA_SPI_NUM_E port, const TUYA_SPI_BASE_CFG_T *cfg)
{
    if (cfg == NULL) {
        return OPRT_INVALID_PARM;
    }
    if (port == TUYA_SPI_NUM_2 && JIELI_SPI2_UNAVAILABLE) {
        return OPRT_NOT_SUPPORTED;
    }
    if (s_spi_close_pending[port]) return OPRT_COM_ERROR;
    if (cfg->freq_hz == 0u) {
        return OPRT_INVALID_PARM;
    }
    if (cfg->role != TUYA_SPI_ROLE_MASTER) {
        /* Slave has no data path through the device layer. */
        return OPRT_NOT_SUPPORTED;
    }
    if (cfg->databits != TUYA_SPI_DATA_BIT8) {
        /* The vendor transfers are byte counts; there is no 16-bit frame. */
        return OPRT_NOT_SUPPORTED;
    }
#if defined(JIELI_SELECTED_CHIP_WL83)
    {
        uint32_t attr;
        switch (cfg->mode) {
        case TUYA_SPI_MODE0: attr = SPI_SCLK_L_UPL_SMPH; break;
        case TUYA_SPI_MODE1: attr = SPI_SCLK_L_UPH_SMPL; break;
        case TUYA_SPI_MODE2: attr = SPI_SCLK_H_UPH_SMPL; break;
        case TUYA_SPI_MODE3: attr = SPI_SCLK_H_UPL_SMPH; break;
        default: return OPRT_INVALID_PARM;
        }
        if (s_spi_handles[port] != NULL && s_spi_pd[port]->attr != attr) {
            return OPRT_NOT_SUPPORTED;
        }
        s_spi_pd[port]->attr = attr;
    }
#else
    if (cfg->mode != TUYA_SPI_MODE0) {
        /* WL82 templates use idle low, update falling, sample rising. */
        return OPRT_NOT_SUPPORTED;
    }
#endif
#if defined(JIELI_SELECTED_CHIP_WL82)
    /* The SDK divides clk_get("spi") by pd->clk with truncation and
     * clamps the divider to [1,256]. Round the divider up first so the
     * bus cannot run faster than the peripheral requested. */
    int source = clk_get("spi");
    if (source <= 0) return OPRT_COM_ERROR;
    uint32_t divider = 1u + ((uint32_t)source - 1u) / cfg->freq_hz;
    if (divider > 256u) return OPRT_NOT_SUPPORTED;
    uint32_t rate = (uint32_t)source / divider;
    if (!rate) return OPRT_NOT_SUPPORTED;
    if (s_spi_handles[port] != NULL) {
        /* A live device may have CS asserted. Require explicit deinit
         * before changing a configuration latched by dev_open(). */
        if (s_wl82_pd[port].clk != rate) return OPRT_RESOURCE_NOT_READY;
    } else {
        s_wl82_pd[port] = *s_wl82_template[port];
        s_wl82_pd[port].clk = rate;
    }
#endif

    if (s_spi_handles[port] == NULL) {
#if defined(JIELI_SELECTED_CHIP_WL82)
        if (!jieli_wl82_spi_claim_default((unsigned)port)) return OPRT_NOT_SUPPORTED;
#else
        jieli_spi_apply_requested_pins(port);
        const spi_io_t *io = &s_spi_pd[port]->io;
        if (io->clk_pin == io->do_pin || io->clk_pin == io->di_pin || io->do_pin == io->di_pin ||
            jieli_pinmux_uart_busy(io->clk_pin) || jieli_pinmux_uart_busy(io->do_pin) ||
            jieli_pinmux_uart_busy(io->di_pin) ||
            jieli_media_pin_reserved(io->clk_pin) || jieli_media_pin_reserved(io->do_pin) ||
            jieli_media_pin_reserved(io->di_pin)) {
            return OPRT_INVALID_PARM;
        }
#endif
        s_spi_handles[port] = dev_open((char *)jieli_spi_device_name(port), NULL);
        if (s_spi_handles[port] == NULL) {
#if defined(JIELI_SELECTED_CHIP_WL82)
            jieli_wl82_spi_finish_open(port, 0, 0);
#endif
            return OPRT_NOT_SUPPORTED;
        }
#if defined(JIELI_SELECTED_CHIP_WL82)
        /* dev_open() muxed the group the platform data names; a group selected
         * by jieli_wl82_spi_pinmux_select() before the open still has to be
         * applied here. */
        if (s_wl82_spi_pin_group[port] >= 0 &&
            dev_ioctl(s_spi_handles[port], IOCTL_SPI_SET_PORT,
                      (u32)s_wl82_spi_pin_group[port]) != 0) {
            if (jieli_spi_close(port) == OPRT_OK) jieli_wl82_spi_finish_open(port, 0, 0);
            return OPRT_OS_ADAPTER_SPI_INIT_FAILED;
        }
        if (s_wl82_spi_pin_group[port] < 0) s_wl82_spi_pin_group[port] = s_wl82_pd[port].port - 'A';
        jieli_wl82_spi_finish_open(port, 1, 0);
#endif
    }
#if defined(JIELI_SELECTED_CHIP_WL83)
    if (dev_ioctl(s_spi_handles[port], IOCTL_SPI_SET_BAUDRATE, cfg->freq_hz) < 0) {
        (void)jieli_spi_close(port);
        return OPRT_OS_ADAPTER_SPI_INIT_FAILED;
    }
#endif
    s_spi_lsb_first[port] = (cfg->bitorder == TUYA_SPI_ORDER_LSB2MSB) ? 1u : 0u;
    return OPRT_OK;
}

OPERATE_RET tkl_spi_init(TUYA_SPI_NUM_E port, const TUYA_SPI_BASE_CFG_T *cfg)
{
    if (!jieli_spi_valid(port)) return OPRT_INVALID_PARM;
    if (!spi_claim(port)) return OPRT_RESOURCE_NOT_READY;
    OPERATE_RET rt = spi_open_port(port, cfg);
    spi_release(port);
    return rt;
}

OPERATE_RET tkl_spi_deinit(TUYA_SPI_NUM_E port)
{
    if (!jieli_spi_valid(port)) return OPRT_INVALID_PARM;
    if (!spi_claim(port)) return OPRT_RESOURCE_NOT_READY;
    if (s_spi_handles[port] == NULL) {
        spi_release(port);
        return OPRT_OK;
    }
    OPERATE_RET rt = jieli_spi_close(port);
#if defined(JIELI_SELECTED_CHIP_WL82)
    if (rt == OPRT_OK) {
        s_wl82_spi_pin_group[port] = -1;
        jieli_wl82_spi_finish_open(port, 0, 1);
    }
#endif
    spi_release(port);
    return rt;
}

static OPERATE_RET spi_exchange(TUYA_SPI_NUM_E port, void *tx, uint32_t tx_len, void *rx, uint32_t rx_len)
{
    void *handle = s_spi_handles[port];
    int lsb = s_spi_lsb_first[port];
    if (!handle || s_spi_close_pending[port]) return OPRT_INVALID_PARM;

#if defined(JIELI_SELECTED_CHIP_WL83)
    if (tx && rx && tx_len == rx_len && !lsb) {
        spi_fdx_data_t fdx = {0};
        fdx.send_buf = (u8 *)tx;
        fdx.recv_buf = (u8 *)rx;
        fdx.len = tx_len;
        int ret = dev_ioctl(handle, IOCTL_SPI_FDX_TR_DATA, (u32)(uintptr_t)&fdx);
        return ret < 0 ? OPRT_OS_ADAPTER_SPI_BUS_ERR : OPRT_OK;
    }
#endif
    /* WL82 and software LSB-first transfers are half duplex. */
    if (tx) {
        OPERATE_RET rt = jieli_spi_write(handle, tx, tx_len, lsb);
        if (rt != OPRT_OK) return rt;
    }
    return rx ? jieli_spi_read(handle, rx, rx_len, lsb) : OPRT_OK;
}

OPERATE_RET tkl_spi_transfer_with_length(TUYA_SPI_NUM_E port, void *tx, uint32_t tx_len, void *rx, uint32_t rx_len)
{
    if (!jieli_spi_valid(port) || (!tx && !rx) ||
        (tx && (!tx_len || tx_len > SPI_MAX_SIZE)) || (rx && (!rx_len || rx_len > SPI_MAX_SIZE))) {
        return OPRT_INVALID_PARM;
    }
    if (!spi_claim(port)) return OPRT_RESOURCE_NOT_READY;
    OPERATE_RET rt = spi_exchange(port, tx, tx_len, rx, rx_len);
    spi_release(port);
    return rt;
}

OPERATE_RET tkl_spi_send(TUYA_SPI_NUM_E port, void *data, uint32_t size)
{
    return tkl_spi_transfer_with_length(port, data, size, NULL, 0);
}

OPERATE_RET tkl_spi_recv(TUYA_SPI_NUM_E port, void *data, uint32_t size)
{
    return tkl_spi_transfer_with_length(port, NULL, 0, data, size);
}

OPERATE_RET tkl_spi_transfer(TUYA_SPI_NUM_E port, void *tx, void *rx, uint32_t length)
{
    return tkl_spi_transfer_with_length(port, tx, length, rx, length);
}

OPERATE_RET tkl_spi_abort_transfer(TUYA_SPI_NUM_E port)
{
    (void)port;
    /* Transfers are synchronous and are not interruptible from another
     * context; there is nothing left to abort by the time this returns. */
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_spi_get_status(TUYA_SPI_NUM_E port, TUYA_SPI_STATUS_T *status)
{
    (void)port;
    (void)status;
    /* No busy/error status register is surfaced through the device layer; the
     * result of the last call is its return code. */
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_spi_irq_init(TUYA_SPI_NUM_E port, TUYA_SPI_IRQ_CB cb)
{
    (void)port;
    (void)cb;
    /* Synchronous transfers have no completion event to deliver. */
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_spi_irq_enable(TUYA_SPI_NUM_E port)
{
    (void)port;
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_spi_irq_disable(TUYA_SPI_NUM_E port)
{
    (void)port;
    return OPRT_NOT_SUPPORTED;
}

int32_t tkl_spi_get_data_count(TUYA_SPI_NUM_E port)
{
    (void)port;
    /* Byte-exact synchronous calls: the count is the caller's size on success
     * and there is no in-flight transfer to report between calls. */
    return 0;
}

OPERATE_RET tkl_spi_ioctl(TUYA_SPI_NUM_E port, uint32_t cmd, void *args)
{
    (void)port;
    (void)cmd;
    (void)args;
    /* No portable ioctl is defined by the TKL contract that this backend can
     * honour on both chips; CS is owned by the board or by the caller as GPIO. */
    return OPRT_NOT_SUPPORTED;
}

uint32_t tkl_spi_get_max_dma_data_length(void)
{
    /* Synchronous path: the whole buffer goes through dev_write/dev_read, whose
     * limit is the vendor's SPI_MAX_SIZE. Reported so callers can chunk. */
    return SPI_MAX_SIZE;
}
