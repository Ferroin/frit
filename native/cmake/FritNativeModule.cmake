# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

#[=======================================================================[.rst:
FritNativeModule
----------------

The build of a Cython extension module, shared by all ``frit.native``
packages.

.. command:: frit_native_add_module

  .. code-block:: cmake

    frit_native_add_module(<target> PACKAGE <package>)

  Add ``<target>``, an extension module compiled from ``<target>.pyx`` in
  the source directory of the Python package ``<package>``, which is
  located relative to the calling project using its dotted name. The module
  is installed into that package.

  The module is built against CPython's Limited API for
  ``FRIT_NATIVE_SABI_VERSION``, with a file name that every supported
  version recognizes for the stable ABI. Only its initialization function
  is exported, so that libraries linked statically into it cannot clash
  with other copies of them in the process. Its Python state is kept per
  module object, so that it can declare support for subinterpreters with
  the ``subinterpreters_compatible`` Cython directive.

  The caller links whatever the module needs to ``<target>``.

``FRIT_NATIVE_WERROR``
  When enabled, warnings from Cython and from the C compiler for the
  generated module are treated as errors.
#]=======================================================================]

include_guard(GLOBAL)

# The stable ABI version, which is the oldest supported Python version.
# This MUST match `wheel.py-api` in the pyproject.toml of every package.
set(FRIT_NATIVE_SABI_VERSION 3.15)

option(FRIT_NATIVE_WERROR "Treat Cython and C compiler warnings in the bindings as errors." OFF)

find_package(Python REQUIRED COMPONENTS Interpreter Development.SABIModule)

function(frit_native_add_module target)
    cmake_parse_arguments(PARSE_ARGV 1 arg "" "PACKAGE" "")

    string(REPLACE "." "/" package_path "${arg_PACKAGE}")
    set(source "${CMAKE_CURRENT_SOURCE_DIR}/${package_path}/${target}.pyx")
    set(output "${CMAKE_CURRENT_BINARY_DIR}/${target}.c")
    set(flags -3 --module-name "${arg_PACKAGE}.${target}")

    if(FRIT_NATIVE_WERROR)
        list(APPEND flags --warning-errors --warning-extra)
    endif()

    add_custom_command(
        OUTPUT "${output}"
        COMMAND Python::Interpreter -m cython ${flags} --depfile -o "${output}" "${source}"
        DEPENDS "${source}"
        DEPFILE "${output}.dep"
        COMMENT "Generating C source for ${arg_PACKAGE}.${target}"
        VERBATIM
    )

    python_add_library(${target} MODULE USE_SABI ${FRIT_NATIVE_SABI_VERSION} "${output}")
    # Cython only declares the subinterpreter support of a module when its state is kept per module object.
    target_compile_definitions(${target} PRIVATE CYTHON_LIMITED_API=1 CYTHON_USE_MODULE_STATE=1)

    # The suffix CMake derives from the interpreter running the build is not
    # necessarily one that older supported versions recognize, so the suffix
    # every version accepts for the stable ABI is set explicitly. Windows uses
    # the plain extension module suffix, which is the default.
    if(NOT WIN32)
        set_target_properties(${target} PROPERTIES SUFFIX ".abi3.so")
    endif()

    if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
        # Stricter warning sets are not usable, as the generated code is outside of our control.
        target_compile_options(${target} PRIVATE -Wall)

        if(FRIT_NATIVE_WERROR)
            target_compile_options(${target} PRIVATE -Werror)
        endif()
    elseif(MSVC)
        target_compile_options(${target} PRIVATE /W3)

        if(FRIT_NATIVE_WERROR)
            target_compile_options(${target} PRIVATE /WX)
        endif()
    endif()

    if(APPLE)
        target_link_options(${target} PRIVATE "LINKER:-exported_symbol,_PyInit_${target}")
    elseif(UNIX)
        target_link_options(${target} PRIVATE LINKER:--exclude-libs,ALL)
    endif()

    install(TARGETS ${target} LIBRARY DESTINATION "${package_path}")
endfunction()
