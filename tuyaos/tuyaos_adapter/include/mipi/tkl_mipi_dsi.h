/**
 * @file tkl_mipi_dsi.h
 * @brief Common process - adapter the MIPI DSI/DPU api
 * @version 0.1
 * @date 2026-04-09
 *
 * @copyright Copyright 2021-2026 Tuya Inc. All Rights Reserved.
 *
 */

#ifndef __TKL_MIPI_H__
#define __TKL_MIPI_H__

#include "tuya_cloud_types.h"
#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    UINT8_T *buffer;
    /** Release function for @ref buffer; travels with the frame, so frames from
     *  different sources may be interleaved on the same panel. */
    void (*free_cb)(void *frame_buff);
} tkl_mipi_dsi_flush_frame_t;

OPERATE_RET tkl_mipi_dsi_set_input_mode(BOOL_T decompress);
OPERATE_RET tkl_mipi_dsi_init(const TUYA_MIPI_BASE_CFG_T *base_cfg);

/**
 * @brief Stop the display engine and release the controller.
 *
 * @note **Quiescence contract (R2)**: returning OPRT_OK guarantees that
 *       ① DMA has stopped and will not read any framebuffer again,
 *       ② no new completion callback will be started, and
 *       ③ every completion callback already started has returned.
 *       A caller may therefore free framebuffers, destroy queues and release
 *       the controller only after OPRT_OK. Any other return leaves the
 *       guarantee unmet: the caller must not free still-reachable buffers nor
 *       start a new owner, and may retry deinit.
 *
 * @return OPRT_OK on success. Others on error, please refer to tuya_error_code.h
 */
OPERATE_RET tkl_mipi_dsi_deinit(VOID_T);
OPERATE_RET tkl_mipi_dsi_tx_cmd(UINT8_T cmd, const VOID_T *param, UINT32_T size);

/**
 * @brief Queue one frame for display.
 *
 * @param[in] frame buffer plus its release function
 *
 * @note **Ownership**: when @p frame->free_cb is non-NULL the buffer is handed
 *       over to this call and the caller must not free it, on success *or* on
 *       failure - a failed flush releases it internally. The only exceptions
 *       are OPRT_INVALID_PARM and OPRT_RESOURCE_NOT_READY, which mean the frame
 *       was never accepted and the caller still owns it.
 *
 * @note **Return-code ownership (R1/C1)**: OPRT_INVALID_PARM and
 *       OPRT_RESOURCE_NOT_READY are only allowed when this call never consumed
 *       the frame *and* guarantees that neither a synchronous nor an
 *       asynchronous free_cb will ever fire for it. Once the frame has been
 *       consumed, no vendor error may be passed through under those two codes:
 *       a failure after consumption must be mapped to a distinct
 *       already-consumed code such as OPRT_COM_ERROR. The caller relies on this
 *       exclusivity alone to decide whether to withdraw its slot.
 *
 * @note **Completion uniqueness**: every accepted submission triggers
 *       @p frame->free_cb exactly once - never zero times, never twice. If the
 *       hardware can signal a late duplicate, the adaptor must deduplicate it
 *       internally against the submission generation/token rather than relying
 *       on the caller to recognise a reused address.
 *
 * @return OPRT_OK on success. Others on error, please refer to tuya_error_code.h
 */
OPERATE_RET tkl_mipi_dsi_flush(tkl_mipi_dsi_flush_frame_t *frame);

#ifdef __cplusplus
}
#endif

#endif
