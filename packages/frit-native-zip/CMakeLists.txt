# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_zip LANGUAGES C)

set(ZSTD_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/vendor/zstd")

if(NOT EXISTS "${ZSTD_SOURCE_DIR}/build/cmake/CMakeLists.txt" OR NOT EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/vendor/zlib/deflate.c")
    message(FATAL_ERROR "The vendored zlib or zstd sources are missing. " "Run `git submodule update --init --recursive` and try again.")
endif()

# The build support shared by all frit.native packages is reached through a
# symbolic link, which is replaced by a copy in source distributions. Fall
# back to its location in the repository for checkouts made without support
# for symbolic links.
set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/native")

if(NOT EXISTS "${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")
    set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../native")
endif()

include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")

# TorrentZip archives are defined by the output of zlib 1.1.3, so this
# package links its own copy of that release instead of the shared zlib,
# which is a different release. Only the deflate side of it is built.
set(ZLIB_1_1_3_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/vendor/zlib")
add_subdirectory("${FRIT_NATIVE_SHARED_DIR}/cmake/zlib-1.1.3" zlib-1.1.3 EXCLUDE_FROM_ALL)

# RVZSTD archives are only reproducible with the exact zstd release that
# defines the format, in its multithreaded mode, so this package carries its
# own copy of zstd instead of the shared one, which is a different release
# built without support for threads. Neither shared copy is linked into this
# module, so they cannot clash.
set(BUILD_SHARED_LIBS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
# The build system of this zstd release declares compatibility with CMake
# versions that current CMake no longer supports.
set(CMAKE_POLICY_VERSION_MINIMUM 3.5)
set(ZSTD_BUILD_CONTRIB OFF CACHE BOOL "" FORCE)
set(ZSTD_BUILD_PROGRAMS OFF CACHE BOOL "" FORCE)
set(ZSTD_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(ZSTD_BUILD_STATIC ON CACHE BOOL "" FORCE)
set(ZSTD_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(ZSTD_LEGACY_SUPPORT OFF CACHE BOOL "" FORCE)
set(ZSTD_MULTITHREAD_SUPPORT ON CACHE BOOL "" FORCE)

add_subdirectory("${ZSTD_SOURCE_DIR}/build/cmake" zstd EXCLUDE_FROM_ALL)

frit_native_add_module(_zip PACKAGE frit.native.zip)
# The zstd build only provides its headers to targets in its own directory.
target_include_directories(_zip PRIVATE "${ZSTD_SOURCE_DIR}/lib")
target_link_libraries(_zip PRIVATE frit_zlib_1_1_3_deflate libzstd_static)
