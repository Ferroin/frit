# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

#[=======================================================================[.rst:
FritNativeDependencies
----------------------

Static builds of the third-party libraries vendored under ``native/vendor``,
shared by the build systems of all ``frit.native`` packages.

.. command:: frit_native_require

  .. code-block:: cmake

    frit_native_require(<name>...)

  Build each named library and make it available to the calling project.
  The supported names are ``zlib``, ``bzip2``, ``xz`` and ``zstd``.

  Each compression library is configured, built, and installed into a private prefix
  under the build directory while the calling project is being configured.
  The libraries therefore exist by the time the configuration checks of
  other third-party code run, which lets such code detect them exactly as
  it would detect copies provided by the system.

  For each compression library, this provides:

  ``FritNative::<name>``
    An imported static library target, for direct use by the caller.

  The cache variables used by the corresponding CMake find module
    These are forced to point at the vendored build, so that calls to
    ``find_package()`` made by other third-party code, such as the build
    system of libarchive, cannot pick up a copy from the system.

  ``FRIT_NATIVE_<NAME>_LICENSE_FILES``
    The license files of the library that apply to the code linked in.

  The compression libraries are built without worker threads, with the
  optimization settings that ``FritNativeModule`` applies to the modules.
#]=======================================================================]

include_guard(GLOBAL)

# The optimization settings of the libraries are taken from the build of the modules.
include("${CMAKE_CURRENT_LIST_DIR}/FritNativeModule.cmake")

cmake_path(SET FRIT_NATIVE_DIR NORMALIZE "${CMAKE_CURRENT_LIST_DIR}/..")
set(FRIT_NATIVE_VENDOR_DIR "${FRIT_NATIVE_DIR}/vendor")
set(FRIT_NATIVE_PREFIX "${CMAKE_BINARY_DIR}/frit-native/prefix")

# Settings that describe the target platform and toolchain, which every
# library MUST be built with for its objects to be linkable into the caller.
set(_FRIT_NATIVE_FORWARDED_VARIABLES
    CMAKE_C_COMPILER
    CMAKE_C_COMPILER_TARGET
    CMAKE_C_FLAGS
    CMAKE_C_FLAGS_RELEASE
    CMAKE_GENERATOR_PLATFORM
    CMAKE_GENERATOR_TOOLSET
    CMAKE_INTERPROCEDURAL_OPTIMIZATION
    CMAKE_MAKE_PROGRAM
    CMAKE_MSVC_RUNTIME_LIBRARY
    CMAKE_OSX_ARCHITECTURES
    CMAKE_OSX_DEPLOYMENT_TARGET
    CMAKE_OSX_SYSROOT
    CMAKE_POLICY_DEFAULT_CMP0069
    CMAKE_SYSROOT
    CMAKE_TOOLCHAIN_FILE
)

# Configure, build, and install one library into the private prefix.
function(_frit_native_build name source_dir)
    if(NOT EXISTS "${source_dir}/CMakeLists.txt")
        message(FATAL_ERROR "The sources for ${name} are missing from ${source_dir}. Run `git submodule update --init --recursive` and try again.")
    endif()

    set(build_dir "${CMAKE_BINARY_DIR}/frit-native/build/${name}")
    set(arguments
        -S
        "${source_dir}"
        -B
        "${build_dir}"
        -G
        "${CMAKE_GENERATOR}"
        --no-warn-unused-cli
        "-DCMAKE_INSTALL_PREFIX=${FRIT_NATIVE_PREFIX}"
        # Each library gets a directory of its own, as CMake caches the contents of directories it has searched for the
        # duration of the configuration, and may not notice a library installed into one later within the same second.
        -DCMAKE_INSTALL_LIBDIR=lib/${name}
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_POSITION_INDEPENDENT_CODE=ON
        -DBUILD_SHARED_LIBS=OFF
    )

    foreach(variable IN LISTS _FRIT_NATIVE_FORWARDED_VARIABLES)
        if(DEFINED ${variable} AND NOT "${${variable}}" STREQUAL "")
            # Lists, such as multiple macOS architectures, MUST survive being passed as a single argument.
            string(REPLACE ";" "\;" value "${${variable}}")
            list(APPEND arguments "-D${variable}=${value}")
        endif()
    endforeach()

    if(CMAKE_CROSSCOMPILING)
        list(APPEND arguments "-DCMAKE_SYSTEM_NAME=${CMAKE_SYSTEM_NAME}" "-DCMAKE_SYSTEM_PROCESSOR=${CMAKE_SYSTEM_PROCESSOR}")
    endif()

    message(STATUS "Building vendored ${name}")
    execute_process(COMMAND "${CMAKE_COMMAND}" ${arguments} ${ARGN} OUTPUT_QUIET COMMAND_ERROR_IS_FATAL ANY)
    execute_process(
        COMMAND "${CMAKE_COMMAND}" --build "${build_dir}" --config Release --target install --parallel
        OUTPUT_QUIET
        COMMAND_ERROR_IS_FATAL ANY
    )
endfunction()

# Locate an installed library, define its imported target, and point the given find module cache variables at it.
function(_frit_native_import name)
    cmake_parse_arguments(PARSE_ARGV 1 arg "" "INCLUDE_VARIABLE;LIBRARY_VARIABLE" "NAMES;LICENSE_FILES;DEFINITIONS")

    find_library(
        FRIT_NATIVE_${name}_LIBRARY
        NAMES ${arg_NAMES}
        PATHS "${FRIT_NATIVE_PREFIX}/lib/${name}"
        NO_DEFAULT_PATH
        NO_CMAKE_FIND_ROOT_PATH
        REQUIRED
    )

    add_library(FritNative::${name} STATIC IMPORTED GLOBAL)
    set_target_properties(
        FritNative::${name}
        PROPERTIES
            IMPORTED_LOCATION "${FRIT_NATIVE_${name}_LIBRARY}"
            INTERFACE_INCLUDE_DIRECTORIES "${FRIT_NATIVE_PREFIX}/include"
            INTERFACE_COMPILE_DEFINITIONS "${arg_DEFINITIONS}"
    )

    set(${arg_INCLUDE_VARIABLE} "${FRIT_NATIVE_PREFIX}/include" CACHE PATH "Vendored ${name} headers" FORCE)
    set(${arg_LIBRARY_VARIABLE} "${FRIT_NATIVE_${name}_LIBRARY}" CACHE FILEPATH "Vendored ${name} library" FORCE)

    string(TOUPPER "${name}" upper)
    list(TRANSFORM arg_LICENSE_FILES PREPEND "${FRIT_NATIVE_VENDOR_DIR}/${name}/")
    set(FRIT_NATIVE_${upper}_LICENSE_FILES "${arg_LICENSE_FILES}" CACHE INTERNAL "License files of the vendored ${name}")
endfunction()

function(_frit_native_provide_zlib)
    _frit_native_build(zlib "${FRIT_NATIVE_VENDOR_DIR}/zlib" -DZLIB_BUILD_SHARED=OFF -DZLIB_BUILD_STATIC=ON -DZLIB_BUILD_TESTING=OFF)
    _frit_native_import(zlib NAMES z zs libz libzs INCLUDE_VARIABLE ZLIB_INCLUDE_DIR LIBRARY_VARIABLE ZLIB_LIBRARY LICENSE_FILES LICENSE)
endfunction()

function(_frit_native_provide_bzip2)
    # bzip2 has no CMake build of its own, so one is provided alongside this module.
    _frit_native_build(bzip2 "${FRIT_NATIVE_DIR}/cmake/bzip2" "-DBZIP2_SOURCE_DIR=${FRIT_NATIVE_VENDOR_DIR}/bzip2")
    _frit_native_import(bzip2 NAMES bz2 INCLUDE_VARIABLE BZIP2_INCLUDE_DIR LIBRARY_VARIABLE BZIP2_LIBRARY_RELEASE LICENSE_FILES LICENSE)
endfunction()

function(_frit_native_provide_xz)
    _frit_native_build(
        xz
        "${FRIT_NATIVE_VENDOR_DIR}/xz"
        -DXZ_THREADS=no
        -DXZ_NLS=OFF
        -DXZ_DOC=OFF
        -DXZ_SANDBOX=no
        -DXZ_TOOL_LZMADEC=OFF
        -DXZ_TOOL_LZMAINFO=OFF
        -DXZ_TOOL_SCRIPTS=OFF
        -DXZ_TOOL_XZ=OFF
        -DXZ_TOOL_XZDEC=OFF
    )
    _frit_native_import(
        xz
        NAMES lzma liblzma
        INCLUDE_VARIABLE LIBLZMA_INCLUDE_DIR
        LIBRARY_VARIABLE LIBLZMA_LIBRARY_RELEASE
        LICENSE_FILES COPYING COPYING.0BSD
        DEFINITIONS LZMA_API_STATIC
    )
endfunction()

function(_frit_native_provide_zstd)
    _frit_native_build(
        zstd
        "${FRIT_NATIVE_VENDOR_DIR}/zstd/build/cmake"
        -DZSTD_BUILD_CONTRIB=OFF
        -DZSTD_BUILD_PROGRAMS=OFF
        -DZSTD_BUILD_SHARED=OFF
        -DZSTD_BUILD_STATIC=ON
        -DZSTD_BUILD_TESTS=OFF
        -DZSTD_LEGACY_SUPPORT=OFF
        -DZSTD_MULTITHREAD_SUPPORT=OFF
    )
    _frit_native_import(zstd NAMES zstd zstd_static INCLUDE_VARIABLE ZSTD_INCLUDE_DIR LIBRARY_VARIABLE ZSTD_LIBRARY LICENSE_FILES LICENSE)
    # For code that locates zstd through its CMake package configuration instead of a find module.
    set(zstd_DIR "${FRIT_NATIVE_PREFIX}/lib/zstd/cmake/zstd" CACHE PATH "Vendored zstd package configuration" FORCE)
endfunction()

function(frit_native_require)
    foreach(name IN LISTS ARGN)
        if(NOT COMMAND _frit_native_provide_${name})
            message(FATAL_ERROR "Unknown vendored library: ${name}")
        endif()

        if(NOT TARGET FritNative::${name})
            cmake_language(CALL _frit_native_provide_${name})
        endif()
    endforeach()
endfunction()
