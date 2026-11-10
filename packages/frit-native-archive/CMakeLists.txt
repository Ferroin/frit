# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-2-Clause

cmake_minimum_required(VERSION 3.21...4.3)

project(frit_native_archive LANGUAGES C)

option(FRIT_NATIVE_WERROR "Treat Cython and C compiler warnings in the bindings as errors." OFF)

set(LIBARCHIVE_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/vendor/libarchive")

if(NOT EXISTS "${LIBARCHIVE_SOURCE_DIR}/CMakeLists.txt")
    message(FATAL_ERROR "The vendored libarchive sources are missing. " "Run `git submodule update --init --recursive` and try again.")
endif()

find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)

# The compression libraries are the only external libraries used, and all
# of them are required so that format support does not vary between builds.
find_package(ZLIB REQUIRED)
find_package(BZip2 REQUIRED)
find_package(LibLZMA REQUIRED)
find_library(ZSTD_LIBRARY NAMES zstd libzstd REQUIRED)
find_path(ZSTD_INCLUDE_DIR zstd.h REQUIRED)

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

set(PACKAGE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/frit/native/archive")
set(CYTHON_SOURCE "${PACKAGE_DIR}/_archive.pyx")
set(CYTHON_OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/_archive.c")
set(CYTHON_FLAGS -3 --module-name frit.native.archive._archive)

if(FRIT_NATIVE_WERROR)
    list(APPEND CYTHON_FLAGS --warning-errors --warning-extra)
endif()

add_custom_command(
    OUTPUT "${CYTHON_OUTPUT}"
    COMMAND Python::Interpreter -m cython ${CYTHON_FLAGS} --depfile -o "${CYTHON_OUTPUT}" "${CYTHON_SOURCE}"
    DEPENDS "${CYTHON_SOURCE}"
    DEPFILE "${CYTHON_OUTPUT}.dep"
    COMMENT "Generating C source for frit.native.archive._archive"
    VERBATIM
)

python_add_library(_archive MODULE WITH_SOABI "${CYTHON_OUTPUT}")
target_link_libraries(_archive PRIVATE archive_static)
target_compile_definitions(_archive PRIVATE LIBARCHIVE_STATIC)

if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    # Stricter warning sets are not usable, as the generated code is outside of our control.
    target_compile_options(_archive PRIVATE -Wall)

    if(FRIT_NATIVE_WERROR)
        target_compile_options(_archive PRIVATE -Werror)
    endif()
elseif(MSVC)
    target_compile_options(_archive PRIVATE /W3)

    if(FRIT_NATIVE_WERROR)
        target_compile_options(_archive PRIVATE /WX)
    endif()
endif()

if(UNIX AND NOT APPLE)
    # Keep the symbols of the bundled libarchive out of the dynamic symbol
    # table, so that they cannot clash with any other copy in the process.
    target_link_options(_archive PRIVATE LINKER:--exclude-libs,ALL)
endif()

install(TARGETS _archive LIBRARY DESTINATION frit/native/archive)
