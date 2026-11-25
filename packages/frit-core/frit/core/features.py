# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Availability of functionality provided by the optional native extensions.'''

from importlib import import_module
from typing import TYPE_CHECKING, NotRequired, TypedDict

if TYPE_CHECKING:
    from typing import Final


class NativeFeature(TypedDict):
    '''The status of a native extension.

       acceleration is only present for available extensions that select
       implementations for the features of the processor at runtime. It maps
       each operation to the implementation selected for it, which is
       'generic' for the portable one that uses no hardware acceleration, and
       otherwise named after the processor feature it uses.'''

    available: bool
    description: str
    acceleration: NotRequired[dict[str, str]]


# The name of each feature, the package providing it, a description, and the function of the compiled module that reports
# the implementations it selected for the processor, if any.
_NATIVE_FEATURES: Final = (
    ('libarchive', 'archive', 'Read LHA/LZH archives and use libarchive to read RAR and 7-Zip archives.', None),
    ('libchdr', 'chd', 'Accelerate CHD reading and CD sector processing.', None),
    (
        'dolphin', 'dolphin', 'Accelerate RVZ reading and writing, Wii partition processing, and Wii NFS decryption.',
        'crypto_implementations',
    ),
    ('ecm', 'ecm', 'Accelerate reading ECM disc images.', None),
    ('zip', 'zip', 'Write deterministic TorrentZip and RVZSTD archives and compute canonical TorrentZip CRCs.', None),
)


def native_features() -> dict[str, NativeFeature]:
    '''Report whether each native extension can be imported, describe the functionality it provides, and report the
       hardware acceleration it uses.'''
    features: dict[str, NativeFeature] = {}

    for feature, package, description, acceleration in _NATIVE_FEATURES:
        try:
            # The public packages lazily import the compiled modules.
            module = import_module(f'frit.native.{package}._{package}')
        except ImportError:
            features[feature] = {'available': False, 'description': description}
            continue

        features[feature] = {'available': True, 'description': description}
        if acceleration is not None:
            features[feature]['acceleration'] = getattr(module, acceleration)()

    return features
