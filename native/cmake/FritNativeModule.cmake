# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

#[=======================================================================[.rst:
FritNativeModule
----------------

The build of a Cython extension module, shared by all ``frit.native``
packages.

.. command:: frit_native_add_module

  .. code-block:: cmake

    frit_native_add_module(<target> PACKAGE <package> [INSTALL_PACKAGE <package>] [SOURCES <source>...])

  Add ``<target>``, an extension module compiled from ``<target>.pyx`` in
  the source directory of the Python package ``<package>``, which is
  located relative to the calling project using its dotted name. The module
  is installed into that package. Use INSTALL_PACKAGE to select a different
  install location when Cython cannot parse the installed package name.

  Handwritten C sources of the module are listed after ``SOURCES``, relative
  to the source directory of the package. They are compiled as C11 with a
  stricter set of warnings than the generated module, and can include the
  headers next to them and those under ``native/include/``. The module is
  then also linked against the threads library of the platform.

  When scikit-build-core builds a wheel against the stable ABI, as selected
  by ``wheel.py-api``, the module is built against CPython's Limited API for
  that version (``abi3``). Otherwise, as for free-threaded builds, which
  Cython cannot yet build Limited API modules for, the module is built for
  the version of CPython running the build. Only its initialization function
  is exported, so that libraries linked statically into it cannot clash
  with other copies of them in the process. Its Python state is kept per
  module object, so that it can declare support for subinterpreters with
  the ``subinterpreters_compatible`` Cython directive.

  The generated C source is checked with ``FritNativeCheckGenerated``, and
  the build fails if Cython kept Python objects of the module in C globals,
  which would be shared by every interpreter of the process.

  The caller links whatever the module needs to ``<target>``.

Including this module also configures the optimization of everything the
calling project builds afterwards, including vendored code added with
``add_subdirectory()``: the build type defaults to ``Release``, which
optimizes with ``-O3`` on GCC and Clang (``/O2`` on MSVC, which has no
higher level), and link-time optimization is enabled when the toolchain
supports it, also for vendored projects that declare compatibility with
CMake versions older than its support.

``FRIT_NATIVE_WERROR``
  When enabled, warnings from Cython and from the C compiler for the
  generated module and the handwritten sources are treated as errors.

``FRIT_NATIVE_HANDWRITTEN_OPTIONS``
  The compiler options for handwritten C, including those that treat
  warnings as errors when ``FRIT_NATIVE_WERROR`` is enabled, for use by
  libraries of handwritten C shared by several modules.
#]=======================================================================]

include_guard(GLOBAL)

# Optimized builds for every target defined after this point.
get_property(_FRIT_NATIVE_MULTI_CONFIG GLOBAL PROPERTY GENERATOR_IS_MULTI_CONFIG)
if(NOT _FRIT_NATIVE_MULTI_CONFIG AND NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "The build type." FORCE)
endif()

if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    set(CMAKE_C_FLAGS_RELEASE "-O3 -DNDEBUG")
endif()

include(CheckIPOSupported)
check_ipo_supported(RESULT _FRIT_NATIVE_IPO_SUPPORTED OUTPUT _FRIT_NATIVE_IPO_OUTPUT LANGUAGES C)
if(_FRIT_NATIVE_IPO_SUPPORTED)
    set(CMAKE_INTERPROCEDURAL_OPTIMIZATION ON)
    # Vendored projects that declare compatibility with older CMake versions would otherwise ignore the setting above.
    set(CMAKE_POLICY_DEFAULT_CMP0069 NEW)
else()
    message(WARNING "Link-time optimization is not supported by the toolchain: ${_FRIT_NATIVE_IPO_OUTPUT}")
endif()

option(FRIT_NATIVE_WERROR "Treat Cython and C compiler warnings in the bindings as errors." OFF)

# scikit-build-core names the component of the stable ABI when wheel.py-api selects it, and its version.
find_package(Python REQUIRED COMPONENTS Interpreter Development.Module ${SKBUILD_SABI_COMPONENT})

# The check of the generated C source of every module.
set(_FRIT_NATIVE_CHECK_GENERATED "${CMAKE_CURRENT_LIST_DIR}/FritNativeCheckGenerated.cmake")

# The headers shared by the handwritten C sources of all modules.
set(_FRIT_NATIVE_INCLUDE_DIR "${CMAKE_CURRENT_LIST_DIR}/../include")

# Warnings are set per source file, as the generated module and the
# handwritten sources are held to different warning sets.
if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
    # Stricter warning sets are not usable for the generated module, as its code is outside of our control.
    set(_FRIT_NATIVE_GENERATED_OPTIONS -Wall)
    set(FRIT_NATIVE_HANDWRITTEN_OPTIONS
        -std=c11
        -Wall
        -Wextra
        -Wpedantic
        -Wconversion
        -Wsign-conversion
        -Wshadow
        -Wstrict-prototypes
        -Wmissing-prototypes
        -Wundef
        -Wcast-qual
        -Wwrite-strings
    )
    set(_FRIT_NATIVE_WERROR_OPTION -Werror)
elseif(MSVC)
    set(_FRIT_NATIVE_GENERATED_OPTIONS /W3)
    set(FRIT_NATIVE_HANDWRITTEN_OPTIONS /std:c11 /W4)
    set(_FRIT_NATIVE_WERROR_OPTION /WX)
endif()

if(FRIT_NATIVE_WERROR)
    list(APPEND FRIT_NATIVE_HANDWRITTEN_OPTIONS ${_FRIT_NATIVE_WERROR_OPTION})
endif()

function(frit_native_add_module target)
    cmake_parse_arguments(PARSE_ARGV 1 arg "" "PACKAGE;INSTALL_PACKAGE" "SOURCES")

    string(REPLACE "." "/" package_path "${arg_PACKAGE}")
    set(package_dir "${CMAKE_CURRENT_SOURCE_DIR}/${package_path}")
    set(source "${package_dir}/${target}.pyx")
    set(output "${CMAKE_CURRENT_BINARY_DIR}/${target}.c")
    set(flags -3 --module-name "${arg_PACKAGE}.${target}")

    if(FRIT_NATIVE_WERROR)
        list(APPEND flags --warning-errors --warning-extra)
    endif()

    add_custom_command(
        OUTPUT "${output}"
        COMMAND Python::Interpreter -m cython ${flags} --depfile -o "${output}" "${source}"
        COMMAND "${CMAKE_COMMAND}" "-DSOURCE=${output}" -P "${_FRIT_NATIVE_CHECK_GENERATED}"
        DEPENDS "${source}" "${_FRIT_NATIVE_CHECK_GENERATED}"
        DEPFILE "${output}.dep"
        COMMENT "Generating C source for ${arg_PACKAGE}.${target}"
        VERBATIM
    )

    if(SKBUILD_SABI_COMPONENT)
        python_add_library(${target} MODULE USE_SABI ${SKBUILD_SABI_VERSION} WITH_SOABI "${output}")
    else()
        python_add_library(${target} MODULE WITH_SOABI "${output}")
    endif()
    # Cython only declares the subinterpreter support of a module when its state is kept per module object. Outside of
    # the Limited API, Cython also defines extension types statically by default, which shares them between every
    # interpreter of the process, so they are created from type specs for each module object instead.
    target_compile_definitions(${target} PRIVATE CYTHON_USE_MODULE_STATE=1 CYTHON_USE_TYPE_SPECS=1)

    if(FRIT_NATIVE_WERROR)
        target_compile_options(${target} PRIVATE ${_FRIT_NATIVE_WERROR_OPTION})
    endif()

    set_source_files_properties("${output}" PROPERTIES COMPILE_OPTIONS "${_FRIT_NATIVE_GENERATED_OPTIONS}")

    if(arg_SOURCES)
        list(TRANSFORM arg_SOURCES PREPEND "${package_dir}/")
        target_sources(${target} PRIVATE ${arg_SOURCES})
        target_include_directories(${target} PRIVATE "${package_dir}" "${_FRIT_NATIVE_INCLUDE_DIR}")
        set_source_files_properties(${arg_SOURCES} PROPERTIES COMPILE_OPTIONS "${FRIT_NATIVE_HANDWRITTEN_OPTIONS}")

        find_package(Threads REQUIRED)
        target_link_libraries(${target} PRIVATE Threads::Threads)
    endif()

    if(APPLE)
        target_link_options(${target} PRIVATE "LINKER:-exported_symbol,_PyInit_${target}")
    elseif(UNIX)
        target_link_options(${target} PRIVATE LINKER:--exclude-libs,ALL)
    endif()

    if(arg_INSTALL_PACKAGE)
        string(REPLACE "." "/" package_path "${arg_INSTALL_PACKAGE}")
    endif()
    install(TARGETS ${target} LIBRARY DESTINATION "${package_path}")
endfunction()
