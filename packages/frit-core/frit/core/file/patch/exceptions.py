# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base exceptions for all patch types.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.exceptions',
    'typing',
)

from typing import TYPE_CHECKING

from ...types.exceptions import FRITException

if TYPE_CHECKING:
    from typing import Final


class PatchError(FRITException):
    '''Raised when there is an error loading or applying a patch.'''
    __slots__ = ()


class InvalidPatch(PatchError):
    '''Raised when a patch file is invalid.'''
    __slots__ = ()


class InvalidSource(PatchError):
    '''Raised when trying to apply a patch to a non-matching source.

       Well designed binary patch formats encode information about the
       expected source file the patch is supposed to be applied to so
       that it doesn’t get applied to the wrong file. This exception
       is raised to indicate that the source file does not match this
       information.'''
    __slots__ = ()


class InvalidTarget(PatchError):
    '''Raised during patch generation when a patch cannot be constructed due to issues with the target file.'''
    __slots__ = ()


class ApplyFailed(PatchError):
    '''Raised when applying a patch fails in some way.

       This usually means that the output size or checksum encoded in
       the patch did not match the actual output of the patch, which
       in turn typically means you have a malformed patch (though it
       might also mean that you applied the patch to the wrong source
       file and this was not caught earlier due to a checksum collision).'''
    __slots__ = ()
