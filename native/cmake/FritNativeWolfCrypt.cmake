# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

# Build only the upstream sources needed for AES-CBC and SHA-1. Keep the C
# fallback in the build so wolfCrypt can select AES instructions at runtime.
function(_frit_native_provide_wolfssl)
    set(root "${FRIT_NATIVE_VENDOR_DIR}/wolfssl")
    set(source "${root}/wolfcrypt/src")
    if(NOT EXISTS "${source}/aes.c")
        message(FATAL_ERROR "The wolfSSL sources are missing. Run git submodule update --init --recursive and try again.")
    endif()

    add_library(frit_wolfcrypt STATIC "${source}/aes.c" "${source}/sha.c" "${source}/cpuid.c" "${source}/wc_port.c")
    add_library(FritNative::wolfssl ALIAS frit_wolfcrypt)
    set_target_properties(frit_wolfcrypt PROPERTIES POSITION_INDEPENDENT_CODE ON)
    target_include_directories(frit_wolfcrypt SYSTEM PUBLIC "${root}")
    target_compile_definitions(
        frit_wolfcrypt
        PUBLIC
            NO_WOLFSSL_MEMORY
            WOLFSSL_CUSTOM_CONFIG
            WOLFCRYPT_ONLY
            NO_AES_DECRYPT
            NO_BIG_INT
            NO_RSA
            NO_DH
            NO_DSA
            NO_ASN
            NO_MD5
            NO_SHA256
            NO_RC4
            NO_DES3
            WC_NO_RNG
    )

    if(CMAKE_OSX_ARCHITECTURES)
        set(arch "${CMAKE_OSX_ARCHITECTURES}")
    elseif(CMAKE_C_COMPILER_ARCHITECTURE_ID)
        set(arch "${CMAKE_C_COMPILER_ARCHITECTURE_ID}")
    else()
        set(arch "${CMAKE_SYSTEM_PROCESSOR}")
    endif()
    string(TOLOWER "${arch}" arch)

    if(arch MATCHES "^(x64|x86_64|amd64)$")
        target_compile_definitions(frit_wolfcrypt PUBLIC WOLFSSL_AESNI WOLFSSL_X86_64_BUILD)
        if(MSVC)
            target_sources(frit_wolfcrypt PRIVATE "${source}/aes_x86_64_asm.asm")
        else()
            target_sources(frit_wolfcrypt PRIVATE "${source}/aes_x86_64_asm.S")
            set_property(SOURCE "${source}/aes.c" APPEND PROPERTY COMPILE_OPTIONS -maes)
        endif()
    elseif(arch MATCHES "^(arm64|aarch64)$")
        target_compile_definitions(frit_wolfcrypt PUBLIC WOLFSSL_ARMASM)
        if(MSVC)
            set(assembly "${source}/port/arm/armv8-aes-asm.asm")
            set(object "${CMAKE_CURRENT_BINARY_DIR}/wolfcrypt-armv8-aes.obj")
            add_custom_command(
                OUTPUT "${object}"
                COMMAND "${CMAKE_ASM_MARMASM_COMPILER}" -o "${object}" -PreDefine "HAVE_AES_CBC SETL {TRUE}" "${assembly}"
                DEPENDS "${assembly}"
                VERBATIM
            )
            target_sources(frit_wolfcrypt PRIVATE "${object}")
        else()
            target_sources(frit_wolfcrypt PRIVATE "${source}/port/arm/armv8-aes-asm.S")
        endif()
    else()
        message(FATAL_ERROR "The accelerated wolfCrypt build does not support the target architecture '${arch}'.")
    endif()
endfunction()
