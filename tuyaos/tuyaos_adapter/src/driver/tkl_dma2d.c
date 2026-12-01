/**
 * @file tkl_dma2d.c
 * @brief TKL DMA2D adapter for Jieli WL83 (AC792N).
 *
 * Accelerates YUV422 -> RGB565/RGB888 color conversion and 2D memory copies
 * through WL83 hardware JLDMA2D, keeping D-cache coherent across DDR transfers.
 *
 * @copyright Copyright (c) 2021-2026 Tuya Inc. All Rights Reserved.
 */

#include "tkl_dma2d.h"

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#if defined(JIELI_SELECTED_CHIP_WL83)

#include "generic/typedef.h"
#include "asm/dcache.h"
#include "asm/dma2d_driver.h"
#include "tkl_system.h"

static TUYA_DMA2D_IRQ_CB s_irq_cb;
static void             *s_irq_arg;
static bool              s_hw_inited;
static uint8_t           s_yuv422_rbs = 1U;

static int _to_jldma2d_fmt(TUYA_FRAME_FMT_E fmt, uint32_t *out_fmt, uint32_t *out_bpp)
{
    switch (fmt) {
    case TUYA_FRAME_FMT_YUV422:
    case TUYA_FRAME_FMT_YUYV:
        *out_fmt = JLDMA2D_FORMAT_YUV422_BT601;
        *out_bpp = 2U;
        return 0;
    case TUYA_FRAME_FMT_RGB565:
        *out_fmt = JLDMA2D_FORMAT_RGB565;
        *out_bpp = 2U;
        return 0;
    case TUYA_FRAME_FMT_RGB888:
        *out_fmt = JLDMA2D_FORMAT_RGB888;
        *out_bpp = 3U;
        return 0;
    default:
        return -1;
    }
}

static void _dcache_flush(const void *buf, uint32_t len)
{
    if (buf == NULL || len == 0U) {
        return;
    }
    uintptr_t start = (uintptr_t)buf & ~(uintptr_t)31U;
    uint32_t  bytes = (uint32_t)((((uintptr_t)buf + len + 31U) & ~(uintptr_t)31U) - start);
    DcuFlushRegion((u32 *)start, bytes);
}

static void _dcache_inv(void *buf, uint32_t len)
{
    if (buf == NULL || len == 0U) {
        return;
    }
    uintptr_t start = (uintptr_t)buf & ~(uintptr_t)31U;
    uint32_t  bytes = (uint32_t)((((uintptr_t)buf + len + 31U) & ~(uintptr_t)31U) - start);
    DcuFlushinvRegion((u32 *)start, bytes);
}

static void _probe_yuv422_rbs(void)
{
    /* Pure red YUYV pair: Y=82, U=90, Y=82, V=240 */
    static uint8_t  src_test[64] __attribute__((aligned(32)));
    static uint16_t dst_test[32] __attribute__((aligned(32)));

    uint16_t r0 = 0U, r1 = 0U;
    for (uint8_t rbs = 0U; rbs <= 1U; rbs++) {
        memset(src_test, 0, sizeof(src_test));
        memset(dst_test, 0, sizeof(dst_test));
        src_test[0] = 82U;
        src_test[1] = 90U;
        src_test[2] = 82U;
        src_test[3] = 240U;
        _dcache_flush(src_test, sizeof(src_test));
        _dcache_inv(dst_test, sizeof(dst_test));

        dma2d_input_layer_params_t fg = {0};
        fg.data                       = src_test;
        fg.stride                     = 4U;
        fg.format                     = JLDMA2D_FORMAT_YUV422_BT601;
        fg.rbs                        = rbs;

        dma2d_out_layer_params_t out = {0};
        out.data                     = (uint8_t *)dst_test;
        out.stride                   = 4U;
        out.format                   = JLDMA2D_FORMAT_RGB565;
        out.w                        = 2U;
        out.h                        = 1U;
        out.dither_en                = 0U;

        dma2d_reset_all_regs();
        dma2d_create_task();
        dma2d_set_fg_layer(&fg);
        dma2d_set_out_layer(&out);
        dma2d_set_mode(JLDMA2D_M2M_PFC);
        dma2d_run();
        dma2d_wait_done();
        _dcache_inv(dst_test, sizeof(dst_test));

        if (rbs == 0U) {
            r0 = dst_test[0];
        } else {
            r1 = dst_test[0];
        }
    }
    /* High red channel bits (bits 15:11 >= 24) identify the matching YUYV order */
    uint16_t red0 = (uint16_t)((r0 >> 11) & 0x1FU);
    uint16_t red1 = (uint16_t)((r1 >> 11) & 0x1FU);
    s_yuv422_rbs  = (red1 >= red0) ? 1U : 0U;
    printf("[tkl_dma2d] YUYV probe: rbs0=0x%04x(R=%u) rbs1=0x%04x(R=%u) -> use rbs=%u\n", r0, red0, r1, red1,
           s_yuv422_rbs);
}

OPERATE_RET tkl_dma2d_init(const TUYA_DMA2D_BASE_CFG_T *cfg)
{
    if (!s_hw_inited) {
        dma2d_init();
        s_hw_inited = true;
        _probe_yuv422_rbs();
    }

    if (cfg != NULL) {
        s_irq_cb  = cfg->cb;
        s_irq_arg = cfg->arg;
    } else {
        s_irq_cb  = NULL;
        s_irq_arg = NULL;
    }

    return OPRT_OK;
}

OPERATE_RET tkl_dma2d_deinit(void)
{
    s_irq_cb  = NULL;
    s_irq_arg = NULL;
    return OPRT_OK;
}

static OPERATE_RET _run_dma2d_transfer(TKL_DMA2D_FRAME_INFO_T *src, TKL_DMA2D_FRAME_INFO_T *dst, bool force_copy)
{
    if (src == NULL || dst == NULL || src->pbuf == NULL || dst->pbuf == NULL) {
        return OPRT_INVALID_PARM;
    }
    if (src->axis.x_axis >= src->width || src->axis.y_axis >= src->height || dst->axis.x_axis >= dst->width ||
        dst->axis.y_axis >= dst->height) {
        return OPRT_INVALID_PARM;
    }

    uint32_t src_fmt = 0U, src_bpp = 0U;
    uint32_t dst_fmt = 0U, dst_bpp = 0U;
    if (_to_jldma2d_fmt(src->type, &src_fmt, &src_bpp) != 0 || _to_jldma2d_fmt(dst->type, &dst_fmt, &dst_bpp) != 0) {
        return OPRT_NOT_SUPPORTED;
    }

    uint16_t cp_w = (src->width_cp > 0U) ? src->width_cp : src->width;
    uint16_t cp_h = (src->height_cp > 0U) ? src->height_cp : src->height;
    if ((uint32_t)src->axis.x_axis + cp_w > src->width) {
        cp_w = src->width - src->axis.x_axis;
    }
    if ((uint32_t)src->axis.y_axis + cp_h > src->height) {
        cp_h = src->height - src->axis.y_axis;
    }
    if ((uint32_t)dst->axis.x_axis + cp_w > dst->width) {
        cp_w = dst->width - dst->axis.x_axis;
    }
    if ((uint32_t)dst->axis.y_axis + cp_h > dst->height) {
        cp_h = dst->height - dst->axis.y_axis;
    }
    if (cp_w == 0U || cp_h == 0U) {
        return OPRT_INVALID_PARM;
    }

    if (!s_hw_inited) {
        dma2d_init();
        s_hw_inited = true;
    }

    uint32_t src_stride = (uint32_t)src->width * src_bpp;
    uint32_t dst_stride = (uint32_t)dst->width * dst_bpp;
    uint8_t *src_ptr    = src->pbuf + ((uint32_t)src->axis.y_axis * src->width + src->axis.x_axis) * src_bpp;
    uint8_t *dst_ptr    = dst->pbuf + ((uint32_t)dst->axis.y_axis * dst->width + dst->axis.x_axis) * dst_bpp;

    _dcache_flush(src_ptr, (uint32_t)cp_h * src_stride);
    _dcache_inv(dst_ptr, (uint32_t)cp_h * dst_stride);

    dma2d_reset_all_regs();
    dma2d_create_task();

    if (force_copy && src_fmt == dst_fmt) {
        dma2d_copy(dst_ptr, dst_stride, src_ptr, src_stride, dst_fmt, cp_w, cp_h);
    } else {
        dma2d_input_layer_params_t fg = {0};
        fg.data                       = src_ptr;
        fg.stride                     = src_stride;
        fg.format                     = (uint8_t)src_fmt;
        fg.rbs                        = (src_fmt == JLDMA2D_FORMAT_YUV422_BT601) ? s_yuv422_rbs : 0U;

        dma2d_out_layer_params_t out = {0};
        out.data                     = dst_ptr;
        out.stride                   = dst_stride;
        out.format                   = (uint8_t)dst_fmt;
        out.w                        = cp_w;
        out.h                        = cp_h;
        out.endian                   = 0U;
        out.rbs                      = 0U;
        out.dither_en                = 1U;

        dma2d_set_fg_layer(&fg);
        dma2d_set_out_layer(&out);
        dma2d_set_mode((src_fmt == dst_fmt) ? JLDMA2D_M2M : JLDMA2D_M2M_PFC);
    }

    dma2d_run();
    dma2d_wait_done();
    {
        uintptr_t start = (uintptr_t)dst_ptr & ~(uintptr_t)31U;
        uint32_t  bytes =
            (uint32_t)((((uintptr_t)dst_ptr + (uint32_t)cp_h * dst_stride + 31U) & ~(uintptr_t)31U) - start);
        DcuInvalidRegion((u32 *)start, bytes);
    }

    if (s_irq_cb != NULL) {
        s_irq_cb(TUYA_DMA2D_TRANS_COMPLETE_ISR, s_irq_arg);
    }
    return OPRT_OK;
}

OPERATE_RET tkl_dma2d_convert(TKL_DMA2D_FRAME_INFO_T *src, TKL_DMA2D_FRAME_INFO_T *dst)
{
    return _run_dma2d_transfer(src, dst, false);
}

OPERATE_RET tkl_dma2d_memcpy(TKL_DMA2D_FRAME_INFO_T *src, TKL_DMA2D_FRAME_INFO_T *dst)
{
    return _run_dma2d_transfer(src, dst, true);
}

#else /* !JIELI_SELECTED_CHIP_WL83 */

OPERATE_RET tkl_dma2d_init(const TUYA_DMA2D_BASE_CFG_T *cfg)
{
    (void)cfg;
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_dma2d_deinit(void)
{
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_dma2d_convert(TKL_DMA2D_FRAME_INFO_T *src, TKL_DMA2D_FRAME_INFO_T *dst)
{
    (void)src;
    (void)dst;
    return OPRT_NOT_SUPPORTED;
}

OPERATE_RET tkl_dma2d_memcpy(TKL_DMA2D_FRAME_INFO_T *src, TKL_DMA2D_FRAME_INFO_T *dst)
{
    (void)src;
    (void)dst;
    return OPRT_NOT_SUPPORTED;
}

#endif /* JIELI_SELECTED_CHIP_WL83 */
