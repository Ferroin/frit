# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Database plugin for TOSEC, TOSEC-ISO, and TOSEC-PIX DATs.'''

from ._logiqx import DATPackConfig, LogiqxDatabasePlugin


class TOSECDatabasePlugin(
    LogiqxDatabasePlugin,
    name='TOSEC database',
    config=DATPackConfig,
    db_id='tosec',
    description='The Old School Emulation Center database',
    dat_format='logiqx-xml',
    homepage='https://tosecdev.org/',
):
    '''Manage TOSEC DATs from the official DAT pack or from a local copy.'''
    __slots__ = ()

    DEFAULT_SOURCE_URL = 'https://tosecdev.org/downloads/category/59-2025-03-13?download=117%3Atosec-dat-pack-complete-4743-tosec-v2025-03-13'
