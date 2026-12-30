set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR pi32v2)

include("${CMAKE_CURRENT_LIST_DIR}/sdk_root.cmake")

function(_jieli_toolchain_find_tool tool_dir logical_name output)
    if(CMAKE_HOST_WIN32)
        if(logical_name STREQUAL "clang")
            set(names clang.exe clang)
        elseif(logical_name STREQUAL "lto-wrapper")
            set(names lto-wrapper.exe lto-wrapper pi32v2-lto-wrapper.exe pi32v2-lto-wrapper)
        elseif(logical_name STREQUAL "lto-ar")
            set(names lto-ar.exe lto-ar pi32v2-lto-ar.exe pi32v2-lto-ar)
        elseif(logical_name STREQUAL "objdump")
            set(names objdump.exe objdump llvm-objdump.exe llvm-objdump)
        elseif(logical_name STREQUAL "objsizedump")
            set(names objsizedump.exe objsizedump llvm-objsizedump.exe llvm-objsizedump)
        endif()
    else()
        if(logical_name STREQUAL "clang")
            set(names clang)
        elseif(logical_name STREQUAL "lto-wrapper")
            set(names lto-wrapper pi32v2-lto-wrapper)
        elseif(logical_name STREQUAL "lto-ar")
            set(names lto-ar pi32v2-lto-ar)
        elseif(logical_name STREQUAL "objdump")
            set(names objdump llvm-objdump)
        elseif(logical_name STREQUAL "objsizedump")
            set(names objsizedump llvm-objsizedump)
        endif()
    endif()

    foreach(name IN LISTS names)
        if(EXISTS "${tool_dir}/${name}")
            set(${output} "${tool_dir}/${name}" PARENT_SCOPE)
            return()
        endif()
    endforeach()
    set(${output} "" PARENT_SCOPE)
endfunction()

function(_jieli_toolchain_missing_tools tool_dir output)
    set(missing)
    foreach(logical_name clang lto-wrapper lto-ar objdump objsizedump)
        _jieli_toolchain_find_tool("${tool_dir}" "${logical_name}" tool_path)
        if(NOT tool_path)
            list(APPEND missing "${logical_name}")
        endif()
    endforeach()
    set(${output} "${missing}" PARENT_SCOPE)
endfunction()

if(DEFINED ENV{JIELI_TOOL_DIR})
    get_filename_component(JIELI_TOOL_DIR "$ENV{JIELI_TOOL_DIR}" REALPATH)
    if(NOT JIELI_TOOL_DIR)
        message(FATAL_ERROR "JIELI_TOOL_DIR is set but empty; unset it or set pi32v2/bin.")
    endif()
    _jieli_toolchain_missing_tools("${JIELI_TOOL_DIR}" missing_tools)
    if(missing_tools)
        message(FATAL_ERROR
            "JIELI_TOOL_DIR is set to '$ENV{JIELI_TOOL_DIR}' but is missing required tools: "
            "${missing_tools}. Correct JIELI_TOOL_DIR or unset it to use automatic discovery.")
    endif()
elseif(CMAKE_HOST_WIN32)
    # The repository ships the pinned Windows toolchain already unpacked. A
    # prepared .tools cache and a vendor installation remain supported.
    foreach(window_tool_dir
            "${PLATFORM_PATH}/tools/toolchains/windows/pi32/bin"
            "${PLATFORM_PATH}/.tools/portable-jieli-windows/pi32/bin"
            "C:/JL/pi32/bin")
        _jieli_toolchain_missing_tools("${window_tool_dir}" window_missing_tools)
        if(NOT window_missing_tools)
            set(JIELI_TOOL_DIR "${window_tool_dir}")
            break()
        endif()
    endforeach()
endif()

if(NOT JIELI_TOOL_DIR)
    set(toolchain_candidates
        "${PLATFORM_PATH}/.tools/portable-jieli-linux/jieli-linux-toolchains-20260730.1/pi32v2/bin"
        "${JIELI_SDK_SOURCE_ROOT}/../ipc_ac7916a/toolchain/jieli-linux-toolchains/pi32v2/bin"
        "${CMAKE_CURRENT_LIST_DIR}/../tools/jieli-toolchain/jieli-linux-toolchains-20260730.1/pi32v2/bin"
        "${CMAKE_CURRENT_LIST_DIR}/../../tools/jieli-toolchain/jieli-linux-toolchains-20260730.1/pi32v2/bin"
        "${CMAKE_CURRENT_LIST_DIR}/../tools/jieli-toolchain/pi32v2/bin"
        "${CMAKE_CURRENT_LIST_DIR}/../../tools/jieli-toolchain/pi32v2/bin"
        "${PLATFORM_PATH}/../../tools/jieli-toolchain/jieli-linux-toolchains-20260730.1/pi32v2/bin"
        "${PLATFORM_PATH}/../../tools/jieli-toolchain/pi32v2/bin"
        "${PLATFORM_PATH}/../../jieli-toolchain/pi32v2/bin"
        "/opt/jieli/pi32v2/bin"
    )
    foreach(cand ${toolchain_candidates})
        get_filename_component(cand_real "${cand}" REALPATH)
        if(EXISTS "${cand_real}")
            _jieli_toolchain_missing_tools("${cand_real}" cand_missing_tools)
            if(NOT cand_missing_tools)
                set(JIELI_TOOL_DIR "${cand_real}")
                break()
            endif()
        endif()
    endforeach()
endif()

if(NOT JIELI_TOOL_DIR)
    message(FATAL_ERROR
        "Jieli pi32v2 toolchain not found. Required tools: clang, lto-wrapper, lto-ar, "
        "objdump, objsizedump. Set JIELI_TOOL_DIR, restore "
        "tools/toolchains/windows/pi32, or prepare "
        ".tools/portable-jieli-windows/pi32/bin on Windows.")
endif()
file(TO_CMAKE_PATH "${JIELI_TOOL_DIR}" JIELI_TOOL_DIR)

if(CMAKE_HOST_WIN32)
    set(CMAKE_AR "${PLATFORM_PATH}/jieli_llvm_ar.cmd")
    set(CMAKE_RANLIB "${PLATFORM_PATH}/jieli_ranlib.cmd")
else()
    set(CMAKE_AR "${JIELI_TOOL_DIR}/lto-ar")
    set(CMAKE_RANLIB "${PLATFORM_PATH}/jieli_ranlib.sh")
endif()
_jieli_toolchain_find_tool("${JIELI_TOOL_DIR}" clang JIELI_CLANG)
if(NOT JIELI_CLANG)
    message(FATAL_ERROR "Jieli clang not found in selected toolchain: ${JIELI_TOOL_DIR}")
endif()
set(CMAKE_C_COMPILER "${JIELI_CLANG}")
set(CMAKE_CXX_COMPILER "${JIELI_CLANG}")

set(JIELI_NEWLIB_INCLUDE "${JIELI_SDK_SOURCE_ROOT}/include_lib/newlib/include")
set(JIELI_CPP_INCLUDE "${JIELI_SDK_SOURCE_ROOT}/include_lib/c++/include")
set(JIELI_C_INCLUDE_FLAGS "-isystem${JIELI_NEWLIB_INCLUDE}")
set(JIELI_CXX_INCLUDE_FLAGS
    "-isystem${JIELI_NEWLIB_INCLUDE} -isystem${JIELI_CPP_INCLUDE}")
set(JIELI_COMMON_DEFINES
    "-DCONFIG_CPU_${JIELI_CPU_DEFINE} -DJIELI_SELECTED_CHIP_${JIELI_CPU_DEFINE}=1 -DCONFIG_FREE_RTOS_ENABLE -DCONFIG_THREAD_ENABLE -DBOOL_DEFINE_CONFLICT -DMBEDTLS_TCPIP_LWIP -D_GNU_SOURCE -D_XOPEN_SOURCE=700 -D__ELF__")

set(CMAKE_C_FLAGS
    "-target pi32v2 -integrated-as -mcpu=r3 -mfprev1 -Oz -flto -fno-common -ffunction-sections -fdata-sections -fno-unwind-tables -include stdbool.h -D__GCC_PI32V2__ ${JIELI_COMMON_DEFINES} ${JIELI_C_INCLUDE_FLAGS}")
set(CMAKE_CXX_FLAGS
    "-target pi32v2 -integrated-as -mcpu=r3 -mfprev1 -Oz -flto -fno-common -ffunction-sections -fdata-sections -fno-unwind-tables -fno-exceptions -fno-rtti -std=gnu++14 -D__GCC_PI32V2__ ${JIELI_COMMON_DEFINES} ${JIELI_CXX_INCLUDE_FLAGS}")

set(CMAKE_C_COMPILER_WORKS 1)
set(CMAKE_CXX_COMPILER_WORKS 1)

# pi32v2 clang can have an empty CMake compiler ID. Without depfiles Ninja
# silently reuses objects after board headers or tuya_kconfig.h change.
if(CMAKE_GENERATOR MATCHES "^Ninja")
    set(CMAKE_DEPFILE_FLAGS_C "-MD -MT <DEP_TARGET> -MF <DEP_FILE>")
    set(CMAKE_DEPFILE_FLAGS_CXX "${CMAKE_DEPFILE_FLAGS_C}")
endif()

# ---------------------------------------------------------------------------
# Shadow build plan
#
# Resolve the same inputs this file just resolved into a machine-readable plan
# at <build-dir>/cache/jieli/build_plan.json. The plan is the authority for the
# post-build stage: build_example.py consumes it and fails if it is missing or
# stale. This hook still never blocks a configure -- every failure, a missing
# interpreter included, is a warning and never a FATAL_ERROR -- so a configure
# whose resolver skipped is caught at the build step instead.
#
set(JIELI_BUILD_PLAN_SCRIPT "${PLATFORM_PATH}/tools/jieli_build/build_plan.py")
if(EXISTS "${JIELI_BUILD_PLAN_SCRIPT}"
        AND DOT_CONFIG_DIR AND TOP_SOURCE_DIR AND TOP_BINARY_DIR)
    execute_process(
        COMMAND
            "${JIELI_BUILD_PLAN_PYTHON}" "${JIELI_BUILD_PLAN_SCRIPT}"
            --config "${DOT_CONFIG_DIR}/${DOT_CONFIG}"
            --open-root "${TOP_SOURCE_DIR}"
            --build-dir "${TOP_BINARY_DIR}"
            --bin-output-dir "${EXECUTABLE_OUTPUT_PATH}"
        RESULT_VARIABLE JIELI_BUILD_PLAN_RESULT
        OUTPUT_VARIABLE JIELI_BUILD_PLAN_STDOUT
        ERROR_VARIABLE JIELI_BUILD_PLAN_STDERR
    )
    if(JIELI_BUILD_PLAN_RESULT)
        message(WARNING
            "[JIELI] shadow build plan not written: ${JIELI_BUILD_PLAN_STDERR}")
    elseif(JIELI_BUILD_PLAN_STDERR)
        # The resolver reports every failure as a warning and still exits 0
        # so it can never block this configure, which leaves its stderr as
        # the only signal that it skipped the plan.
        message(WARNING "[JIELI] shadow build plan: ${JIELI_BUILD_PLAN_STDERR}")
    else()
        message(STATUS "${JIELI_BUILD_PLAN_STDOUT}")
    endif()
endif()
