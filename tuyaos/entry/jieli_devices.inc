/**
 * @file jieli_devices.inc
 * @brief Additional entries in the demo_hello REGISTER_DEVICES array.
 * @copyright Copyright (c) 2026 Tuya Inc.
 */
#if defined(JIELI_SELECTED_CHIP_WL82) && defined(ENABLE_AUDIO)
    {"audio", &audio_dev_ops, (void *)&tuya_audio_data},
#endif
#if defined(JIELI_SELECTED_CHIP_WL83) && defined(CONFIG_VIDEO0_ENABLE)
    {"video0.*", &video_dev_ops, (void *)&tuya_video0_data},
    {"videoengine", &video_engine_ops, NULL},
    {"fb5", &fb_dev_ops, NULL},
#elif defined(JIELI_BOARD_CAMERA_DVP)
    {"video0.*", &video_dev_ops, (void *)&tuya_video0_data},
#elif defined(JIELI_BOARD_CAMERA_SPI)
    {"video1.*", &video_dev_ops, (void *)&tuya_video1_data},
    {"spi2", &spi_dev_ops, (void *)&tuya_spi2_data},
#endif
    {"otg", &usb_dev_ops, (void *)&otg_data},
