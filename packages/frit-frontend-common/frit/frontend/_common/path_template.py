# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Templates for the folders that games are written to, shared by the frontends.

   A template has folders separated by `/`, which may contain tokens such
   as `{region}`. The tokens have the names and meaning of those of igir
   5.8.1. A game can have several values for some tokens, and is then written
   to several folders. This module only expands templates, and does not know
   which names the target can store.'''

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING
lazy import re

lazy from itertools import product
lazy from pathlib import PureWindowsPath

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Final, Self

UNKNOWN: Final = 'Unknown'
'''The name that stands for a token without a value.'''


@unique
class PathToken(StrEnum):
    '''The tokens that a template can contain, without their braces.'''
    DAT_FILE_NAME = 'datFileName'
    DAT_NAME = 'datName'
    DAT_DESCRIPTION = 'datDescription'
    DAT_VERSION = 'datVersion'
    DAT_DATE = 'datDate'
    REGION = 'region'
    LANGUAGE = 'language'
    TYPE = 'type'
    CATEGORY = 'category'
    INPUT_DIRNAME = 'inputDirname'
    OUTPUT_BASENAME = 'outputBasename'
    OUTPUT_NAME = 'outputName'
    OUTPUT_EXT = 'outputExt'

    @property
    def placeholder(self: Self) -> str:
        '''The token as it is written in a template.'''
        return f'{{{self.value}}}'


DAT_TOKENS: Final = frozenset({
    PathToken.DAT_FILE_NAME, PathToken.DAT_DESCRIPTION, PathToken.DAT_VERSION, PathToken.DAT_DATE, PathToken.CATEGORY,
})
'''The tokens that only have values for the games of a DAT.'''

#: Only letters make a token, so any other braces are part of the names.
_TOKEN: Final = r'\{([a-zA-Z]+)\}'


@dataclass(frozen=True, slots=True)
class PathTemplate:
    '''A template that was checked by parse(), which holds its `text` without superfluous slashes.'''
    text: str

    @classmethod
    def parse(cls: type[Self], text: str, /) -> Self:
        '''Return the template for a text. Raises ValueError with a message for the user if it is not valid.'''
        if '\\' in text:
            raise ValueError(f'the folders in {text!r} have to be separated by /, not \\')

        if '\0' in text:
            raise ValueError(f'{text!r} contains a NUL character')

        parts = tuple(filter(None, text.split('/')))

        if not parts:
            raise ValueError(f'{text!r} does not name a folder')
        if text.startswith('/') or any(PureWindowsPath(part).drive for part in parts):
            raise ValueError(f'{text!r} has to be relative to the target')
        if not {'.', '..'}.isdisjoint(parts):
            raise ValueError(f'{text!r} contains the folder . or ..')

        known = {token.value for token in PathToken}

        if unknown := dict.fromkeys(name for name in re.findall(_TOKEN, text) if name not in known):
            raise ValueError(
                f'unknown token {", ".join(f"{{{name}}}" for name in unknown)}, the known ones are '
                f'{", ".join(token.placeholder for token in PathToken)}',
            )

        return cls('/'.join(parts))

    @property
    def tokens(self: Self) -> tuple[PathToken, ...]:
        '''The tokens in the template, each listed once.'''
        return tuple(dict.fromkeys(map(PathToken, re.findall(_TOKEN, self.text))))

    def expand(self: Self, values: Mapping[PathToken, Sequence[str]], /) -> tuple[tuple[str, ...], ...]:
        '''Return the folders for each combination of the values of the tokens, as names from the outermost to the innermost one.

           The combinations are in the order of the values, and those that
           give the same folders are only listed once. A token without a
           value, or with one that is blank, stands for UNKNOWN. A slash in a
           value is replaced with `-`. The exception for both is
           `INPUT_DIRNAME`, which may stand for several folders or for none.

           The names are not checked, and can be those of any file.'''
        tokens = self.tokens
        choices = [
            tuple(values.get(token, ())) or ('',) if token is PathToken.INPUT_DIRNAME
            else tuple(value.replace('/', '-') if value.strip() else UNKNOWN for value in values.get(token, ())) or (UNKNOWN,)
            for token in tokens
        ]
        folders: dict[tuple[str, ...], None] = {}

        for combination in product(*choices):
            chosen = dict(zip(tokens, combination, strict=True))
            # All tokens are replaced at once, as a value may look like a token.
            text = re.sub(_TOKEN, lambda match: chosen[PathToken(match[1])], self.text)
            folders[tuple(filter(None, text.split('/')))] = None

        return tuple(folders)


__all__: Final = (
    'DAT_TOKENS',
    'UNKNOWN',
    'PathTemplate',
    'PathToken',
)
