# `tosec` plugin

This format is provided by the `tosec` plugin in the `frit.core.file.naming` [plugin module](../../user/PLUGINS.md).

## TOSEC naming convention

- **Supported**: Yes
- **Detection**: Filename pattern
- **Format ID**: `tosec`

Parses a title followed by a required parenthesized date and publisher, with optional version, demo, system, video,
country, language, copyright status, development status, media, and label fields. Country and language codes are
returned as lists, except multilingual `M<number>` tags, which become text such as `3 languages`. Dates and other
descriptive fields retain their text.

Recognizes cracked, fixed, hacked, modified, pirated, trained, translated, overdump, underdump, virus, bad-dump,
alternate, and verified-dump flags. An absent flag is `false`; a present flag without descriptive text is `true`, and a
flag with descriptive text returns that text. Numeric flag suffixes are not retained.

Based on version five of the naming convention. Accepts ISO 3166-1 and historic ISO 3166-3 country codes, plus `EU`, and
all ISO 639-1 language codes. Dates are checked only by pattern, so calendar-invalid dates such as February 30 are
accepted. Multi-image sets are not supported: names with trailing global flags do not match, and other multi-image names
leave earlier entries in `title` and parse only the last image's fields.
