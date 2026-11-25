# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_dolphin LANGUAGES C)

set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/native")
if(NOT EXISTS "${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
    set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../native")
endif()

include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeCrypto.cmake")

frit_native_add_crypto()
frit_native_add_module(_dolphin PACKAGE frit.native.dolphin SOURCES _dolphin_prepare.c)
target_link_libraries(_dolphin PRIVATE FritNative::crypto)
