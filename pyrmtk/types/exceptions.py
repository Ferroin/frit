# Copyright (c) 2023 Austin S. Hemmelgarn
# SPDX-License-Identifier: MITNFA

'''Exception types for pyrmtk.'''

from __future__ import annotations


class PyRMTKException(Exception):
    '''Base exception type for all exceptions raised by pyrmtk code.'''


class InvalidPath(PyRMTKException):
    '''Raised when trying to open an invalid path.'''


class SoftPatchFailed(PyRMTKException):
    '''Raised when softpatching a file failed.'''
