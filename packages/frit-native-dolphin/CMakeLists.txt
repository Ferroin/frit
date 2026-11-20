# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_dolphin LANGUAGES C)
if(MSVC)
    if(CMAKE_C_COMPILER_ARCHITECTURE_ID STREQUAL "ARM64")
        enable_language(ASM_MARMASM)
    else()
        enable_language(ASM_MASM)
    endif()
else()
    enable_language(ASM)
endif()

set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/native")
if(NOT EXISTS "${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
    set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../native")
endif()

include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeDependencies.cmake")

frit_native_require(wolfssl)
frit_native_add_module(_dolphin PACKAGE frit.native.dolphin SOURCES _dolphin_prepare.c)
target_link_libraries(_dolphin PRIVATE FritNative::wolfssl)
