# The chip profile owns both the checkout path and its source subdirectory.
set(JIELI_CPU "${CONFIG_CHIP_CHOICE}")
string(TOUPPER "${JIELI_CPU}" JIELI_CPU_DEFINE)
set(JIELI_SELECTED_CHIP_DEFINE "JIELI_SELECTED_CHIP_${JIELI_CPU_DEFINE}")
if(TOS_PYTHON AND IS_ABSOLUTE "${TOS_PYTHON}")
    set(JIELI_BUILD_PLAN_PYTHON "${TOS_PYTHON}")
else()
    find_program(JIELI_BUILD_PLAN_PYTHON NAMES python3 python REQUIRED)
endif()

# Reuse the result when the platform and toolchain files run in different scopes.
get_property(JIELI_SDK_SOURCE_ROOT GLOBAL PROPERTY "JIELI_SOURCE_${JIELI_CPU}")
if(NOT JIELI_SDK_SOURCE_ROOT)
    execute_process(
        COMMAND "${JIELI_BUILD_PLAN_PYTHON}" -B -X utf8 -m tools.jieli_build.chip_profiles "${JIELI_CPU}"
        WORKING_DIRECTORY "${CMAKE_CURRENT_LIST_DIR}"
        RESULT_VARIABLE _sdk_status
        OUTPUT_VARIABLE JIELI_SDK_SOURCE_ROOT
        ERROR_VARIABLE _sdk_error
        OUTPUT_STRIP_TRAILING_WHITESPACE
    )
    if(NOT _sdk_status STREQUAL "0" OR NOT IS_DIRECTORY "${JIELI_SDK_SOURCE_ROOT}")
        message(FATAL_ERROR "[JIELI] Cannot resolve SDK for ${JIELI_CPU}: ${_sdk_error}")
    endif()
    set_property(GLOBAL PROPERTY "JIELI_SOURCE_${JIELI_CPU}" "${JIELI_SDK_SOURCE_ROOT}")
endif()
