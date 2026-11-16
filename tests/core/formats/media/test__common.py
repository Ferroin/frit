# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for optical media validation and filesystem lookup helpers.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.media._common',
    'frit.core.rom.fs.iso9660',
    'frit.core.rom.optical',
    'io',
    'pytest',
    'tests.core.formats.media._builder',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.media._common import fs_file, require_single_mode1_data
from frit.core.rom.fs.iso9660 import ISO9660Image
from frit.core.rom.optical import OpticalMedia

from ._builder import build_iso9660

if TYPE_CHECKING:
    from typing import Final


def test_filesystem_lookup() -> None:
    image = ISO9660Image(BytesIO(build_iso9660({'DIR/FILE.BIN': b'contents'})))
    file = fs_file(image, ('dir', 'file.bin'), case_insensitive=True)
    assert file.read() == b'contents'
    assert fs_file(image, ('DIR', 'FILE.BIN')) is file
    assert file.tell() == 0
    with pytest.raises(ValueError, match='names a directory'):
        fs_file(image, ('DIR',))
    with pytest.raises(ValueError, match='Non-directory'):
        fs_file(image, ('DIR', 'FILE.BIN', 'child'))
    for insensitive in (False, True):
        with pytest.raises(KeyError):
            fs_file(image, ('missing',), case_insensitive=insensitive)


@pytest.mark.parametrize('size', (1, 0x800, 847_001_600))
def test_disc_capacity(size: int) -> None:
    from frit.core.rom.base import ROMFile
    from frit.core.rom.cue import CUETrack, CUETrackType
    from frit.core.rom.optical import DiscSource
    from frit.core.types.frozen import frozendict

    # Capacity checks inspect the declared track size without reading its payload.
    with BytesIO(b'') as file:
        track = CUETrack(file, start=0, size=size, number=1, track_type=CUETrackType.MODE1_2048)
        source = DiscSource(raw=ROMFile(file=file, name='disc', size=0), files=frozendict({'disc': file}),
                            tracks=(track,), separate_files=False, libretro_source='disc', lbas=(0,))
        if size == 0x800:
            assert require_single_mode1_data(source, max_media=OpticalMedia.CD).size == size
        else:
            with pytest.raises(ValueError, match='exceeds disc capacity or is empty'):
                require_single_mode1_data(source, max_media=OpticalMedia.CD)
