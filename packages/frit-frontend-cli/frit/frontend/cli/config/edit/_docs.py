# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Extraction of the documentation of class attributes, such as the fields of configuration models and dataclasses.

Attributes are documented either with an attribute docstring, a string literal directly following the attribute, or with
a block of comments starting with `#:` directly preceding it. Both are conventions understood by Sphinx, and are read
from the source of the class, so no documentation is found for classes whose source is not available.
'''

import functools

from typing import TYPE_CHECKING
lazy import ast
lazy import inspect
lazy import textwrap

if TYPE_CHECKING:
    from typing import Final

#: Prefix of comments documenting the attribute that follows them.
_COMMENT_PREFIX: Final = '#:'


def attribute_docs(cls: type) -> frozendict[str, str]:
    '''Return the documentation of the attributes of `cls` and its base classes, keyed by attribute name.

    Documentation in subclasses takes precedence over that of the same attribute in base classes.
    '''
    docs: dict[str, str] = {}
    for klass in reversed(cls.__mro__):
        docs.update(_class_docs(klass))
    return frozendict(docs)


# functools.cache is thread safe; at worst, the documentation of a class is extracted more than once.
@functools.cache
def _class_docs(cls: type) -> frozendict[str, str]:
    '''Return the documentation of the attributes defined in the body of `cls` itself.'''
    try:
        source = textwrap.dedent(inspect.getsource(cls))
        tree = ast.parse(source)
    except (OSError, TypeError, SyntaxError):
        return frozendict()

    body = next((x.body for x in tree.body if isinstance(x, ast.ClassDef)), [])
    lines = source.splitlines()
    docs = {}
    for index, node in enumerate(body):
        if not isinstance(node, ast.AnnAssign | ast.Assign):
            continue
        targets = (node.target,) if isinstance(node, ast.AnnAssign) else tuple(node.targets)
        names = [x.id for x in targets if isinstance(x, ast.Name)]
        following = body[index + 1] if index + 1 < len(body) else None
        if isinstance(following, ast.Expr) and isinstance(following.value, ast.Constant) and \
                isinstance(following.value.value, str):
            doc = inspect.cleandoc(following.value.value)
        else:
            doc = _comment(lines, node.lineno - 2)
        docs.update(dict.fromkeys(names, doc) if doc else {})
    return frozendict(docs)


def _comment(lines: list[str], last: int) -> str:
    '''Return the text of the `#:` comment block ending on line index `last`, or an empty string if there is none.'''
    first = last
    while first >= 0 and lines[first].strip().startswith(_COMMENT_PREFIX):
        first -= 1
    return '\n'.join(x.strip().removeprefix(_COMMENT_PREFIX).strip() for x in lines[first + 1:last + 1])


def summary(doc: str) -> str:
    '''Return the first paragraph of `doc`, joined into a single line.'''
    return ' '.join(doc.strip().split('\n\n', 1)[0].split())
