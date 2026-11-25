# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

#[=======================================================================[.rst:
FritNativeCrypto
----------------

The build of the SHA-1 and AES-128-CBC library under ``native/fritcrypto``,
which the handwritten C of ``frit.native`` extension modules shares.

.. command:: frit_native_add_crypto

  .. code-block:: cmake

    frit_native_add_crypto()

  Add the static library target ``FritNative::crypto``, compiled with the
  options of ``FritNativeModule`` for handwritten C, unless it exists
  already. Linking it makes ``frit_native_crypto.h`` available.

  Each implementation that uses processor features is compiled from a
  source of its own, with the options that let the compiler use those
  features in that source only, if a test program using the intrinsics it
  needs builds with them. ``FRIT_NATIVE_CRYPTO_HAVE_<NAME>`` then tells the
  library to select it at runtime on processors that have the features.
#]=======================================================================]

include_guard(GLOBAL)

include("${CMAKE_CURRENT_LIST_DIR}/FritNativeModule.cmake")

include(CheckCSourceCompiles)

cmake_path(SET _FRIT_NATIVE_CRYPTO_DIR NORMALIZE "${CMAKE_CURRENT_LIST_DIR}/../fritcrypto")

# Add the implementation in frit_native_crypto_<name>.c to the library if the
# compiler can build `test` with one of the sets of options given after
# ALTERNATIVES, trying them in order, and compile the source with the first
# that works. Each set is a string of options separated by spaces, or NONE
# for no options. Only the first set is tried with MSVC, without its
# options, as MSVC allows intrinsics for any processor feature anywhere.
function(_frit_native_crypto_backend name test)
    cmake_parse_arguments(PARSE_ARGV 2 arg "" "" "ALTERNATIVES")
    string(TOUPPER "${name}" upper)
    set(result "FRIT_NATIVE_CRYPTO_HAVE_${upper}")
    set(CMAKE_REQUIRED_QUIET ON)

    if(MSVC)
        set(arg_ALTERNATIVES NONE)
    endif()

    set(index 0)
    foreach(alternative IN LISTS arg_ALTERNATIVES)
        if(alternative STREQUAL "NONE")
            set(options "")
        else()
            separate_arguments(options NATIVE_COMMAND "${alternative}")
        endif()

        list(JOIN options " " CMAKE_REQUIRED_FLAGS)
        check_c_source_compiles("${test}" ${result}_${index})

        if(${result}_${index})
            set(source "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto_${name}.c")
            target_sources(frit_native_crypto PRIVATE "${source}")
            set_source_files_properties("${source}" PROPERTIES COMPILE_OPTIONS "${options}")
            set_property(SOURCE "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto.c" APPEND PROPERTY COMPILE_DEFINITIONS "${result}")
            return()
        endif()

        math(EXPR index "${index} + 1")
    endforeach()
endfunction()

function(frit_native_add_crypto)
    if(TARGET FritNative::crypto)
        return()
    endif()

    set(sources
        "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto.c"
        "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto_cpu.c"
        "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto_generic.c"
    )
    add_library(frit_native_crypto STATIC ${sources})
    add_library(FritNative::crypto ALIAS frit_native_crypto)
    set_target_properties(frit_native_crypto PROPERTIES POSITION_INDEPENDENT_CODE ON)
    target_include_directories(frit_native_crypto PUBLIC "${_FRIT_NATIVE_CRYPTO_DIR}")
    target_compile_options(frit_native_crypto PRIVATE ${FRIT_NATIVE_HANDWRITTEN_OPTIONS})

    # GCC and Clang only allow reading XCR0, which tells whether AVX can be used, when XSAVE support is enabled. It is only read
    # on processors that report XSAVE support.
    set(CMAKE_REQUIRED_FLAGS -mxsave)
    set(CMAKE_REQUIRED_QUIET ON)
    check_c_source_compiles(
        "#include <immintrin.h>
        int main(void) { return (int)_xgetbv(0); }"
        FRIT_NATIVE_CRYPTO_HAVE_XSAVE_OPTION
    )
    if(FRIT_NATIVE_CRYPTO_HAVE_XSAVE_OPTION AND NOT MSVC)
        set_source_files_properties("${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto_cpu.c" PROPERTIES COMPILE_OPTIONS -mxsave)
    endif()

    _frit_native_crypto_backend(
        x86_aesni
        "#include <immintrin.h>
        #if !defined(__x86_64__) && !defined(_M_X64)
        #error Only x86-64 is supported
        #endif
        int main(void) { __m128i x = _mm_setzero_si128(); return _mm_cvtsi128_si32(_mm_aesdec_si128(x, x)); }"
        ALTERNATIVES -maes
    )
    _frit_native_crypto_backend(
        x86_shani
        "#include <immintrin.h>
        #if !defined(__x86_64__) && !defined(_M_X64)
        #error Only x86-64 is supported
        #endif
        int main(void) { __m128i x = _mm_setzero_si128(); return _mm_extract_epi32(_mm_sha1rnds4_epu32(x, x, 0), 3); }"
        ALTERNATIVES "-msha -msse4.1"
    )
    _frit_native_crypto_backend(
        x86_avx
        "#include <immintrin.h>
        #if !defined(__x86_64__) && !defined(_M_X64)
        #error Only x86-64 is supported
        #endif
        int main(void) { __m128i x = _mm_setzero_si128(); return _mm_cvtsi128_si32(_mm_shuffle_epi8(x, x)); }"
        ALTERNATIVES -mavx
    )
    _frit_native_crypto_backend(
        x86_avx2
        "#include <immintrin.h>
        #if !defined(__x86_64__) && !defined(_M_X64)
        #error Only x86-64 is supported
        #endif
        int main(void) { __m256i x = _mm256_setzero_si256(); return _mm256_extract_epi32(_mm256_add_epi32(x, x), 0); }"
        ALTERNATIVES -mavx2
    )
    # 64-bit Arm and 32-bit Arm need different options for the Cryptographic Extension, and NEON is part of 64-bit Arm.
    _frit_native_crypto_backend(
        arm_aes
        "#include <arm_neon.h>
        #if !defined(__aarch64__) && !defined(__arm__) && !defined(_M_ARM64)
        #error Only Arm is supported
        #endif
        int main(void) { uint8x16_t x = vdupq_n_u8(0); return vgetq_lane_u8(vaesimcq_u8(vaesdq_u8(x, x)), 0); }"
        ALTERNATIVES "-march=armv8-a+crypto" "-march=armv8-a -mfpu=crypto-neon-fp-armv8" NONE
    )
    _frit_native_crypto_backend(
        arm_sha1
        "#include <arm_neon.h>
        #if !defined(__aarch64__) && !defined(__arm__) && !defined(_M_ARM64)
        #error Only Arm is supported
        #endif
        int main(void) { uint32x4_t x = vdupq_n_u32(0); return (int)vgetq_lane_u32(vsha1cq_u32(x, vsha1h_u32(0), x), 0); }"
        ALTERNATIVES "-march=armv8-a+crypto" "-march=armv8-a -mfpu=crypto-neon-fp-armv8" NONE
    )
    _frit_native_crypto_backend(
        arm_neon
        "#include <arm_neon.h>
        #if !defined(__aarch64__) && !defined(__arm__) && !defined(_M_ARM64)
        #error Only Arm is supported
        #endif
        int main(void) { uint32x4_t x = vdupq_n_u32(1); return (int)vgetq_lane_u32(vsliq_n_u32(x, x, 5), 0); }"
        ALTERNATIVES NONE -mfpu=neon
    )
endfunction()
