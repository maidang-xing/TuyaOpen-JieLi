message(STATUS "[JIELI] platform selected for ${CONFIG_BOARD_CHOICE} (${CONFIG_CHIP_CHOICE})")

include("${CMAKE_CURRENT_LIST_DIR}/sdk_root.cmake")

# The legacy Jieli toolchain's lto-ar must create the archive index. A host
# ranlib cannot index pi32v2 bitcode archives used by the full TuyaOpen image.
if(CMAKE_HOST_WIN32)
    set(JIELI_RANLIB "${PLATFORM_PATH}/jieli_ranlib.cmd")
    set(CMAKE_AR "${PLATFORM_PATH}/jieli_llvm_ar.cmd" CACHE FILEPATH "Jieli archive tool" FORCE)
else()
    set(JIELI_RANLIB "${PLATFORM_PATH}/jieli_ranlib.sh")
endif()
set(CMAKE_RANLIB "${JIELI_RANLIB}" CACHE FILEPATH "Jieli archive indexer" FORCE)
set(CMAKE_C_COMPILER_RANLIB "${JIELI_RANLIB}" CACHE FILEPATH "Jieli C archive indexer" FORCE)
set(CMAKE_CXX_COMPILER_RANLIB "${JIELI_RANLIB}" CACHE FILEPATH "Jieli C++ archive indexer" FORCE)

set(JIELI_ADAPTER_PATH "${PLATFORM_PATH}/tuyaos/tuyaos_adapter")

# The adapter tree owns the TKL contract headers on this platform. Modules
# resolve them through PLATFORM_TKL_ROOT.
set(PLATFORM_TKL_ROOT "${JIELI_ADAPTER_PATH}/include")

# TuyaOpen's own src/libtls/port/tuya_tls_config.h is the mbed TLS configuration
# here. Naming it as MBEDTLS_CONFIG_FILE replaces the upstream defaults that
# build_info.h would otherwise layer on top, which select the POSIX/Windows
# timing, socket and file backends (and PSA ITS storage) the PI32V2 target
# cannot build.
add_compile_definitions(MBEDTLS_CONFIG_FILE=\"tuya_tls_config.h\")

add_compile_definitions(MBEDTLS_AES_ROM_TABLES)

list(APPEND PLATFORM_PUBINC
    "${JIELI_ADAPTER_PATH}/include"
    "${JIELI_ADAPTER_PATH}/include/uart"
    "${JIELI_ADAPTER_PATH}/include/spi"
    "${JIELI_ADAPTER_PATH}/include/i2c"
    "${JIELI_ADAPTER_PATH}/include/pwm"
    "${JIELI_ADAPTER_PATH}/include/adc"
    "${JIELI_ADAPTER_PATH}/include/gpio"
    "${JIELI_ADAPTER_PATH}/include/pinmux"
    "${JIELI_ADAPTER_PATH}/include/timer"
    "${JIELI_ADAPTER_PATH}/include/flash"
    "${JIELI_ADAPTER_PATH}/include/system"
    "${JIELI_ADAPTER_PATH}/include/network"
    "${JIELI_ADAPTER_PATH}/include/wifi"
    "${JIELI_ADAPTER_PATH}/include/bluetooth"
    "${JIELI_ADAPTER_PATH}/include/security"
    "${JIELI_ADAPTER_PATH}/include/mcu8080"
    "${JIELI_ADAPTER_PATH}/include/mipi"
    "${JIELI_ADAPTER_PATH}/include/dma2d"
    "${JIELI_ADAPTER_PATH}/include/media"
    "${JIELI_ADAPTER_PATH}/include/vad"
    "${JIELI_ADAPTER_PATH}/include/kws"
    "${JIELI_ADAPTER_PATH}/include/kws/libaudio_subsys"
    "${JIELI_ADAPTER_PATH}/include/init/include"
    "${JIELI_ADAPTER_PATH}/include/utilities/include"
    "${TOP_SOURCE_DIR}/src/common/include"
)

list(APPEND PLATFORM_PUBINC
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/driver/device"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/driver/cpu/${JIELI_CPU}"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/net/lwip_2_2_0"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/net/lwip_2_2_0/lwip/src/include"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/net/lwip_2_2_0/lwip/src/include/compat"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/net/lwip_2_2_0/lwip/port"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/btstack"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/btstack/le"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/btctrler"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/btctrler/port/${JIELI_CPU}"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/net"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/system"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/system/generic"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/utils"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/utils/syscfg"
    "${JIELI_SDK_SOURCE_ROOT}/include_lib/utils/event"
)

set(PLATFORM_NEED_LIBS "")
