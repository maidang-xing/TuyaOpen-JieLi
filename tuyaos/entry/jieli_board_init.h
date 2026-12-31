/**
 * @file jieli_board_init.h
 * @brief Board startup hooks for the JieLi demo_hello device table.
 * @copyright Copyright (c) 2026 Tuya Inc.
 */
#ifndef JIELI_BOARD_INIT_H
#define JIELI_BOARD_INIT_H

#ifdef ENABLE_AUDIO
#include "tuya_board_audio_config.h"
#endif
#include "server/audio_dev.h"

#include "otg.h"
#if defined(JIELI_BOARD_CAMERA_DVP) || defined(JIELI_BOARD_CAMERA_SPI)
#include "jieli_media.h"
#endif

static const struct otg_dev_data otg_data = {
#if defined(JIELI_SELECTED_CHIP_WL83)
    .usb_dev_en = TCFG_USB_DEVICE,
#else
    .usb_dev_en = 0x03,
#endif
    .slave_online_cnt = 10,
    .slave_offline_cnt = 10,
    .host_online_cnt = 10,
    .host_offline_cnt = 10,
    .detect_mode = OTG_SLAVE_MODE | OTG_CHARGE_MODE,
    .detect_time_interval = 50,
};

#if defined(JIELI_SELECTED_CHIP_WL83) && defined(CONFIG_VIDEO0_ENABLE)
#include "device/video/video.h"
#include "device/video/camera.h"
#include "device/video/fb.h"
#include "server/video_engine.h"
static const struct camera_platform_data tuya_camera0_data = {
    .iic_sel        = TCFG_VIDEO0_IIC_SEL,
    .xclk_gpio      = TCFG_VIDEO0_XCLK,
    .pwdn_gpio      = TCFG_VIDEO0_PWDN,
    .reset_gpio     = TCFG_VIDEO0_RESET,
    .online_detect  = NULL,
    .power_value    = 0,
    .interface      = TCFG_VIDEO0_INTERFACE,
#if TCFG_VIDEO0_INTERFACE == 2
    .csi2 = {
        .data_lane_num = 1,
        .clk_rmap = JIELI_CSI_CLK,
        .clk_inv  = 0,
        .d0_rmap  = JIELI_CSI_D0,
        .d0_inv   = 0,
        .tval_hstt = 12,
        .tval_stto = 12,
    },
#elif TCFG_VIDEO0_INTERFACE == 0
    .dvp = {
        .group_port  = JIELI_DVP_GROUP,
        .reverse     = 0,
        .shift       = 0,
        .timing_mode = 0,
        .scan_mode   = 0,
        .width_mode  = 0,
        .h_blank     = 0,
        .v_blank     = 0,
        .pclk_gpio   = JIELI_DVP_PCLK,
        .vsync_gpio  = JIELI_DVP_VSYNC,
        .hsync_gpio  = JIELI_DVP_HSYNC,
        .data_gpio   = JIELI_DVP_DATA,
    },
#else
#error Unsupported TCFG_VIDEO0_INTERFACE
#endif
};
static const struct video_subdevice_data tuya_video0_subdev[] = {
    { VIDEO_TAG_CAMERA, (void *)&tuya_camera0_data },
};
static const struct video_platform_data tuya_video0_data = {
    .data = tuya_video0_subdev,
    .num  = ARRAY_SIZE(tuya_video0_subdev),
};
#elif defined(JIELI_BOARD_CAMERA_DVP)
/* TDD owns the sensor reset and IIC setup. */
#include "video.h"
#include "camera.h"
static const struct camera_platform_data tuya_camera0_data = {
    .xclk_gpio      = JIELI_CAMERA_XCLK,
    .reset_gpio     = -1,
    .pwdn_gpio      = -1,
    .power_value    = 0,
    .interface      = SEN_INTERFACE0,
    .dvp = {
        .pclk_gpio  = JIELI_DVP_PCLK,
        .hsync_gpio = JIELI_DVP_HSYNC,
        .vsync_gpio = JIELI_DVP_VSYNC,
        .group_port = JIELI_DVP_GROUP,
        .data_gpio  = JIELI_DVP_DATA,
    },
};
static const struct video_subdevice_data tuya_video0_subdev[] = {
    { VIDEO_TAG_CAMERA, (void *)&tuya_camera0_data },
};
static const struct video_platform_data tuya_video0_data = {
    .data = tuya_video0_subdev,
    .num  = ARRAY_SIZE(tuya_video0_subdev),
};
#elif defined(JIELI_BOARD_CAMERA_SPI)
/* The J4 stream uses SPI2. Leave the ISC group A pads unclaimed. */
#include "video.h"
#include "camera.h"
#include "asm/spi.h"
static const struct camera_platform_data tuya_camera1_data = {
    .xclk_gpio      = JIELI_CAMERA_XCLK,
    .reset_gpio     = JIELI_CAMERA_RESET,
    .pwdn_gpio      = -1,
    .power_value    = 0,
    .interface      = -1,
    .dvp = {
        .pclk_gpio  = -1,
        .hsync_gpio = -1,
        .vsync_gpio = -1,
        .group_port = -1,
        .data_gpio  = { -1, -1, -1, -1, -1, -1, -1, -1, -1, -1 },
    },
};
static const struct video_subdevice_data tuya_video1_subdev[] = {
    { VIDEO_TAG_CAMERA, (void *)&tuya_camera1_data },
};
static const struct video_platform_data tuya_video1_data = {
    .data = tuya_video1_subdev,
    .num  = ARRAY_SIZE(tuya_video1_subdev),
};
SPI2_PLATFORM_DATA_BEGIN(tuya_spi2_data)
    .clk  = 40000000,
    .mode = SPI_DUAL_MODE,
    .port = JIELI_CAMERA_SPI_PORT,
    .attr = TCFG_SPI_ATTR,
SPI2_PLATFORM_DATA_END()
#endif

#if defined(CONFIG_BT_ENABLE) || defined(CONFIG_WIFI_ENABLE)
#include "wifi/wifi_connect.h"

/* SDK defaults in 11b, 11g, 11n order. WL83 follows demo_wifi_ext. */
const struct wifi_calibration_param wifi_calibration_param = {
    .xosc_l = 0xb,
    .xosc_r = 0xb,
    .pa_trim_data = {1, 7, 4, 7, 11, 1, 7},
#if defined(JIELI_SELECTED_CHIP_WL83)
    .mcs_dgain = {50, 50, 50, 50, 72, 72, 85, 80, 64, 64, 62, 52, 72, 90, 80, 64, 64, 64, 50, 43},
#else
    .mcs_dgain = {45, 45, 45, 42, 60, 60, 75, 70, 62, 52, 50, 38, 62, 80, 70, 62, 50, 48, 40, 36},
#endif
};
#endif

#ifdef ENABLE_AUDIO
#if defined(JIELI_SELECTED_CHIP_WL82)
static const struct dac_platform_data tuya_audio_dac_data = {
    .sw_differ = 0,
    .pa_auto_mute = JIELI_AUDIO_DAC_PA_AUTO_MUTE,
    .pa_mute_port = JIELI_AUDIO_PA_MUTE_PORT,
    .pa_mute_value = JIELI_AUDIO_PA_MUTE_LEVEL,
    .differ_output = JIELI_AUDIO_DAC_DIFFER_OUTPUT,
    .hw_channel = JIELI_AUDIO_DAC_HW_CHANNEL,
    .ch_num = JIELI_AUDIO_DAC_CHANNEL_COUNT,
    .vcm_init_delay_ms = JIELI_AUDIO_DAC_VCM_INIT_DELAY_MS,
    .mute_delay_ms = JIELI_AUDIO_DAC_MUTE_DELAY_MS,
};
static const struct adc_platform_data tuya_audio_adc_data = {
    .mic_channel = JIELI_AUDIO_MIC_CHANNEL,
    .mic_ch_num = JIELI_AUDIO_MIC_CHANNEL_COUNT,
    .isel = JIELI_AUDIO_ADC_ISEL,
    .dump_num = JIELI_AUDIO_ADC_DUMP_NUM,
    /* MIC bias remains at the vendor default; no board-confirmed override. */
};
static const struct audio_pf_data tuya_audio_pf_data = {
    .adc_pf_data = &tuya_audio_adc_data,
    .dac_pf_data = &tuya_audio_dac_data,
};
static const struct audio_platform_data tuya_audio_data = {
    .private_data = (void *)&tuya_audio_pf_data,
};
#endif

static inline void jieli_finish_pa_init(void)
{
#if defined(JIELI_AUDIO_PA_KEEP_MUTED_AT_BOOT) && JIELI_AUDIO_PA_KEEP_MUTED_AT_BOOT
    /* Leave playback transitions to the DAC's automatic PA control. */
    gpio_direction_output(JIELI_AUDIO_PA_MUTE_PORT, JIELI_AUDIO_PA_MUTE_LEVEL);
#else
    msleep(JIELI_AUDIO_PA_RELEASE_DELAY_MS);
    gpio_direction_output(JIELI_AUDIO_PA_MUTE_PORT, !JIELI_AUDIO_PA_MUTE_LEVEL);
#endif
}

#endif

static inline void jieli_devices_init(void)
{
#ifdef ENABLE_AUDIO
    gpio_direction_output(JIELI_AUDIO_PA_MUTE_PORT, JIELI_AUDIO_PA_MUTE_LEVEL);
#if defined(JIELI_SELECTED_CHIP_WL82)
    dac_early_init(0, JIELI_AUDIO_DAC_HW_CHANNEL, JIELI_AUDIO_DAC_VCM_INIT_DELAY_MS);
#endif
#endif
    devices_init();
#if defined(JIELI_SELECTED_CHIP_WL82) && defined(ENABLE_AUDIO)
    jieli_finish_pa_init();
#endif
}

static inline void jieli_board_startup(void)
{
#if defined(JIELI_SELECTED_CHIP_WL83) && defined(ENABLE_AUDIO)
    dac_early_init(JIELI_AUDIO_DAC_HW_CHANNEL, JIELI_AUDIO_DAC_VCM_CAP_ENABLE);
    jieli_finish_pa_init();
#endif
#ifdef CONFIG_BT_ENABLE
    void cfg_file_parse(void);
    cfg_file_parse();
#endif
}

#endif
