/**
 * @file jieli_gpio_map.h
 * @brief Chip pin numbers shared by board checks and runtime GPIO validation.
 * @copyright Copyright (c) 2026 Tuya Inc.
 */
#ifndef JIELI_GPIO_MAP_H
#define JIELI_GPIO_MAP_H

#include "tuya_kconfig.h"

/* Both the WL82 device registration and pinmux must agree on the backend.
 * PH0/PH1 intentionally use software IIC for the GC0310 camera. */
#if defined(JIELI_SELECTED_CHIP_WL82) && defined(JIELI_BOARD_IIC1_SCL_PIN) && defined(JIELI_BOARD_IIC1_SDA_PIN)
#define JIELI_IIC_PIN_PAIR(scl, sda, a, b)                                                                           \
    ((((scl) == (a)) && ((sda) == (b))) || (((scl) == (b)) && ((sda) == (a))))

#define JIELI_IIC1_IS_SOFTWARE                                                                                        \
    (!(JIELI_IIC_PIN_PAIR(JIELI_BOARD_IIC1_SCL_PIN, JIELI_BOARD_IIC1_SDA_PIN, IO_PORTA_07, IO_PORTA_08) ||               \
       JIELI_IIC_PIN_PAIR(JIELI_BOARD_IIC1_SCL_PIN, JIELI_BOARD_IIC1_SDA_PIN, IO_PORTC_01, IO_PORTC_02) ||               \
       JIELI_IIC_PIN_PAIR(JIELI_BOARD_IIC1_SCL_PIN, JIELI_BOARD_IIC1_SDA_PIN, IO_PORT_USB_DPA, IO_PORT_USB_DMA)))
#endif

/* Flat GPIO numbering uses 16 positions per port. Package bonding is board specific. */
#if defined(JIELI_SELECTED_CHIP_WL83)
/* A/B, C0..13, D/E, F0..5, FUSB and HUSB pairs. */
#define JIELI_PIN_EXISTS(p)                                                                                            \
    ((unsigned)(p) < 46u || ((unsigned)(p)-48u < 38u) || ((unsigned)(p)-96u < 2u) || ((unsigned)(p)-112u < 2u))
#else
#define JIELI_PIN_EXISTS(p) ((unsigned)(p) < 128u)
#endif

#if defined(JIELI_BOARD_CAMERA_SPI) || defined(JIELI_BOARD_SPI2_RESERVED)
#define JIELI_SPI2_UNAVAILABLE 1
#else
#define JIELI_SPI2_UNAVAILABLE 0
#endif

#if defined(JIELI_BOARD_CAMERA_DVP) || defined(JIELI_BOARD_CAMERA_SPI) || defined(ENABLE_BOARD_CAMERA_CSI2) ||         \
    defined(ENABLE_BOARD_CAMERA_DVP0)
#include "jieli_media.h"
_Static_assert(JIELI_PIN_EXISTS(JIELI_CAMERA_XCLK) && JIELI_PIN_EXISTS(JIELI_CAMERA_RESET) &&
                   JIELI_CAMERA_XCLK != JIELI_CAMERA_RESET,
               "Invalid camera clock/reset wiring");
#define JIELI_CAMERA_RESERVED(p) ((p) == JIELI_CAMERA_XCLK || (p) == JIELI_CAMERA_RESET)
#else
#define JIELI_CAMERA_RESERVED(p) 0
#endif
#if defined(ENABLE_JIELI_UART2) && defined(JIELI_SELECTED_CHIP_WL82)
#define JIELI_SERVICE_RESERVED(p) ((p) == JIELI_BOARD_UART2_TX_PIN || (p) == JIELI_BOARD_UART2_RX_PIN)
#else
#define JIELI_SERVICE_RESERVED(p) 0
#endif
/* The SDK console uses IO_PORTx_nn literals validated by board_facts. */
static inline int jieli_uart_pad(unsigned pin, const char *name)
{
    if (!name) return 0;
    for (unsigned i = 0; i < 10; ++i) {
        if (!name[i]) return 0;
    }
    if (name[9] < '0' || name[9] > '9' ||
        (name[10] && (name[10] < '0' || name[10] > '9' || name[11]))) return 0;
    unsigned bit = (unsigned)(name[9] - '0');
    if (name[10]) bit = bit * 10u + (unsigned)(name[10] - '0');
    return pin == (unsigned)(name[7] - 'A') * 16u + bit;
}

static inline int jieli_console_pin(unsigned pin)
{
#ifdef JIELI_BOARD_LOG_UART_TX_PIN
    if (jieli_uart_pad(pin, JIELI_BOARD_LOG_UART_TX_PIN)) return 1;
#endif
#ifdef JIELI_BOARD_LOG_UART_RX_PIN
    if (jieli_uart_pad(pin, JIELI_BOARD_LOG_UART_RX_PIN)) return 1;
#endif
#ifdef JIELI_BOARD_CLI_TX_PIN
    if (pin == JIELI_BOARD_CLI_TX_PIN || pin == JIELI_BOARD_CLI_RX_PIN) return 1;
#endif
#if defined(JIELI_BOARD_UART2_TX_PIN) && TUYA_UART_CLI_PORT == 2
    if (pin == JIELI_BOARD_UART2_TX_PIN || pin == JIELI_BOARD_UART2_RX_PIN) return 1;
#endif
#if defined(JIELI_BOARD_UART1_TX_PIN) && TUYA_UART_CLI_PORT == 1
    if (pin == JIELI_BOARD_UART1_TX_PIN || pin == JIELI_BOARD_UART1_RX_PIN) return 1;
#endif
#ifdef JIELI_BOARD_HAS_SERVICE_UART
    if (jieli_uart_pad(pin, JIELI_BOARD_SERVICE_UART_TX_PIN) ||
        jieli_uart_pad(pin, JIELI_BOARD_SERVICE_UART_RX_PIN)) return 1;
#endif
    (void)pin;
    return 0;
}

#if defined(JIELI_SELECTED_CHIP_WL82)
static inline int jieli_wl82_fixed_pin(unsigned pin)
{
    if (jieli_console_pin(pin)) return 1;
#if defined(ENABLE_I2C) && defined(JIELI_BOARD_IIC0_SCL_PIN)
    if (pin == JIELI_BOARD_IIC0_SCL_PIN || pin == JIELI_BOARD_IIC0_SDA_PIN) return 1;
#endif
    (void)pin;
    return 0;
}
#endif

static inline int jieli_media_pin_reserved(unsigned pin)
{
#if defined(ENABLE_MCU8080) && defined(ENABLE_DISPLAY) && defined(JIELI_SELECTED_CHIP_WL82)
    if (pin == JIELI_BOARD_LCD_DC_PIN || pin == JIELI_BOARD_LCD_RST_PIN || pin == JIELI_BOARD_LCD_TE_PIN)
        return 1;
#endif
#if defined(JIELI_BOARD_HAS_DISPLAY) && defined(JIELI_SELECTED_CHIP_WL83)
    if (pin == JIELI_BOARD_DISPLAY_RESET_PIN || pin == JIELI_BOARD_DISPLAY_BACKLIGHT_PIN)
        return 1;
#endif
#ifdef JIELI_CAMERA_BUS_PINS
    static const int bus[] = JIELI_CAMERA_BUS_PINS;
    for (unsigned i = 0; i < sizeof(bus) / sizeof(bus[0]); i++) {
        if (bus[i] >= 0 && (unsigned)bus[i] == pin)
            return 1;
    }
#endif
#if defined(JIELI_BOARD_CAMERA_DVP) || defined(ENABLE_BOARD_CAMERA_DVP0)
    static const int data[] = JIELI_DVP_DATA;
    for (unsigned i = 0; i < sizeof(data) / sizeof(data[0]); i++) {
        if (data[i] >= 0 && (unsigned)data[i] == pin)
            return 1;
    }
#endif
    (void)pin;
    return JIELI_CAMERA_RESERVED(pin);
}
#if defined(JIELI_SELECTED_CHIP_WL82)
#define JIELI_PWM_PIN_RESERVED(p) (jieli_media_pin_reserved(p) || JIELI_SERVICE_RESERVED(p) || jieli_wl82_fixed_pin(p))
#else
#define JIELI_PWM_PIN_RESERVED(p) (jieli_media_pin_reserved(p) || JIELI_SERVICE_RESERVED(p))
#endif

#define JIELI_CHECK_PIN(p) _Static_assert(JIELI_PIN_EXISTS(p), #p " is not a valid chip GPIO")

#endif
