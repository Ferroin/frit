# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: CC0-1.0

#[=======================================================================[.rst:
FritNativeCheckGenerated
------------------------

A check of the C source that Cython generated for an extension module, run
in script mode by ``frit_native_add_module()`` right after Cython::

  cmake -DSOURCE=<generated C source> -P FritNativeCheckGenerated.cmake

An extension module is loaded only once per process, so its C globals are
shared by every interpreter that imports it. Cython keeps some Python
objects in such globals even when the state of the module is kept per
module object, most notably the builtins that the module calls by name,
which every import then replaces with those of the importing interpreter.
The check fails, and removes the source so that it is generated again, if
the source declares any Python object at file scope with static storage,
other than the module object that Cython only declares when the state of the
module is not kept per module object.
#]=======================================================================]

if(NOT DEFINED SOURCE)
    message(FATAL_ERROR "SOURCE must name the generated C source to check.")
endif()

file(STRINGS "${SOURCE}" declarations REGEX "^static (PyObject|PyTypeObject) *\\*[A-Za-z0-9_]+( = NULL)?;$")
list(FILTER declarations EXCLUDE REGEX "^static PyObject \\*__pyx_m = NULL;$")

if(declarations)
    file(REMOVE "${SOURCE}")
    set(found "")
    foreach(declaration IN LISTS declarations)
        string(REGEX REPLACE ";$" "" declaration "${declaration}")
        string(APPEND found "\n  ${declaration}")
    endforeach()
    message(
        FATAL_ERROR
        "${SOURCE} keeps Python objects in C globals, which are shared by every interpreter of the process:${found}\n"
        "Cython does so for builtins that the module calls by name; reach them through a module, such as io.open, or "
        "through a C expression instead. See native/AGENTS.md."
    )
endif()
