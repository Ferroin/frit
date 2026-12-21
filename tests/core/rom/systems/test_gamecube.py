# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the shared GameCube disc identification.'''

import pytest

from frit.core.rom.systems.gamecube import libretro_serial


@pytest.mark.parametrize(('code', 'source', 'expected'), [
    ('GALE', 'Game (USA).iso', 'DL-DOL-GALE-USA'),
    ('GALP', 'Game (Europe) (Disc 2).iso', 'DL-DOL-GALP-1-EUR'),
    ('GALX', 'x.iso', 'DL-DOL-GALX-EUR'),
    ('GALY', 'x.iso', 'DL-DOL-GALY-FAH'),
    ('GALD', 'x.iso', 'DL-DOL-GALD-NOE'),
    ('GALS', 'x.iso', 'DL-DOL-GALS-ESP'),
    ('GALF', 'x.iso', 'DL-DOL-GALF-FRA'),
    ('GALI', 'x.iso', 'DL-DOL-GALI-ITA'),
    ('GALH', 'x.iso', 'DL-DOL-GALH-HOL'),
    ('GALK', 'x.iso', None),
    (' ALE', 'x.iso', None),
    ('\0ALE', 'x.iso', None),
    ('GA\0E', 'x.iso', None),
])
def test_libretro_serial(code: str, source: str, expected: str | None) -> None:
    assert libretro_serial(code, source) == expected
