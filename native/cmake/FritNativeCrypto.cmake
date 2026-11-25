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
#]=======================================================================]

include_guard(GLOBAL)

include("${CMAKE_CURRENT_LIST_DIR}/FritNativeModule.cmake")

cmake_path(SET _FRIT_NATIVE_CRYPTO_DIR NORMALIZE "${CMAKE_CURRENT_LIST_DIR}/../fritcrypto")

function(frit_native_add_crypto)
    if(TARGET FritNative::crypto)
        return()
    endif()

    set(sources "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto.c" "${_FRIT_NATIVE_CRYPTO_DIR}/frit_native_crypto_generic.c")
    add_library(frit_native_crypto STATIC ${sources})
    add_library(FritNative::crypto ALIAS frit_native_crypto)
    set_target_properties(frit_native_crypto PROPERTIES POSITION_INDEPENDENT_CODE ON)
    target_include_directories(frit_native_crypto PUBLIC "${_FRIT_NATIVE_CRYPTO_DIR}")
    target_compile_options(frit_native_crypto PRIVATE ${FRIT_NATIVE_HANDWRITTEN_OPTIONS})
endfunction()
