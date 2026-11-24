# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Availability of functionality provided by the optional native extensions.'''

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final


_NATIVE_FEATURES: Final = (
    ('libarchive', 'archive', 'Read LHA/LZH archives and use libarchive to read RAR and 7-Zip archives.'),
    ('libchdr', 'chd', 'Accelerate CHD reading and CD sector processing.'),
    ('dolphin', 'dolphin', 'Accelerate RVZ reading and writing, Wii partition processing, and Wii NFS decryption.'),
    ('zip', 'zip', 'Write deterministic TorrentZip and RVZSTD archives and compute canonical TorrentZip CRCs.'),
)


def native_features() -> dict[str, dict[str, bool | str]]:
    '''Report whether each native extension can be imported and describe the functionality it provides.'''
    features: dict[str, dict[str, bool | str]] = {}

    for feature, package, description in _NATIVE_FEATURES:
        try:
            # The public packages lazily import the compiled modules.
            import_module(f'frit.native.{package}._{package}')
        except ImportError:
            available = False
        else:
            available = True

        features[feature] = {'available': available, 'description': description}

    return features
