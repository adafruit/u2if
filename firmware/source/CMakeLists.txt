cmake_minimum_required(VERSION 3.12)

# Set PICO_SDK_PATH to parent directory
get_filename_component(PICO_SDK_PATH "${CMAKE_CURRENT_LIST_DIR}/../pico-sdk" ABSOLUTE)

# Boards by chip. RP2040 boards build with the SDK's default board (pico).
# Each RP2350 board is listed as BOARD=<Pico SDK board>: the SDK board selects
# the chip, so adding an RP2350 board starts with one entry here.
set(U2IF_RP2040_BOARDS PICO FEATHER FEATHER_CAN FEATHER_EPD FEATHER_RFM ITSYBITSY QTPY QT2040_TRINKEY KB2040)
set(U2IF_RP2350_BOARDS
        PICO2=pico2
)

# BOARD must be known before the SDK is imported: it selects PICO_BOARD,
# which selects the chip. Use a fresh build directory when switching between
# an RP2040 board and an RP2350 board: the SDK keeps the chip it cached first.
set(BOARD "PICO" CACHE STRING "BaseName chosen by the user at CMake configure time")

set(U2IF_RP2350_BOARD_NAMES "")
foreach(entry IN LISTS U2IF_RP2350_BOARDS)
        string(REPLACE "=" ";" pair "${entry}")
        list(GET pair 0 board_name)
        list(GET pair 1 sdk_board)
        list(APPEND U2IF_RP2350_BOARD_NAMES ${board_name})
        if (BOARD STREQUAL board_name)
                set(PICO_BOARD ${sdk_board})
        endif()
endforeach()
set_property(CACHE BOARD PROPERTY STRINGS ${U2IF_RP2040_BOARDS} ${U2IF_RP2350_BOARD_NAMES})

if (BOARD IN_LIST U2IF_RP2040_BOARDS)
        set(U2IF_CHIP rp2040)
elseif (BOARD IN_LIST U2IF_RP2350_BOARD_NAMES)
        set(U2IF_CHIP rp2350)
else()
        message(FATAL_ERROR "Unknown BOARD '${BOARD}'. Known boards: ${U2IF_RP2040_BOARDS} ${U2IF_RP2350_BOARD_NAMES}")
endif()

# initialize the SDK based on PICO_SDK_PATH
# note: this must happen before project()
include(pico_sdk_import.cmake)

project(u2if VERSION "0.6.0")

# initialize the Pico SDK
pico_sdk_init()

message(STATUS "Selected board:'${BOARD}' (PICO_BOARD='${PICO_BOARD}', PICO_PLATFORM='${PICO_PLATFORM}')")

# The SDK picks the platform from PICO_BOARD the first time a build directory
# is configured, then keeps it. Catch a board built for the wrong chip here,
# before anything compiles.
if (NOT PICO_PLATFORM MATCHES "^${U2IF_CHIP}")
        message(FATAL_ERROR "BOARD=${BOARD} is an ${U2IF_CHIP} board, but this build is for '${PICO_PLATFORM}'. "
                "Use a fresh build directory when switching between RP2040 and RP2350 boards, "
                "and don't set PICO_BOARD or PICO_PLATFORM yourself.")
endif()

# might help for feather?
#add_compile_definitions(PICO_DEFAULT_BOOT_STAGE2_FILE=${CMAKE_CURRENT_SOURCE_DIR}/../pico-sdk/src/rp2_common/boot_stage2/boot2_generic_03h.S)

if (NOT DEFINED ADC_ENABLED)
        set(ADC_ENABLED 1)
endif()

if (NOT DEFINED PWM_ENABLED)
        set(PWM_ENABLED 1)
endif()

if (NOT DEFINED I2S_ALLOW)
        set(I2S_ALLOW 0)
endif()

if (NOT DEFINED HUB75_ALLOW)
        set(HUB75_ALLOW 0)
endif()

if (NOT DEFINED WS2812_SIZE)
        set(WS2812_SIZE 1000)
endif()

if (NOT DEFINED WS2812_ENABLED)
        set(WS2812_ENABLED 1)
endif()

if (NOT DEFINED HUB75_MAX_LEDS)
        set(HUB75_MAX_LEDS 128*64)
endif()


configure_file("${PROJECT_SOURCE_DIR}/board_config.h.in" "${PROJECT_SOURCE_DIR}/board_config.h")

FILE(GLOB InterfaceSources interfaces/*.cpp)

add_executable(u2if
        main.cpp
        usb_descriptors.c
	ModeActivity.cpp
	${InterfaceSources}
        )


# generate the header file into the source tree as it is included in the RP2040 datasheet
pico_generate_pio_header(u2if ${CMAKE_CURRENT_LIST_DIR}/interfaces/ws2812.pio OUTPUT_DIR ${CMAKE_CURRENT_LIST_DIR}/interfaces/)
pico_generate_pio_header(u2if ${CMAKE_CURRENT_LIST_DIR}/interfaces/audio_i2s.pio OUTPUT_DIR ${CMAKE_CURRENT_LIST_DIR}/interfaces/)
pico_generate_pio_header(u2if ${CMAKE_CURRENT_LIST_DIR}/interfaces/hub75.pio OUTPUT_DIR ${CMAKE_CURRENT_LIST_DIR}/interfaces/)

target_include_directories(u2if PRIVATE ${CMAKE_CURRENT_LIST_DIR})

# Every image is built against the generic pico board, but some supported boards
# (Adafruit Feather, ItsyBitsy, QT Py, KB2040, ...) have slow-starting crystals.
# 64 matches those boards' SDK headers and replaces the old CI sed patch to xosc.c
# (https://github.com/raspberrypi/pico-sdk/pull/457).
target_compile_definitions(u2if PRIVATE PICO_XOSC_STARTUP_DELAY_MULTIPLIER=64)

target_link_libraries(u2if PRIVATE pico_stdlib pico_unique_id tinyusb_device tinyusb_board
hardware_i2c hardware_watchdog hardware_pwm hardware_adc hardware_spi
hardware_pio hardware_dma pico_sync pico_multicore)

pico_enable_stdio_usb(u2if 0)
pico_enable_stdio_uart(u2if 0) # Set to 1, call stdio_init_all(); to make printf for debugging puroposes

pico_add_extra_outputs(u2if)

# add url via pico_set_program_url
#example_auto_set_url(u2if)
