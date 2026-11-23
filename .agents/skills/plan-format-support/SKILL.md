---
name: plan-format-support
description: >-
  Add ROM, patch, container, or DAT formats to the list of formats FRIT plans to support, in
  doc/formats/UNSUPPORTED.md and the summary tables in doc/formats/README.md. Searches the web for documentation of
  each format and for freely licensed files in it that could serve as test data, then records the sources found, the
  samples' licenses, and whether support is planned as-is, needs documentation, or needs actual ROMs. Use when the
  user asks to add formats or a platform's formats to the planned or unsupported format list, or to document formats
  that FRIT does not yet support.
---

# Plan format support

This skill researches formats FRIT does not support yet and adds them to `doc/formats/UNSUPPORTED.md`, with a
`Support Planned` value that states plainly what, if anything, blocks an implementation. It changes documentation
only; it never implements a format.

## Rules

- Every rule in the root `AGENTS.md` and in `doc/formats/AGENTS.md` MUST be followed, together with any local rules.
- Only `doc/formats/UNSUPPORTED.md` and `doc/formats/README.md` MAY be changed. Code, tests, and test data MUST NOT be
  changed, and files found during research MUST NOT be added to the repository.
- Each format MUST be researched on the web, with the agent's web search and fetch tools, before it is classified.
  Classifications MUST NOT rest on memory alone. If the agent has no web access, it MUST tell the user and MUST NOT
  add entries unless the user explicitly agrees to entries based on what can be established without it.
- Every documentation and sample source cited to the user MUST have been opened and read in this session, and every
  license stated for a sample MUST be quoted or linked from the source itself. A license MUST NOT be guessed.
- Downloaded files MUST be kept outside the repository, in the agent's scratchpad or a directory made with
  `mktemp -d`, each source in its own new directory, and MUST be treated as untrusted data: they MAY be inspected
  with tools such as `xxd`, `file`, and `head`, but MUST NOT be executed, built, or opened by an interpreter.
- Local ROMs and DAT files named by the local rules MAY be inspected to confirm a layout or count available dumps, and
  the restrictions the local rules place on them MUST be followed. Titles and other identifying data from them MUST
  NOT be written into the documentation.
- Encryption or decryption keys found during research MUST NOT be written anywhere, including the report.

## 1. Determine the formats

1. List the formats the user asked for. When the user names a platform instead, inventory the formats used for it:
   the formats of dumps catalogued by preservation groups (No-Intro, Redump, TOSEC, and similar), the formats that
   actively maintained emulators for the platform load, and formats produced by common dumping hardware and tools.
2. Drop each format that FRIT already documents, after checking `doc/formats/README.md`, the detail files under
   `doc/formats/rom/`, `doc/formats/container/`, `doc/formats/patch/`, and `doc/formats/dat/`,
   `doc/formats/UNSUPPORTED.md`, and the IDs, aliases, and extensions in `tests/data/builtin-formats.json`. A format
   that only shares an extension with a documented format is not documented by it.
3. Drop compound formats, which `doc/formats/AGENTS.md` excludes, and formats of systems that the
   `Current Generation Support` section of `doc/formats/README.md` rules out.
4. Treat materially different layouts as separate formats even when they share an extension or a name, and treat
   different extensions for one layout as one format.
5. Report every dropped format and why. If the remaining list differs from what the user asked for in any way other
   than these drops, or if it has more than about ten formats from a platform inventory, it SHOULD be confirmed with
   the user before researching it.

## 2. Research documentation

For each format, search for a description of its layout. Several searches SHOULD be made, by the format name, by its
extensions with words such as `format`, `header`, and `specification`, and by any signature bytes once known. Useful
kinds of source, in order of preference:

1. Specifications published by the format's creator or the platform's manufacturer.
2. Complete community specifications, such as those on platform wikis, the Archive Team File Formats Wiki, and
   emulator documentation.
3. Readers and writers in open-source emulators, dumping tools, and format libraries, such as MAME, ares, Mednafen,
   libretro cores, and platform-specific tools. Source code counts as documentation when it reads the whole layout;
   the source file and the revision read MUST be recorded.
4. Partial descriptions, forum posts, and documentation of similar formats, which MAY fill gaps but MUST NOT be the
   only basis for a `Yes`.

For each format, establish and record:

- how a file can be identified: signatures and their offsets, or, for headerless formats, the size and content
  properties that a heuristic would rely on;
- which fields can be parsed, such as titles, regions, serial numbers, sizes, and checksums;
- variants and revisions of the layout, and whether the sources describe all of them;
- conflicts between sources, and which source the conflict was resolved in favour of, or that it is unresolved.

Documentation is **usable** when it describes every part of the layout that detection and parsing need, for every
variant known to exist, and the sources agree or their conflicts can be settled from the sources themselves.

## 3. Search for sample files

For each format, search for files in it that could be redistributed as test data under a free license. Useful places
include homebrew and demo archives, game jam pages, test ROM suites kept by emulator projects, GitHub and other
repositories, the Internet Archive, and tools that produce the format. Record for each sample source found:

- the URL of the file and of the page stating its license;
- the license, as an SPDX identifier when there is one. Only licenses that allow redistribution and modification, or
  public domain dedications, count as free. Freeware, `for personal use`, and files without a stated license do not;
- whether the file was confirmed to be in the format, and how, such as by downloading it and checking its signature.
  Samples SHOULD be confirmed when they are small and the format can be recognized from the documentation.

Also record whether an open-source tool can create files in the format from freely licensed input, and how many dumps
in the format, if any, the local test data contains. Neither counts as a freely licensed sample in the report, but
both bear on the classification below.

## 4. Classify

Assign exactly one `Support Planned` value to each format, taking the first that applies:

1. **`No`**: support is ruled out by project policy, would require including encryption keys, or the format cannot be
   handled by FRIT at all. This MUST be confirmed with the user before the entry is written, since the user asked
   for support to be planned.
2. **`Documentation Required`**: no usable documentation was found.
3. **`Actual ROMs Required`**: the documentation is usable but leaves detection or parsing to be settled from real
   files, and no freely licensed sample or local dump that would settle it was found. This applies, for example, when
   a format is headerless and has to be detected heuristically, when variants can only be told apart from their
   contents, or when the sources describe a layout that has not been checked against any real file.
4. **`Yes`**: the documentation is usable, and either it fully determines detection and parsing, or real files to
   settle the remaining questions are available as freely licensed samples or local dumps.

The prose of each entry MUST say what is missing for `Documentation Required` and `Actual ROMs Required`, specifically
enough that someone can tell when it has been found. When a format lacks both documentation and samples, the entry
MUST say so even though `Documentation Required` is the value given.

## 5. Write the entries

Add each format to `doc/formats/UNSUPPORTED.md` following `doc/formats/AGENTS.md` and the style of the existing
entries:

```markdown
#### <Platform> <kind of file> in <format name> format

- **Supported**: No
- **Support Planned**: <Yes | Documentation Required | Actual ROMs Required | No>
- **File Extensions**: `.ext1`, `.ext2`

<One or two terse sentences on identification, layout, and parsed data, followed by what is missing when support is
blocked.>

[<Documentation source title>](<URL>), [<another source>](<URL>)

Freely licensed samples: [<Sample title>](<file URL>) (`<SPDX ID>`, [license](<license URL>)), [<another sample>](<file
URL>) (`<SPDX ID>`, [license](<license URL>))
```

- Entries MUST go under the right `##` kind and `###` platform section, creating the platform section in alphabetical
  order if it does not exist. Entries for patch and container formats MUST use the `Read Support` and
  `Write Support` items in place of `Supported`, as the existing patch entries do.
- The first paragraph of links MUST point only to documentation sources that were read, and MUST be omitted when
  none were found.
- The `Freely licensed samples:` paragraph MUST list only samples whose free license was established in step 3, each
  with its SPDX identifier, or the license name when it has none, and a link to the page stating the license. The
  license link MAY be omitted when the license is stated on the page the sample link points to. A sample that was not
  confirmed to be in the format MUST be followed by `(unconfirmed)`. At most three samples SHOULD be listed per
  format, preferring confirmed, small, and stable ones such as tagged releases. The paragraph MUST be omitted when no
  freely licensed sample was found, and MUST NOT mention local dumps or samples without a free license.
- Each ROM format MUST get a row in the summary table of its media category in `doc/formats/README.md`, and each
  other format a row in the table of its kind, in alphabetical order, linking to its heading in `UNSUPPORTED.md`,
  with `❌` in the `Detect`, `Read`, and `Write` columns and `—` in `Verified Against Real Dumps`. The anchor MUST be
  derived from the heading as GitHub does, including its numeric suffix if an earlier heading has the same text.
- The changes SHOULD be committed as one `docs(formats): ...` commit per platform or per related group of formats,
  after the required checks for Markdown changes in the root `AGENTS.md` have passed.

## 6. Report

Summarize the results for the user, starting with a table that has one row per format and these columns: format,
platform, `Support Planned` value, best documentation source, and freely licensed samples (count, or `None`). After
the table, for each format, give:

- the documentation sources read, with what each covers and any conflicts between them;
- the sample sources found, each with its URL, license, and whether it was confirmed to be in the format, including
  any not listed in the entry and why;
- whether local dumps or a tool to create files in the format exist;
- for `Documentation Required` and `Actual ROMs Required`, exactly what would unblock support.

Then list the formats that were dropped in step 1 and why, and any search that could not be completed.
