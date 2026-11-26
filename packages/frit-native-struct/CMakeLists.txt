# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_struct LANGUAGES C)

set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/native")
if(NOT EXISTS "${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
    set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../native")
endif()

include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")

frit_native_add_module(_struct PACKAGE frit.native.struct)
