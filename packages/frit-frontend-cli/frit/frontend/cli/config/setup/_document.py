# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration model introspection and raw configuration document handling for `config setup`.

The editor works on the raw document parsed from a configuration file instead of on a validated `frit.config.Config`, so
that only the options set in the file are written back, relative paths stay relative, and defaults are not written out.
Every change is validated against `frit.config.Config` before it is accepted.

Comments and formatting in the edited file are not preserved when it is saved.
'''

from dataclasses import dataclass, field
from enum import Enum, unique
from typing import TYPE_CHECKING, Annotated, Literal, TypeAliasType, Union, cast, get_args, get_origin
lazy import copy
lazy import dataclasses
lazy import json
lazy import os
lazy import stat
lazy import tomllib
lazy import types
lazy import typing

lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path
lazy from tempfile import NamedTemporaryFile

lazy import tomli_w
lazy import yaml

lazy from pydantic import BaseModel, ValidationError

from frit.core.types.exceptions import FRITException
lazy from frit.config import CONFIG_VERSION, Config, ConfigError
lazy from frit.config.model import BASE_DIR_KEY
lazy from frit.core.filelock import FileLock
lazy from frit.core.util import read_shared_bytes, replace_file

if TYPE_CHECKING:
    from typing import Final

    from pydantic.fields import FieldInfo

#: A raw configuration document, as parsed from a configuration file.
type Document = dict[str, object]
#: The keys leading from the top of a `Document` to an option.
type KeyPath = tuple[str, ...]

#: Extensions of the configuration file formats the editor can read and write.
EXTENSIONS: Final = ('.yaml', '.yml', '.toml', '.json')

_TRUE: Final = frozenset(('true', 'yes', 'on', 'y', '1'))
_FALSE: Final = frozenset(('false', 'no', 'off', 'n', '0'))


@unique
class Kind(Enum):
    '''How an option is presented and how input for it is parsed.'''
    __slots__ = ()
    #: A nested section, edited with its own menu.
    SECTION = 'section'
    #: A boolean.
    BOOL = 'bool'
    #: One of a fixed set of strings.
    CHOICE = 'choice'
    #: A list of strings, entered comma-separated or as a YAML flow sequence.
    LIST = 'list'
    #: A mapping, entered as YAML. The `plugins` mapping is edited with its own menus instead.
    MAPPING = 'mapping'
    #: A string or path, which is taken literally.
    TEXT = 'text'
    #: Any other value, entered as YAML, or taken literally if that is not valid for the option.
    VALUE = 'value'


@unique
class _Unset(Enum):
    __slots__ = ()
    UNSET = 'unset'


#: Marker for options that are not set in a document, or that have no default.
UNSET: Final = _Unset.UNSET


@dataclass(frozen=True, slots=True, kw_only=True)
class Option:
    '''An option of a configuration section.'''
    #: Key of the option in configuration files.
    key: str
    kind: Kind
    #: Whether the option accepts `null`.
    nullable: bool
    #: Value used when the option is not set, or `UNSET` for sections without a default value.
    default: object
    #: Model of the section, for `Kind.SECTION` options.
    model: type[BaseModel] | None = None
    #: Accepted values, for `Kind.CHOICE` options.
    choices: tuple[str, ...] = field(default=())
    #: Description of the option for users, from the `description` of a Pydantic field or the `doc` of a dataclass field,
    #: which is empty if it is not described.
    description: str = ''
    #: Whether the value of the option is secret, such as a key, which is the case for options left out of `repr()`.
    secret: bool = False


class ConflictError(FRITException):
    '''Raised when a configuration file was changed by something else since it was loaded.'''


def _unwrap(annotation: object) -> tuple[object, bool]:
    '''Strip type aliases, `Annotated` metadata, and `None` from `annotation`, returning it and whether it accepted `None`.'''
    nullable = False
    while True:
        if isinstance(annotation, TypeAliasType):
            annotation = annotation.__value__
            continue

        origin = get_origin(annotation)
        if origin is Annotated:
            annotation = get_args(annotation)[0]
        elif origin is Union or origin is types.UnionType:
            args = get_args(annotation)
            rest = tuple(x for x in args if x is not type(None))
            nullable = nullable or len(rest) != len(args)
            if len(rest) != 1:
                return Union[rest], nullable  # noqa: UP007
            annotation = rest[0]
        else:
            return annotation, nullable


def _classify(annotation: object) -> tuple[Kind, bool, tuple[str, ...]]:
    '''Return the kind of options of type `annotation`, whether they accept `null`, and their choices if they have any.'''
    annotation, nullable = _unwrap(annotation)
    origin = get_origin(annotation)

    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return Kind.SECTION, nullable, ()
    if origin is Literal:
        return Kind.CHOICE, nullable, tuple(str(x) for x in get_args(annotation))
    if annotation is bool:
        kind = Kind.BOOL
    elif origin is tuple or origin is list or origin is Sequence:
        kind = Kind.LIST
    elif origin is frozendict or origin is dict or origin is Mapping:
        kind = Kind.MAPPING
    elif annotation is str or annotation is Path:
        kind = Kind.TEXT
    else:
        kind = Kind.VALUE
    return kind, nullable, ()


def _option(name: str, info: FieldInfo, data: dict[str, object]) -> Option:
    kind, nullable, choices = _classify(info.annotation)
    default = info.get_default(call_default_factory=True, validated_data=data)
    section = cast('type[BaseModel]', _unwrap(info.annotation)[0]) if kind is Kind.SECTION else None
    if section is not None and default is None:
        default = UNSET
    return Option(key=info.alias or name, kind=kind, nullable=nullable, default=default, model=section, choices=choices,
                  description=info.description or '', secret=not info.repr)


def options(model: type[BaseModel], values: object = UNSET) -> tuple[Option, ...]:
    '''Return the editable options of the configuration section described by `model`, in declaration order.

    Required options, such as `version`, are not editable, as they have only one valid value.
    Data-dependent defaults use the section's earlier settings and their defaults.
    '''
    section = values if isinstance(values, Mapping) else {}
    data: dict[str, object] = {}
    result: list[Option] = []
    for name, info in model.model_fields.items():
        key = info.alias or name
        if info.is_required():
            if key in section or name in section:
                data[name] = section.get(key, section.get(name))
            continue
        option = _option(name, info, data)
        result.append(option)
        data[name] = section.get(key, section.get(name, option.default))
    return tuple(result)


def dataclass_options(cls: type, *, hide_secrets: bool = True) -> tuple[Option, ...]:
    '''Return the options of the configuration dataclass `cls`, such as the configuration of a plugin, in declaration order.

    Options that cannot be passed to the constructor are left out, and options without a default have `UNSET` as their
    default. Options whose type annotations cannot be resolved are treated as `Kind.VALUE` options. When
    `hide_secrets` is true, fields excluded from the dataclass representation are marked as secret.
    '''
    try:
        hints = typing.get_type_hints(cls)
    except Exception:  # noqa: BLE001
        # Annotations are evaluated here, and may fail in any way, for example if they refer to names that do not exist.
        hints = {}
    result = []
    for info in dataclasses.fields(cls):
        if not info.init:
            continue
        kind, nullable, choices = _classify(hints.get(info.name, object))
        if info.default is not dataclasses.MISSING:
            default: object = info.default
        else:
            default = UNSET if info.default_factory is dataclasses.MISSING else info.default_factory()
        result.append(Option(
            key=info.name,
            kind=Kind.VALUE if kind is Kind.SECTION else kind,
            nullable=nullable,
            default=default,
            choices=choices,
            description=info.doc or '',
            secret=hide_secrets and not info.repr,
        ))
    return tuple(result)


def get_value(doc: Document, path: KeyPath) -> object:
    '''Return the value at `path` in `doc`, or `UNSET` if it is not set.'''
    node: object = doc
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return UNSET
        node = node[key]
    return node


def with_value(doc: Document, path: KeyPath, value: object) -> Document:
    '''Return a copy of `doc` with the value at `path` set to `value`, creating sections as needed.'''
    new = copy.deepcopy(doc)
    node = new
    for key in path[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            child = node[key] = {}
        node = cast('Document', child)
    node[path[-1]] = copy.deepcopy(value)
    return new


def without_value(doc: Document, path: KeyPath) -> Document:
    '''Return a copy of `doc` without the value at `path`, also removing sections that this leaves empty.'''
    new = copy.deepcopy(doc)
    nodes = [new]
    for key in path[:-1]:
        child = nodes[-1].get(key)
        if not isinstance(child, dict):
            return new
        nodes.append(cast('Document', child))

    nodes[-1].pop(path[-1], None)
    for depth in range(len(nodes) - 1, 0, -1):
        if nodes[depth]:
            break
        del nodes[depth - 1][path[depth - 1]]
    return new


def validate(doc: Document, base_dir: Path) -> tuple[str, ...]:
    '''Validate `doc` as a configuration file in `base_dir`, returning descriptions of its problems.'''
    try:
        Config.model_validate(doc, context={BASE_DIR_KEY: base_dir})
    except ValidationError as e:
        return tuple(f'{".".join(map(str, x["loc"]))}: {x["msg"]}' for x in e.errors())
    return ()


def candidates(option: Option, text: str) -> tuple[object, ...]:
    '''Return the values that `text` entered for `option` could mean, in order of preference.

    The first candidate that results in a valid configuration is the one that is meant. `null` is never a candidate,
    as TOML cannot represent it; options are reset to their defaults by removing them instead.
    '''
    stripped = text.strip()
    match option.kind:
        case Kind.BOOL:
            lowered = stripped.lower()
            return (True,) if lowered in _TRUE else (False,) if lowered in _FALSE else (stripped,)
        case Kind.CHOICE:
            return tuple(x for x in option.choices if x.lower() == stripped.lower()) or (stripped,)
        case Kind.LIST:
            if stripped.startswith('['):
                return _yaml_candidates(stripped)
            return ([x.strip() for x in stripped.split(',') if x.strip()],)
        case Kind.TEXT:
            return (text,)
        case Kind.VALUE:
            return tuple(x for x in _yaml_candidates(stripped) if x != text) + (text,)
        case _:
            return _yaml_candidates(stripped)


def _yaml_candidates(text: str) -> tuple[object, ...]:
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError:
        return ()
    return () if value is None else (value,)


def load_document(path: Path) -> tuple[Document, bytes | None]:
    '''Load the configuration document at `path`, returning it and the contents of the file.

    A new document is returned with `None` as the contents if the file does not exist.
    '''
    suffix = path.suffix.lower()
    if suffix not in EXTENSIONS:
        raise ConfigError(f'{path}: unsupported configuration file extension {path.suffix!r}')

    try:
        raw = read_shared_bytes(path)
    except FileNotFoundError:
        return {'version': CONFIG_VERSION}, None
    except OSError as e:
        raise ConfigError(f'{path}: {e}') from e

    try:
        text = raw.decode('utf-8')
        match suffix:
            case '.toml':
                data: object = tomllib.loads(text)
            case '.json':
                data = json.loads(text)
            case _:
                data = yaml.safe_load(text)
    except (UnicodeDecodeError, ValueError, yaml.YAMLError) as e:
        raise ConfigError(f'{path}: {e}') from e

    if data is None:
        data = {'version': CONFIG_VERSION}
    if not isinstance(data, dict):
        raise ConfigError(f'{path}: the configuration is not a mapping')
    return cast('Document', data), raw


def dump_document(doc: Document, suffix: str) -> str:
    '''Serialize `doc` in the configuration file format selected by the file extension `suffix`.'''
    match suffix.lower():
        case '.toml':
            return tomli_w.dumps(doc)
        case '.json':
            return json.dumps(doc, indent=2) + '\n'
        case _:
            return yaml.safe_dump(doc, default_flow_style=False, explicit_start=True, sort_keys=False)


def lock_path(path: Path) -> Path:
    '''Return the path of the lock file serializing changes to the configuration file at `path`.'''
    return path.with_name(f'.{path.name}.lock')


def save_document(path: Path, doc: Document, expected: bytes | None, *, force: bool = False) -> bytes:
    '''Atomically write `doc` to the configuration file at `path`, returning the new contents of the file.

    Raises `ConflictError`, without writing anything, if the contents of the file are no longer `expected`, with `None`
    meaning that it does not exist, unless `force` is set. Saves of the same file by several editors are serialized with
    an advisory lock on `lock_path()` of the file. When `path` is a symbolic link, the file it points to is the one
    locked and replaced, and the link is kept.
    '''
    data = dump_document(doc, path.suffix).encode('utf-8')
    # The format is given by the name `path` is loaded by, but replacing a symbolic link would turn it into a copy of
    # the file it points to, so the file it points to is the one locked and replaced.
    target = Path(os.path.realpath(path))
    target.parent.mkdir(parents=True, exist_ok=True)

    with FileLock(lock_path(target)):
        try:
            current: bytes | None = read_shared_bytes(path)
        except FileNotFoundError:
            current = None
        if not force and current != expected:
            raise ConflictError(f'{path} was changed since it was loaded')

        temporary = NamedTemporaryFile(mode='wb', prefix=f'.{target.name}.', dir=target.parent, delete=False)
        try:
            with temporary:
                temporary.write(data)
                temporary.flush()
                os.fsync(temporary.fileno())
            # Temporary files are only accessible by their owner, which is kept for new files, as they may hold
            # credentials, but existing files keep their permissions.
            if current is not None:
                os.chmod(temporary.name, stat.S_IMODE(target.stat().st_mode))
            replace_file(temporary.name, target)
        except BaseException:
            Path(temporary.name).unlink(missing_ok=True)
            raise
    return data


def summary(description: str) -> str:
    '''Return the first paragraph of `description`, joined into a single line.'''
    return ' '.join(description.strip().split('\n\n', 1)[0].split())
