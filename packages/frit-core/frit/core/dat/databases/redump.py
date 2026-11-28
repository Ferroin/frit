# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for Redump disc DATs.'''

from ._logiqx import DATPackConfig, LogiqxDatabasePlugin


class RedumpDatabasePlugin(
    LogiqxDatabasePlugin,
    name='Redump database',
    config=DATPackConfig,
    db_id='redump',
    description='The Redump optical disc database',
    dat_format='logiqx',
    homepage='http://redump.org/',
):
    '''Manage Redump DATs discovered locally or fetched from a configured ZIP URL.'''
    __slots__ = ()
