# `nointro` plugin

This format is provided by the `nointro` plugin in the `frit.core.file.naming` [plugin module](../../user/PLUGINS.md).

## No-Intro naming convention

- **Supported**: Yes
- **Detection**: Filename pattern
- **Format ID**: `no-intro`

Parses a title followed by a required parenthesized region, with optional language, revision, development status,
additional, special, unlicensed, and bad-dump tags, and an optional leading `[BIOS]` marker. Regions and languages are
returned as lists. The BIOS, unlicensed, and bad-dump fields are booleans; development status defaults to `Production`.
Other parsed fields retain their text.

Based on the 2007-10-30 naming convention. Region and language ordering is not enforced, some nonstandard region
combinations are accepted, and all ISO 639-1 language codes are recognized. Development status numbers may have a
separating space. An ambiguous special tag without a preceding additional tag is treated as additional information.
Title and free-text tags use a restricted ASCII character set. A recognized prefix can match even when trailing text is
not parsed.
