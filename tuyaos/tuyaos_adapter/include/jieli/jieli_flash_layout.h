/**
 * @file jieli_flash_layout.h
 * @brief Shared flash and OTA boundaries from the TuyaOpen generated header.
 * @copyright Copyright (c) Tuya Inc.
 */

#ifndef JIELI_FLASH_LAYOUT_H
#define JIELI_FLASH_LAYOUT_H

#include <stdint.h>
#include "tuya_kconfig.h"

/* conf2h.py removes CONFIG_ from the evaluated Kconfig symbols. */
#if !defined(JIELI_BOARD_FLASH_MIB) || !defined(JIELI_TUYAOPEN_BASE) || !defined(JIELI_KV_KEY_SIZE) || \
    !defined(JIELI_KV_DATA_SIZE) || !defined(JIELI_UF_SIZE) || !defined(JIELI_RCD_SIZE) || !defined(JIELI_USER0_SIZE)
#error "Missing JieLi flash layout. Regenerate the TuyaOpen project configuration."
#endif

#define JIELI_FLASH_BLOCK 0x1000U
#define JIELI_FLASH_SIZE  ((uint32_t)JIELI_BOARD_FLASH_MIB * 1024U * 1024U)

#define JIELI_KV_KEY_START  ((uint32_t)JIELI_TUYAOPEN_BASE)
#define JIELI_KV_DATA_START (JIELI_KV_KEY_START + JIELI_KV_KEY_SIZE)
#define JIELI_UF_START      (JIELI_KV_DATA_START + JIELI_KV_DATA_SIZE)
#define JIELI_RCD_START     (JIELI_UF_START + JIELI_UF_SIZE)
#define JIELI_USER0_START   (JIELI_RCD_START + JIELI_RCD_SIZE)

#if JIELI_VM_KIB != 32 && JIELI_VM_KIB != 40
#error "Missing or unsupported JieLi VM size"
#endif
#if JIELI_VM_KIB == 40 && (!defined(JIELI_SELECTED_CHIP_WL83) || !defined(CONFIG_DOUBLE_BANK_ENABLE))
#error "40 KiB VM requires a WL83 dual-bank build"
#endif
#define JIELI_OTA_VM_RESERVE (JIELI_VM_KIB * 1024U)
#if JIELI_BOARD_FLASH_MIB < 1 || JIELI_BOARD_FLASH_MIB >= 4096 || \
    JIELI_KV_KEY_SIZE <= 0 || JIELI_KV_DATA_SIZE <= 0 || JIELI_UF_SIZE <= 0 || \
    JIELI_RCD_SIZE <= 0 || JIELI_USER0_SIZE <= 0 || \
    ((JIELI_TUYAOPEN_BASE | JIELI_KV_KEY_SIZE | JIELI_KV_DATA_SIZE | JIELI_UF_SIZE | \
      JIELI_RCD_SIZE | JIELI_USER0_SIZE) & (JIELI_FLASH_BLOCK - 1)) || \
    JIELI_TUYAOPEN_BASE + JIELI_KV_KEY_SIZE + JIELI_KV_DATA_SIZE + JIELI_UF_SIZE + \
    JIELI_RCD_SIZE + JIELI_USER0_SIZE + 0x2000ULL > JIELI_BOARD_FLASH_MIB * 0x100000ULL
#error "Invalid JieLi partition alignment or flash capacity"
#endif
#if defined(JIELI_SELECTED_CHIP_WL83) && defined(CONFIG_DOUBLE_BANK_ENABLE)
#define JIELI_OTA_BOOT_RESERVE 0x20000U
#else
#define JIELI_OTA_BOOT_RESERVE 0U
#endif
#if JIELI_TUYAOPEN_BASE <= JIELI_OTA_VM_RESERVE + JIELI_OTA_BOOT_RESERVE
#error "JieLi flash layout leaves no application space"
#endif
#define JIELI_OTA_IMAGE_MAX ((JIELI_KV_KEY_START - JIELI_OTA_VM_RESERVE - JIELI_OTA_BOOT_RESERVE) / 2U)

#endif /* JIELI_FLASH_LAYOUT_H */
