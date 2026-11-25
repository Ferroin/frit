# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_chd LANGUAGES C)

set(LIBCHDR_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/vendor/libchdr")

if(NOT EXISTS "${LIBCHDR_SOURCE_DIR}/CMakeLists.txt")
    message(FATAL_ERROR "The vendored libchdr sources are missing. " "Run `git submodule update --init --recursive` and try again.")
endif()

# The build support shared by all frit.native packages is reached through a
# symbolic link, which is replaced by a copy in source distributions. Fall
# back to its location in the repository for checkouts made without support
# for symbolic links.
set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/native")

if(NOT EXISTS "${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeDependencies.cmake")
    set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../native")
endif()

include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeDependencies.cmake")
include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeModule.cmake")

# libchdr is built against the shared vendored zlib and zstd in place of the
# copies it bundles. The LZMA SDK and dr_flac, which it also bundles, are
# specific to it and are used as they are.
frit_native_require(zlib zstd)

# Configuration of the vendored libchdr: a static, position-independent
# library that reconstructs complete CD sectors and verifies decoded hunks.
set(BUILD_SHARED_LIBS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(WITH_SYSTEM_ZLIB ON CACHE BOOL "" FORCE)
set(WITH_SYSTEM_ZSTD ON CACHE BOOL "" FORCE)
set(CHDR_WANT_RAW_DATA_SECTOR ON CACHE BOOL "" FORCE)
set(CHDR_WANT_SUBCODE ON CACHE BOOL "" FORCE)
set(CHDR_VERIFY_BLOCK_CRC ON CACHE BOOL "" FORCE)
set(BUILD_FUZZER OFF CACHE BOOL "" FORCE)
set(BUILD_LTO OFF CACHE BOOL "" FORCE)
set(INSTALL_STATIC_LIBS OFF CACHE BOOL "" FORCE)

# libchdr only uses the optimized assembly LZMA decoder of the LZMA SDK on
# Linux arm64 and Windows x86_64. The arm64 version also supports macOS, so
# it is used there as well, unless WITH_LZMA_ASM is turned off. The x86_64
# version is only available for MASM, and therefore cannot be used on the
# other platforms. The assembler has to be enabled before libchdr is added,
# so that it is available in the directory that defines the LZMA library.
if(APPLE)
    include(CheckSymbolExists)
    check_symbol_exists("__aarch64__" "" FRIT_NATIVE_CHD_ARM64)
    if(FRIT_NATIVE_CHD_ARM64)
        enable_language(ASM)
    endif()
endif()

add_subdirectory("${LIBCHDR_SOURCE_DIR}" libchdr EXCLUDE_FROM_ALL)

if(WITH_LZMA_ASM AND FRIT_NATIVE_CHD_ARM64)
    get_target_property(FRIT_NATIVE_CHD_LZMA_DIR chdr-lzma SOURCE_DIR)
    target_compile_definitions(chdr-lzma PRIVATE Z7_LZMA_DEC_OPT)
    target_sources(chdr-lzma PRIVATE "${FRIT_NATIVE_CHD_LZMA_DIR}/Asm/arm64/LzmaDecOpt.S")
endif()

# libchdr does not expose its version at runtime, so it is taken from its build system.
get_directory_property(LIBCHDR_VERSION DIRECTORY "${LIBCHDR_SOURCE_DIR}" DEFINITION chdr_VERSION)

frit_native_add_module(_chd PACKAGE frit.native.chd SOURCES _chd_prepare.c)
target_link_libraries(_chd PRIVATE chdr-static)
target_compile_definitions(_chd PRIVATE "FRIT_LIBCHDR_VERSION=\"${LIBCHDR_VERSION}\"")
