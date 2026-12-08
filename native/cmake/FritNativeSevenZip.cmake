# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

include_guard(GLOBAL)

function(frit_native_add_seven_zip source)
    if(NOT EXISTS "${source}/CPP/7zip/Archive/7z/7zHandler.h")
        message(FATAL_ERROR "The vendored 7-Zip sources are missing. Run git submodule update --init --recursive.")
    endif()

    # Object files containing codec registrars must be linked even when
    # they have no directly referenced symbols.
    add_library(frit_seven_zip OBJECT)
    function(seven_zip_sources directory suffix)
        set(sources ${ARGN})
        list(TRANSFORM sources PREPEND "${source}/${directory}/")
        list(TRANSFORM sources APPEND ".${suffix}")
        target_sources(frit_seven_zip PRIVATE ${sources})
    endfunction()

    seven_zip_sources(
        C
        c
        7zCrc
        7zCrcOpt
        7zStream
        Aes
        AesOpt
        Alloc
        Bcj2
        Bcj2Enc
        Bra
        Bra86
        BraIA64
        BwtSort
        CpuArch
        Delta
        HuffEnc
        LzFind
        LzFindMt
        LzFindOpt
        Lzma2Dec
        Lzma2DecMt
        Lzma2Enc
        LzmaDec
        LzmaEnc
        MtCoder
        MtDec
        Ppmd7
        Ppmd7Dec
        Ppmd7Enc
        Sha1
        Sha1Opt
        Sha256
        Sha256Opt
        Sha512
        Sha512Opt
        Sort
        SwapBytes
        Threads
        Xxh64
        ZstdDec
    )
    seven_zip_sources(
        CPP/Common
        cpp
        CRC
        IntToString
        LzFindPrepare
        MyString
        MyVector
        MyXml
        NewHandler
        Sha1Prepare
        Sha256Prepare
        Sha512Prepare
        StringConvert
        StringToInt
        UTFConvert
        Wildcard
    )
    seven_zip_sources(
        CPP/Windows
        cpp
        FileDir
        FileFind
        FileIO
        FileName
        PropVariant
        PropVariantUtils
        Synchronization
        System
        TimeUtils
    )
    if(WIN32)
        target_link_libraries(frit_seven_zip PUBLIC advapi32 oleaut32 uuid)
        target_compile_definitions(frit_seven_zip PRIVATE UNICODE _UNICODE)
    else()
        seven_zip_sources(CPP/Common cpp MyWindows)
        target_compile_definitions(frit_seven_zip PRIVATE _FILE_OFFSET_BITS=64)
    endif()

    seven_zip_sources(
        CPP/7zip/Common
        cpp
        CreateCoder
        CWrappers
        FilterCoder
        InBuffer
        InOutTempBuffer
        LimitedStreams
        LockedStream
        MethodId
        MethodProps
        OffsetStream
        OutBuffer
        ProgressUtils
        PropId
        StreamBinder
        StreamObjects
        StreamUtils
        UniqBlocks
        VirtThread
    )
    seven_zip_sources(
        CPP/7zip/Archive/Common
        cpp
        CoderMixer2
        HandlerOut
        InStreamWithCRC
        ItemNameUtils
        MultiStream
        OutStreamWithCRC
        OutStreamWithSha1
        ParseProperties
    )
    seven_zip_sources(CPP/7zip/Archive cpp ArjHandler XarHandler)
    seven_zip_sources(
        CPP/7zip/Archive/Cab
        cpp
        CabBlockInStream
        CabHandler
        CabHeader
        CabIn
        CabRegister
    )
    seven_zip_sources(
        CPP/7zip/Archive/7z
        cpp
        7zCompressionMode
        7zDecode
        7zEncode
        7zExtract
        7zFolderInStream
        7zHandler
        7zHandlerOut
        7zHeader
        7zIn
        7zOut
        7zProperties
        7zSpecStream
        7zUpdate
    )
    seven_zip_sources(
        CPP/7zip/Compress
        cpp
        Bcj2Coder
        Bcj2Register
        BcjCoder
        BcjRegister
        BitlDecoder
        BranchMisc
        BranchRegister
        ByteSwap
        BZip2Crc
        BZip2Decoder
        BZip2Encoder
        BZip2Register
        CopyCoder
        CopyRegister
        Deflate64Register
        DeflateDecoder
        DeflateEncoder
        DeflateRegister
        DeltaFilter
        Lzma2Decoder
        Lzma2Encoder
        Lzma2Register
        LzmaDecoder
        LzmaEncoder
        LzmaRegister
        LzhDecoder
        LzOutWindow
        LzxDecoder
        PpmdDecoder
        PpmdEncoder
        PpmdRegister
        QuantumDecoder
        ZlibDecoder
        ZstdDecoder
    )
    seven_zip_sources(
        CPP/7zip/Crypto
        cpp
        7zAes
        7zAesRegister
        MyAes
        MyAesReg
        RandGen
    )

    # These sources enable NEON, crypto, or CRC instructions for single functions with target attributes or pragmas.
    # GCC (9.4, at least) loses those settings for 32-bit ARM when it compiles them again at link time, which fails the
    # build, so they are compiled without link-time optimization there.
    if(CMAKE_C_COMPILER_ID STREQUAL "GNU" AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(arm|ARM)" AND CMAKE_SIZEOF_VOID_P EQUAL 4)
        set(no_lto_sources 7zCrc AesOpt Sha1Opt Sha256Opt)
        list(TRANSFORM no_lto_sources PREPEND "${source}/C/")
        list(TRANSFORM no_lto_sources APPEND ".c")
        set_source_files_properties(${no_lto_sources} PROPERTIES COMPILE_OPTIONS -fno-lto)
    endif()

    find_package(Threads REQUIRED)
    target_link_libraries(frit_seven_zip PUBLIC Threads::Threads)
    target_include_directories(frit_seven_zip SYSTEM PUBLIC "${source}/CPP")
    set_target_properties(
        frit_seven_zip
        PROPERTIES POSITION_INDEPENDENT_CODE ON C_VISIBILITY_PRESET hidden CXX_VISIBILITY_PRESET hidden
    )
endfunction()
