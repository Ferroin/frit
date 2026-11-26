# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: ISC

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_lhasa LANGUAGES C)

set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/native")
if(NOT EXISTS "${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
    set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../native")
endif()

include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeLhasa.cmake")
frit_native_add_lhasa("${CMAKE_CURRENT_SOURCE_DIR}/vendor/lhasa")
frit_native_add_module(_lhasa PACKAGE frit.native.lhasa)
target_link_libraries(_lhasa PRIVATE frit_lhasa)
