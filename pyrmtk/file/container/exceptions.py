# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exceptions for container handling code.'''

from __future__ import annotations

from ...types.exceptions import PyRMTKException


class ContainerException(PyRMTKException):
    '''Base class for container-specific exceptions.'''


class TooManyMembers(ContainerException):
    '''Raised when creating a container if too many members were specified.'''
