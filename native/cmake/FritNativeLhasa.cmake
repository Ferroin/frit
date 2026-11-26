# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

include_guard(GLOBAL)

function(frit_native_add_lhasa source)
    set(lib "${source}/lib")
    if(NOT EXISTS "${lib}/lha_basic_reader.c")
        message(FATAL_ERROR "The vendored lhasa sources are missing. Run git submodule update --init --recursive.")
    endif()

    # The basic reader only uses the input stream and decoders. Keep the
    # filesystem extraction code and command-line tool out of the extension.
    add_library(
        frit_lhasa
        STATIC
        "${lib}/crc16.c"
        "${lib}/ext_header.c"
        "${lib}/lha_basic_reader.c"
        "${lib}/lha_decoder.c"
        "${lib}/lha_endian.c"
        "${lib}/lha_file_header.c"
        "${lib}/lha_input_stream.c"
        "${lib}/lh1_decoder.c"
        "${lib}/lh5_decoder.c"
        "${lib}/lh6_decoder.c"
        "${lib}/lh7_decoder.c"
        "${lib}/lhx_decoder.c"
        "${lib}/lk7_decoder.c"
        "${lib}/lz5_decoder.c"
        "${lib}/lzs_decoder.c"
        "${lib}/macbinary.c"
        "${lib}/null_decoder.c"
        "${lib}/pm1_decoder.c"
        "${lib}/pm2_decoder.c"
    )
    if(WIN32)
        target_sources(frit_lhasa PRIVATE "${lib}/lha_arch_win32.c")
    else()
        target_sources(frit_lhasa PRIVATE "${lib}/lha_arch_unix.c")
        target_compile_definitions(frit_lhasa PRIVATE _FILE_OFFSET_BITS=64)
    endif()
    set_target_properties(frit_lhasa PROPERTIES POSITION_INDEPENDENT_CODE ON C_VISIBILITY_PRESET hidden)
    target_include_directories(frit_lhasa SYSTEM PUBLIC "${lib}" "${lib}/public")
endfunction()
