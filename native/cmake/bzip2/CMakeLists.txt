# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

# A static build of libbz2 from unmodified upstream sources, which do not include a CMake build.

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_bzip2 LANGUAGES C)

set(BZIP2_SOURCE_DIR "" CACHE PATH "Directory containing the bzip2 sources")

if(NOT EXISTS "${BZIP2_SOURCE_DIR}/bzlib.c")
    message(FATAL_ERROR "The bzip2 sources are missing from ${BZIP2_SOURCE_DIR}.")
endif()

set(sources
    blocksort.c
    bzlib.c
    compress.c
    crctable.c
    decompress.c
    huffman.c
    randtable.c
)
list(TRANSFORM sources PREPEND "${BZIP2_SOURCE_DIR}/")

add_library(bz2 STATIC ${sources})
target_compile_definitions(bz2 PRIVATE _FILE_OFFSET_BITS=64)

include(GNUInstallDirs)
install(TARGETS bz2 ARCHIVE DESTINATION "${CMAKE_INSTALL_LIBDIR}")
install(FILES "${BZIP2_SOURCE_DIR}/bzlib.h" DESTINATION "${CMAKE_INSTALL_INCLUDEDIR}")
