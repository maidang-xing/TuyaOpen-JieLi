/**
 * @file tkl_mipi_csi.h
 * @brief TKL MIPI-CSI camera abstraction interface
 * @version 0.1
 * @date 2026-04-09
 *
 * @copyright Copyright 2021-2026 Tuya Inc. All Rights Reserved.
 */

#ifndef __TKL_MIPI_CSI_H__
#define __TKL_MIPI_CSI_H__

#include "tuya_cloud_types.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    TUYA_MIPI_CSI_BOARD_CFG_T board_cfg;
    TUYA_CAMERA_FRAME_CFG_T   sensor_cfg;

    uint8_t                  output_num;
    TUYA_MEDIA_OUTPUT_CFG_T *outputs;
    TUYA_CAMERA_EVENT_CB     event_cb;
    void                    *event_arg;
} TUYA_MIPI_CSI_BASE_CFG_T;

OPERATE_RET tkl_mipi_csi_init(const TUYA_MIPI_CSI_BASE_CFG_T *cfg);
OPERATE_RET tkl_mipi_csi_start(void);
OPERATE_RET tkl_mipi_csi_stop(void);
OPERATE_RET tkl_mipi_csi_deinit(void);
OPERATE_RET tkl_mipi_csi_set_pp(TUYA_CAMERA_FRAME_CHANNEL_E channel, uint16_t width, uint16_t height);
OPERATE_RET tkl_mipi_csi_set_bitrate(uint32_t bitrate);
OPERATE_RET tkl_mipi_csi_set_gop(uint32_t gop);
OPERATE_RET tkl_mipi_csi_force_idr(void);
OPERATE_RET tkl_mipi_csi_set_osd(TUYA_CAMERA_FRAME_CHANNEL_E channel, const TUYA_OSD_T *osd);
OPERATE_RET tkl_mipi_csi_get_frame(TUYA_CAMERA_FRAME_CHANNEL_E channel, TUYA_MEDIA_BUF_T **out, uint32_t timeout_ms);
OPERATE_RET tkl_mipi_csi_resume_channel(TUYA_CAMERA_FRAME_CHANNEL_E channel);
OPERATE_RET tkl_mipi_csi_cancel_channel(TUYA_CAMERA_FRAME_CHANNEL_E channel);
OPERATE_RET tkl_mipi_csi_set_mirror_flip(BOOL_T hmirror, BOOL_T vflip);
OPERATE_RET tkl_mipi_csi_get_mirror_flip(BOOL_T *hmirror, BOOL_T *vflip);
OPERATE_RET tkl_mipi_csi_get_exposure_luminance(uint32_t *luminance);
OPERATE_RET tkl_mipi_csi_set_color_to_gray(BOOL_T enable);
OPERATE_RET tkl_mipi_csi_set_night_gamma(BOOL_T enable);

#ifdef __cplusplus
}
#endif

#endif /* __TKL_MIPI_CSI_H__ */
