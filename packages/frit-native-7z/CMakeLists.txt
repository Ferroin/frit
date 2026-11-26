# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: LGPL-2.1-or-later

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_7z LANGUAGES C CXX)

set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/native")
if(NOT EXISTS "${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
    set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../native")
endif()

include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeSevenZip.cmake")
frit_native_add_seven_zip("${CMAKE_CURRENT_SOURCE_DIR}/vendor/7zip")

frit_native_add_module(_seven_zip PACKAGE frit.native.seven_zip INSTALL_PACKAGE frit.native.7z)
set(bridge "${CMAKE_CURRENT_SOURCE_DIR}/frit/native/seven_zip")
target_sources(_seven_zip PRIVATE "${bridge}/_seven_zip_bridge.cpp")
target_include_directories(_seven_zip PRIVATE "${bridge}")
target_compile_features(_seven_zip PRIVATE cxx_std_17)
set_target_properties(_seven_zip PROPERTIES CXX_EXTENSIONS OFF CXX_VISIBILITY_PRESET hidden)
if(MSVC)
    set_source_files_properties("${bridge}/_seven_zip_bridge.cpp" PROPERTIES COMPILE_OPTIONS /W4)
    target_compile_definitions(_seven_zip PRIVATE UNICODE _UNICODE)
else()
    set_source_files_properties("${bridge}/_seven_zip_bridge.cpp" PROPERTIES COMPILE_OPTIONS "-Wall;-Wextra;-Wpedantic")
endif()
target_link_libraries(_seven_zip PRIVATE frit_seven_zip)

install(
    FILES "${bridge}/__init__.py" "${bridge}/_metadata.py" "${bridge}/_seven_zip.pyi" "${bridge}/_volumes.py" "${bridge}/py.typed"
    DESTINATION frit/native/7z
)
