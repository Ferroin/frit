# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-2-Clause

cmake_minimum_required(VERSION 3.26...4.3)

project(frit_native_archive LANGUAGES C)

option(FRIT_NATIVE_WERROR "Treat Cython and C compiler warnings in the bindings as errors." OFF)

set(LIBARCHIVE_SOURCE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/vendor/libarchive")

if(NOT EXISTS "${LIBARCHIVE_SOURCE_DIR}/CMakeLists.txt")
    message(FATAL_ERROR "The vendored libarchive sources are missing. " "Run `git submodule update --init --recursive` and try again.")
endif()

# The extension targets the stable ABI of the oldest supported Python version.
# This MUST match `wheel.py-api` in pyproject.toml.
set(FRIT_NATIVE_SABI_VERSION 3.14)

find_package(Python REQUIRED COMPONENTS Interpreter Development.SABIModule)

# The build support shared by all frit.native packages is reached through a
# symbolic link, which is replaced by a copy in source distributions. Fall
# back to its location in the repository for checkouts made without support
# for symbolic links.
set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/native")

if(NOT EXISTS "${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeDependencies.cmake")
    set(FRIT_NATIVE_SHARED_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../native")
endif()

include("${FRIT_NATIVE_SHARED_DIR}/cmake/FritNativeDependencies.cmake")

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

python_add_library(_archive MODULE USE_SABI ${FRIT_NATIVE_SABI_VERSION} "${CYTHON_OUTPUT}")

# The suffix CMake derives from the interpreter running the build is not
# necessarily one that older supported versions recognize, so the suffix
# every version accepts for the stable ABI is set explicitly. Windows uses
# the plain extension module suffix, which is the default.
if(NOT WIN32)
    set_target_properties(_archive PROPERTIES SUFFIX ".abi3.so")
endif()
target_link_libraries(_archive PRIVATE archive_static)
target_compile_definitions(_archive PRIVATE LIBARCHIVE_STATIC CYTHON_LIMITED_API=1)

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

# Keep the symbols of the bundled libraries out of the dynamic symbol table,
# so that they cannot clash with any other copy of them in the process.
if(APPLE)
    target_link_options(_archive PRIVATE LINKER:-exported_symbol,_PyInit__archive)
elseif(UNIX)
    target_link_options(_archive PRIVATE LINKER:--exclude-libs,ALL)
endif()

install(TARGETS _archive LIBRARY DESTINATION frit/native/archive)
