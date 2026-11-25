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
# compiler can build `test` with `options`, compiling the source with them.
# The options are only used with GCC and Clang, as MSVC allows intrinsics for
# any processor feature anywhere.
function(_frit_native_crypto_backend name test)
    cmake_parse_arguments(PARSE_ARGV 2 arg "" "" "OPTIONS")
    string(TOUPPER "${name}" upper)

    if(MSVC)
        set(arg_OPTIONS "")
    endif()

    list(JOIN arg_OPTIONS " " CMAKE_REQUIRED_FLAGS)
    set(CMAKE_REQUIRED_QUIET ON)
    check_c_source_compiles("${test}" FRIT_NATIVE_CRYPTO_HAVE_${upper})

    if(FRIT_NATIVE_CRYPTO_HAVE_${upper})
        set(source "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto_${name}.c")
        target_sources(frit_native_crypto PRIVATE "${source}")
        set_source_files_properties("${source}" PROPERTIES COMPILE_OPTIONS "${arg_OPTIONS}")
        set_property(SOURCE "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto.c" APPEND PROPERTY COMPILE_DEFINITIONS "FRIT_NATIVE_CRYPTO_HAVE_${upper}")
    endif()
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
        OPTIONS -maes
    )
    _frit_native_crypto_backend(
        x86_shani
        "#include <immintrin.h>
        #if !defined(__x86_64__) && !defined(_M_X64)
        #error Only x86-64 is supported
        #endif
        int main(void) { __m128i x = _mm_setzero_si128(); return _mm_extract_epi32(_mm_sha1rnds4_epu32(x, x, 0), 3); }"
        OPTIONS -msha -msse4.1
    )
    _frit_native_crypto_backend(
        x86_avx
        "#include <immintrin.h>
        #if !defined(__x86_64__) && !defined(_M_X64)
        #error Only x86-64 is supported
        #endif
        int main(void) { __m128i x = _mm_setzero_si128(); return _mm_cvtsi128_si32(_mm_shuffle_epi8(x, x)); }"
        OPTIONS -mavx
    )
    _frit_native_crypto_backend(
        x86_avx2
        "#include <immintrin.h>
        #if !defined(__x86_64__) && !defined(_M_X64)
        #error Only x86-64 is supported
        #endif
        int main(void) { __m256i x = _mm256_setzero_si256(); return _mm256_extract_epi32(_mm256_add_epi32(x, x), 0); }"
        OPTIONS -mavx2
    )
endfunction()
