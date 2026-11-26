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

# Build a copy of libchdr's reader with an internal open function for worker
# handles. The original handle owns the immutable maps. Workers still own
# their codecs, scratch space, and callbacks.
set(FRIT_CHD_SOURCE "${LIBCHDR_SOURCE_DIR}/src/libchdr_chd.c")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${FRIT_CHD_SOURCE}")
file(READ "${FRIT_CHD_SOURCE}" FRIT_CHD_READER)
string(REPLACE "\r\n" "\n" FRIT_CHD_READER "${FRIT_CHD_READER}")
function(frit_chd_replace old new)
    string(FIND "${FRIT_CHD_READER}" "${old}" offset)
    if(offset EQUAL -1)
        message(FATAL_ERROR "libchdr's reader has changed. Update the shared-map integration.")
    endif()
    string(REPLACE "${old}" "${new}" updated "${FRIT_CHD_READER}")
    set(FRIT_CHD_READER "${updated}" PARENT_SCOPE)
endfunction()

frit_chd_replace(
    [=[#include "../include/libchdr/chd.h"]=]
    [=[#include "_chd_libchdr.h"]=]
)
frit_chd_replace(
    "struct _chd_file
{"
    "struct _chd_file
{
    int borrowed_map;"
)
string(
    CONCAT FRIT_CHD_OPEN
    "CHD_EXPORT chd_error chd_open_core_file_callbacks(const core_file_callbacks *callbacks, "
    "const void *user_data, int mode, chd_file *parent, chd_file **chd)\n{"
)
frit_chd_replace(
    "${FRIT_CHD_OPEN}"
    [=[chd_error frit_native_chd_open_shared(
    const core_file_callbacks *callbacks, const void *user_data, int mode,
    chd_file *parent, const chd_file *map_owner, chd_file **chd
) {]=]
)

frit_chd_replace(
    [=[newchd->file_size = core_fsize(&newchd->file);]=]
    [=[newchd->file_size = map_owner == NULL ? core_fsize(&newchd->file) : map_owner->file_size;]=]
)
frit_chd_replace(
    [=[err = header_read(newchd);
	if (err != CHDERR_NONE)
		EARLY_EXIT(err);]=]
    [=[if (map_owner == NULL) {
        err = header_read(newchd);
        if (err != CHDERR_NONE) {
            EARLY_EXIT(err);
        }
    } else {
        newchd->header = map_owner->header;
        newchd->header.rawmap = NULL;
        err = CHDERR_NONE;
    }]=]
)
frit_chd_replace(
    [=[/* now read the hunk map */
	if (newchd->header.version < 5)]=]
    [=[/* now read or borrow the hunk map */
    if (map_owner != NULL) {
        newchd->map = map_owner->map;
        newchd->header.rawmap = map_owner->header.rawmap;
        newchd->borrowed_map = 1;
    } else if (newchd->header.version < 5)]=]
)
frit_chd_replace(
    "if (chd->header.rawmap != NULL)"
    "if (!chd->borrowed_map && chd->header.rawmap != NULL)"
)
frit_chd_replace(
    "if (chd->map != NULL)"
    "if (!chd->borrowed_map && chd->map != NULL)"
)
string(
    APPEND FRIT_CHD_READER
    [=[

CHD_EXPORT chd_error chd_open_core_file_callbacks(
    const core_file_callbacks *callbacks, const void *user_data, int mode, chd_file *parent, chd_file **chd
)
{
    return frit_native_chd_open_shared(callbacks, user_data, mode, parent, NULL, chd);
}

uint32_t frit_native_chd_hunk_span(const chd_file *chd, uint32_t index, uint64_t *offset)
{
    const chd_header *header = &chd->header;

    if (header->version < 5) {
        const map_entry *entry = &chd->map[index];
        *offset = entry->offset;
        switch (entry->flags & MAP_ENTRY_FLAG_TYPE_MASK) {
            case V34_MAP_ENTRY_TYPE_COMPRESSED:
                return entry->length;
            case V34_MAP_ENTRY_TYPE_UNCOMPRESSED:
                return header->hunkbytes;
            default:
                return 0;
        }
    }
    const uint8_t *raw = header->rawmap + (size_t)header->mapentrybytes * index;
    if (header->compression[0] == CHD_CODEC_NONE) {
        *offset = (uint64_t)get_bigendian_uint32_t(raw) * header->hunkbytes;
        return *offset == 0 ? 0 : header->hunkbytes;
    }
    if (raw[0] > COMPRESSION_NONE) {
        return 0;
    }
    *offset = get_bigendian_uint48(raw + 4);
    return get_bigendian_uint24(raw + 1);
}
]=]
)

set(FRIT_CHD_GENERATED "${CMAKE_CURRENT_BINARY_DIR}/libchdr_reader.c")
file(CONFIGURE OUTPUT "${FRIT_CHD_GENERATED}" CONTENT "@FRIT_CHD_READER@" @ONLY)
get_target_property(FRIT_CHD_SOURCES chdr-static SOURCES)
list(REMOVE_ITEM FRIT_CHD_SOURCES src/libchdr_chd.c)
set_property(TARGET chdr-static PROPERTY SOURCES "${FRIT_CHD_SOURCES};${FRIT_CHD_GENERATED}")
# The generated source retains libchdr's includes relative to its original source directory.
target_include_directories(
    chdr-static
    PRIVATE "${LIBCHDR_SOURCE_DIR}/src" "${LIBCHDR_SOURCE_DIR}/include" "${CMAKE_CURRENT_SOURCE_DIR}/frit/native/chd"
)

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
