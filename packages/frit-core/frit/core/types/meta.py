# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Base class for adding metainformation to an object.

   This is used for three purposes in frit:

   1. Creation of classes that provide structured descriptive information
      about the class itself for user consumption.
   2. Creation of ‘template’ classes that allow subclasses to be
      created by simply defining the metadata.
   3. Creation of combined classes that fit both of these criteria.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections.abc',
    'dataclasses',
    'frit.core.types.info',
    'typing',
)

from collections.abc import Sized
from dataclasses import MISSING, dataclass, fields
from typing import TYPE_CHECKING

from .info import InfoDict, ObjectInfo

if TYPE_CHECKING:
    from typing import Any, ClassVar, Final, Self


@dataclass(kw_only=True, frozen=True, slots=True)
class _BaseMetaInfo(ObjectInfo):
    '''Base class for class metainformation.'''
    name: str

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.name,
        }


class MetaBase:
    '''Base class for classes that add metainformation.'''
    __slots__ = ()
    META: ClassVar[_BaseMetaInfo]

    @classmethod
    def __init_subclass__(
        cls: type[MetaBase],
        /, *,
        base: bool = True,
        meta: type[_BaseMetaInfo],
        name: str | None = None,
        **kwargs: Any,
    ) -> None:
        if not base:
            if name is None:
                raise ValueError(f'name must be defined for class {cls.__name__}')

            for arg in [
                x.name for x in fields(meta) if x.default == MISSING and x.default_factory == MISSING and x.name != 'name'
            ]:
                if kwargs[arg] is None:
                    raise ValueError(f'{arg} must be defined for class {cls.__name__}')

                if isinstance(kwargs[arg], Sized) and len(kwargs[arg]) == 0:
                    raise ValueError(f'{arg} must be defined for class {cls.__name__}')

            cls.META = meta(
                name=name,
                **kwargs,
            )
