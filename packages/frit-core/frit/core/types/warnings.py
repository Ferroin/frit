# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Warning types for frit.

   Warnings report problems that can be fixed by changing Python code, such
   as a broken plugin or incorrect use of the API. Problems with the
   environment, configuration files, or user data are logged instead.'''


class FRITWarning(UserWarning):
    '''Base warning type for all warnings emitted by frit code.

       This MUST NOT be emitted directly. Use a more specific subclass
       instead, so that callers can filter warnings by their cause.'''
    __slots__ = ()


class PluginWarning(FRITWarning):
    '''Emitted for problems in the code of a plugin or plugin module, or in how it is advertised.'''
    __slots__ = ()


class APIWarning(FRITWarning):
    '''Emitted for incorrect use of the API of frit that can be fixed in the calling code.'''
    __slots__ = ()
