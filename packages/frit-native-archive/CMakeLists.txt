# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-2-Clause

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_archive LANGUAGES C)

set(LIBARCHIVE_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/vendor/libarchive")

if(NOT EXISTS "${LIBARCHIVE_SOURCE_DIR}/CMakeLists.txt")
    message(FATAL_ERROR "The vendored libarchive sources are missing. " "Run `git submodule update --init --recursive` and try again.")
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

# The compression libraries are the only libraries libarchive is built with.
# They are vendored and linked statically, and this also directs the
# find_package() calls made by libarchive to the vendored builds.
frit_native_require(zlib bzip2 xz zstd)

# Configuration of the vendored libarchive: a static, position-independent
# library with nothing but the required compression libraries enabled.
set(BUILD_SHARED_LIBS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
foreach(
    feature
    IN
    ITEMS BZip2 LZMA ZLIB ZSTD ICONV
)
    set(ENABLE_${feature} ON CACHE BOOL "" FORCE)
endforeach()
foreach(
    feature
    IN
    ITEMS
        ACL
        BSDXML
        CAT
        CNG
        COVERAGE
        CPIO
        EXPAT
        INSTALL
        LIBB2
        LIBGCC
        LIBXML2
        LZ4
        LZO
        MBEDTLS
        MD
        NETTLE
        OPENSSL
        PCRE2POSIX
        PCREPOSIX
        TAR
        TEST
        UNZIP
        WERROR
        WIN32_XMLLITE
        XATTR
)
    set(ENABLE_${feature} OFF CACHE BOOL "" FORCE)
endforeach()

add_subdirectory("${LIBARCHIVE_SOURCE_DIR}" libarchive EXCLUDE_FROM_ALL)

frit_native_add_module(_archive PACKAGE frit.native.archive SOURCES _archive_prepare.c _archive_locale.c)
# liblzma is also used directly by the handwritten sources of the module.
target_link_libraries(_archive PRIVATE archive_static FritNative::xz)
target_compile_definitions(_archive PRIVATE LIBARCHIVE_STATIC)
