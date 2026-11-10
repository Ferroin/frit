#!/usr/bin/env python3

'''
Validate GitHub label configuration.

Copyright (C) 2023-2026 Austin S. Hemmelgarn

All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright
   notice, this list of conditions and the following disclaimer in the
   documentation and/or other materials provided with the distribution.
3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDER AND CONTRIBUTORS 'AS IS'
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
'''

__lazy_modules__: Final = (
    'collections.abc',
    'pathlib',
    'pydantic',
    'ruamel.yaml',
    'sys',
    'typing',
)

import sys

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import BaseModel, Discriminator, Field, Tag, TypeAdapter
from ruamel.yaml import YAML as Yaml, YAMLError

SCRIPT_PATH: Final = Path(__file__).resolve()
SCRIPT_DIR: Final = SCRIPT_PATH.parent
SRC_DIR: Final = SCRIPT_DIR.parent.parent

# Regex defining accepted label names.
# The limitations it describes are our own and are imposed for consistency.
LABEL_REGEX: Final = r'^([a-zA-Z0-9 ._/-])+$'

# Globs in the labeler config for files that do not need to exist.
OPTIONAL_GLOBS: Final = (
    '.gitmodules',
)

# Regex for matching six-digit hexadecimal strings.
COLOR_REGEX: Final = r'^[a-fA-F0-9]{6}$'

YAML: Final = Yaml(typ='safe')


class LabelEntry(BaseModel):
    __slots__ = ()
    name: Annotated[str, Field(pattern=LABEL_REGEX)]
    description: Annotated[str, Field(min_length=1, max_length=100)]
    color: Annotated[str, Field(pattern=COLOR_REGEX)]


LABEL_LIST_ADAPTER: Final[TypeAdapter[Sequence[LabelEntry]]] = TypeAdapter(Annotated[Sequence[LabelEntry], Field(min_length=1)])

RegexList = Annotated[Sequence[Annotated[str, Field(min_length=1)]], Field(min_length=1)]


class ChangedFiles1(BaseModel):
    __slots__ = ()
    any_glob_to_any_file: RegexList = Field(alias='any-glob-to-any-file')


class ChangedFiles2(BaseModel):
    __slots__ = ()
    any_glob_to_all_files: RegexList = Field(alias='any-glob-to-all-files')


class ChangedFiles3(BaseModel):
    __slots__ = ()
    all_globs_to_any_file: RegexList = Field(alias='all-globs-to-any-file')


class ChangedFiles4(BaseModel):
    __slots__ = ()
    all_globs_to_all_files: RegexList = Field(alias='all-globs-to-all-files')


def cf_disc(item: Any) -> str:
    match item:
        case {'any-glob-to-any-file': _}:
            return 'CF1'
        case {'any-glob-to-all-files': _}:
            return 'CF2'
        case {'all-globs-to-any-file': _}:
            return 'CF3'
        case {'all-globs-to-all-files': _}:
            return 'CF4'
        case _:
            raise ValueError


ChangedFiles = Annotated[
    Annotated[ChangedFiles1, Tag('CF1')] |
    Annotated[ChangedFiles2, Tag('CF2')] |
    Annotated[ChangedFiles3, Tag('CF3')] |
    Annotated[ChangedFiles4, Tag('CF4')],
    Discriminator(cf_disc)
]


class ChangedFilesEntry(BaseModel):
    __slots__ = ()
    changed_files: Annotated[Sequence[ChangedFiles], Field(min_length=1, max_length=1)] = Field(alias='changed-files')


class HeadBranchEntry(BaseModel):
    __slots__ = ()
    head_branches: RegexList = Field(alias='head-branches')


class BaseBranchEntry(BaseModel):
    __slots__ = ()
    base_branches: RegexList = Field(alias='base-branches')


def ll_disc(item: Any) -> str:
    match item:
        case {'changed-files': _}:
            return 'CF'
        case {'head-branches': _}:
            return 'HB'
        case {'base-branches': _}:
            return 'BB'
        case _:
            raise ValueError


LabelLimits = Annotated[
    Annotated[ChangedFilesEntry, Tag('CF')] |
    Annotated[HeadBranchEntry, Tag('HB')] |
    Annotated[BaseBranchEntry, Tag('BB')],
    Discriminator(ll_disc)
]


class LabelAnyLimits(BaseModel):
    __slots__ = ()
    any: Annotated[Sequence[LabelLimits], Field(min_length=1)]


class LabelAllLimits(BaseModel):
    __slots__ = ()
    all: Annotated[Sequence[LabelLimits], Field(min_length=1)]


def lal_disc(item: Any) -> str:
    match item:
        case {'any': _}:
            return 'any'
        case {'all': _}:
            return 'all'
        case _:
            raise ValueError


LabelLimitsEntry = Annotated[
    Annotated[LabelAnyLimits, Tag('any')] |
    Annotated[LabelAllLimits, Tag('all')],
    Discriminator(lal_disc)
]

LABELER_MAP_ADAPTER: Final[TypeAdapter[Mapping[str, Sequence[LabelLimitsEntry]]]] = TypeAdapter(
    Annotated[
        Mapping[
            Annotated[
                str,
                Field(pattern=LABEL_REGEX),
            ],
            Annotated[
                Sequence[LabelLimitsEntry],
                Field(min_length=1),
            ]
        ],
        Field(min_length=1),
    ]
)


def validate_labels_config(labels_config: Any) -> bool:
    '''Validate the labels config file.'''
    ret = True

    labels_config = LABEL_LIST_ADAPTER.validate_python(labels_config)

    seen_labels = set()

    for idx, item in enumerate(labels_config):
        if item.name in seen_labels:
            print(f'!!! Duplicate label name at index {idx} in labels config.')  # noqa: DB100
            ret = False

        seen_labels.add(item.name)

    if ret:
        print('>>> Labels config has valid syntax.')  # noqa: DB100

    return ret


def validate_labeler_config(labeler_config: Any) -> bool:
    '''Validate the labeler config file.'''
    if not isinstance(labeler_config, dict):
        print('!!! Top level of labeler configuration is not a mapping.')  # noqa: DB100

    ret = True

    labeler_config = LABELER_MAP_ADAPTER.validate_python(labeler_config)

    if ret:
        print('>>> Labeler config has valid syntax.')  # noqa: DB100

    return ret


def check_labeler_labels(labels: Collection[str], labeler_config: Mapping[str, Any]) -> bool:
    '''Confirm that all labels in the labeler config exist.'''
    missing_labeler_labels = {x for x in labeler_config.keys()
                              if x not in labels}

    if missing_labeler_labels:
        print('!!! Missing labels found in labeler config:' +  # noqa: DB100
              f'{str(missing_labeler_labels)}')
        return False

    print('>>> All labels in labeler config are defined in labels config.')  # noqa: DB100
    return True


def labeler_globs(item: Any) -> tuple[str, ...]:
    '''Collect every string nested under `changed-files` keys of a labeler config item.'''
    match item:
        case str():
            return (item,)
        case dict():
            return tuple(g for k, v in item.items() if k not in ('head-branches', 'base-branches') for g in labeler_globs(v))
        case list():
            return tuple(g for v in item for g in labeler_globs(v))
        case _:
            return ()


def check_labeler_globs(labeler_config: Mapping[str, Any]) -> bool:
    '''Confirm that every glob in the labeler config matches something in the repository.

       A leading `!` negates a glob for the labeler, so the rest of the
       glob is what gets checked. Globs for files that are allowed to
       be absent are listed in OPTIONAL_GLOBS.'''
    ret = True

    for label, limits in labeler_config.items():
        for glob in labeler_globs(limits):
            pattern = glob.removeprefix('!')

            if pattern not in OPTIONAL_GLOBS and next(SRC_DIR.glob(pattern), None) is None:
                print(f'!!! Glob for {label} in labeler config matches nothing: {glob}')  # noqa: DB100
                ret = False

    if ret:
        print('>>> All globs in labeler config match something in the repository.')  # noqa: DB100

    return ret


def check_dependabot_labels(labels: Collection[str], dependabot_config: Mapping[str, Any]) -> bool:
    '''Confirm that dependabot labels are all correct.'''
    ret = True

    for idx, entry in enumerate(dependabot_config['updates']):
        if 'labels' in entry:
            missing_labels = {x for x in entry['labels'] if x not in labels}

            if missing_labels:
                print('!!! Missing labels found in dependabot config entry { idx }:' +  # noqa: DB100
                      f'{str(missing_labels)}')
                ret = False

    if ret:
        print('>>> All labels in dependabot config are defined in labels config.')  # noqa: DB100

    return ret


try:
    LABELS_CONFIG: Final = YAML.load(SRC_DIR / '.github' / 'labels.yml')
except (YAMLError, IOError, OSError):
    print('!!! Failed to load labels configuration file.')  # noqa: DB100
    sys.exit(1)

try:
    LABELER_CONFIG: Final = YAML.load(SRC_DIR / '.github' / 'labeler.yml')
except (YAMLError, IOError, OSError):
    print('!!! Failed to load labeler configuration file.')  # noqa: DB100
    sys.exit(1)

try:
    DEPENDABOT_CONFIG: Final = YAML.load(SRC_DIR / '.github' / 'dependabot.yml')
except (YAMLError, IOError, OSError):
    print('!!! Failed to load labeler configuration file.')  # noqa: DB100
    sys.exit(1)

if not all((
        validate_labels_config(LABELS_CONFIG),
        validate_labeler_config(LABELER_CONFIG),
       )):
    sys.exit(1)

LABELS: Final = tuple(map(lambda x: x['name'], LABELS_CONFIG))

if not all((
        check_labeler_labels(LABELS, LABELER_CONFIG),
        check_labeler_globs(LABELER_CONFIG),
        check_dependabot_labels(LABELS, DEPENDABOT_CONFIG),
       )):
    sys.exit(1)
