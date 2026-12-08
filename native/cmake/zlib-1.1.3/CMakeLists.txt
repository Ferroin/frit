# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

# A static build of the deflate side of zlib 1.1.3 from unmodified upstream sources, which do not include a CMake build.
#
# This is used only by frit.native.zip, as the TorrentZip format is defined by the output of this release. Only the
# sources that deflate needs are built: inflate and the gz* file functions, where the known vulnerabilities of this
# release are, are left out entirely.
#
# The caller sets ZLIB_1_1_3_SOURCE_DIR and links the `frit_zlib_1_1_3_deflate` target, whose interface provides the
# headers of this release.

set(ZLIB_1_1_3_SOURCE_DIR "" CACHE PATH "Directory containing the zlib 1.1.3 sources")

if(NOT EXISTS "${ZLIB_1_1_3_SOURCE_DIR}/deflate.c")
    message(FATAL_ERROR "The zlib 1.1.3 sources are missing from ${ZLIB_1_1_3_SOURCE_DIR}.")
endif()

set(sources adler32.c deflate.c trees.c zutil.c)
list(TRANSFORM sources PREPEND "${ZLIB_1_1_3_SOURCE_DIR}/")

add_library(frit_zlib_1_1_3_deflate STATIC ${sources})
# The sources use old-style function definitions, which C23 removed.
set_target_properties(
    frit_zlib_1_1_3_deflate
    PROPERTIES POSITION_INDEPENDENT_CODE ON C_STANDARD 99 C_STANDARD_REQUIRED ON
)
target_include_directories(frit_zlib_1_1_3_deflate SYSTEM INTERFACE "${ZLIB_1_1_3_SOURCE_DIR}")

# The zconf.h of this release omits the Byte type on Apple platforms, so a header that supplies it is included ahead of
# every source of the library and of every target that links it, which may include zlib.h.
set(byte_header "${CMAKE_CURRENT_SOURCE_DIR}/frit_native_zlib_byte.h")
target_compile_options(
    frit_zlib_1_1_3_deflate
    PUBLIC "$<$<C_COMPILER_ID:MSVC>:/FI${byte_header}>" "$<$<NOT:$<C_COMPILER_ID:MSVC>>:SHELL:-include ${byte_header}>"
)
