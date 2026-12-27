# Copyright (c) 2023-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exception types for frit.'''


class FRITException(Exception):
    '''Base exception type for all exceptions raised by frit code.

       This MUST NOT be raised directly. Every other exception type defined
       by frit outside of `frit.native` MUST be a subclass of this one, and
       MAY also derive from a built-in exception. The only exceptions to
       this are types that report that an operation was cancelled, and
       private types used only for control flow that do not represent
       errors.

       Instances MUST be picklable, so that they can cross process
       boundaries. Types whose `__init__()` does not take the same arguments
       as `Exception`, or which have additional attributes, MUST implement
       `__reduce__()` for this, with `self.__dict__ or None` as the state.'''
    __slots__ = ()


class InvalidPath(FRITException):
    '''Raised when trying to open an invalid path.'''
    __slots__ = ()


class SoftPatchFailed(FRITException):
    '''Raised when softpatching a file failed.'''
    __slots__ = ()
