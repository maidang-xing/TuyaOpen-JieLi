/**
 * @file jieli_ota_layout.h
 * @brief Frozen WL83 wire format. Keep legacy compatibility independent of board defaults.
 * @copyright Copyright (c) 2026 Tuya Inc.
 */
#pragma once
#include <stdint.h>
#include "jieli_flash_layout.h"

/* Only the original WL83 layout accepts untagged cloud images. Equal
 * aggregate sizes can still hide incompatible partition boundaries. */
#if defined(JIELI_SELECTED_CHIP_WL83) &&                                                                               \
    (JIELI_VM_KIB != 32 || JIELI_BOARD_FLASH_MIB != 8 || JIELI_TUYAOPEN_BASE != 0x700000 ||                            \
     JIELI_KV_KEY_SIZE != 0x1000 || JIELI_KV_DATA_SIZE != 0x10000 || JIELI_UF_SIZE != 0x80000 ||                       \
     JIELI_RCD_SIZE != 0x30000 || JIELI_USER0_SIZE != 0x10000)
#define JIELI_OTA_LAYOUT_HEADER 1
#endif
#ifdef JIELI_OTA_LAYOUT_HEADER
static const uint32_t s_layout[] = {
    0x314C4A54u, /* TJL1, little endian */
    (JIELI_VM_KIB << 16) | JIELI_BOARD_FLASH_MIB,
    JIELI_TUYAOPEN_BASE,
    JIELI_KV_KEY_SIZE,
    JIELI_KV_DATA_SIZE,
    JIELI_UF_SIZE,
    JIELI_RCD_SIZE,
    JIELI_USER0_SIZE,
};
#define OTA_PREFIX_SIZE ((uint32_t)sizeof(s_layout))
#else
#define OTA_PREFIX_SIZE 0u
#endif
