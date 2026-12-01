---
name: retroachievements-format-audit
description: >-
  Audit FRIT's ROM format coverage against RetroAchievements and report missing or partially supported formats,
  including publicly released formats and unreleased formats with implemented hashing.
---

# Audit RetroAchievements ROM format coverage

Compare the current FRIT checkout with current upstream evidence. Return a Markdown report in the conversation by default.
If the user requests a file, write the report to the requested destination.

## Build the RetroAchievements inventory

- Start with the [RetroAchievements rollouts](https://docs.retroachievements.org/developer-docs/rollouts.html),
  [emulator support](https://docs.retroachievements.org/general/emulator-support-and-issues.html), and
  [game identification methods](https://docs.retroachievements.org/developer-docs/game-identification.html).
  Check launch announcements, official system guides, and Supported Game Files for evidence about specific formats.
  A rollout entry establishes system status. Format-level release evidence MUST also show which inputs the public
  integration accepts. Linked hashes or an emulator's general load list alone may leave the input format ambiguous.
- Inspect [rcheevos](https://github.com/RetroAchievements/rcheevos) at its current development revision and note its
  latest library release. Start with `src/hash/rc_hash.c` or locate the equivalent in the revision being examined.
  Review the extension handlers, candidates produced by shared handlers, file and buffer dispatch, media readers,
  and corresponding tests. Follow console-specific branches to verify that hashing can succeed for each candidate.
  Check official emulator integrations where they supply their own reader or hash. Record relevant version or build
  requirements.
- A format MUST have positive evidence of a working format-specific path, explicit upstream format handling, or
  a documented supported input. A console constant, an extension used by another console, a stub, or the ability
  to apply a generic whole-file hash to arbitrary bytes is insufficient. Preserve explicit whole-file hashing
  support for formats named by upstream documentation or dispatch.
- Classify the resulting platform-and-format pairs as follows:
  - **Officially released** when a public RetroAchievements integration supports the format.
  - **Hashing implemented, unreleased** when a working hash path exists and official evidence places the platform
    or format in a pending, developer-only, or otherwise unreleased state. Say whether code is present in a tagged
    rcheevos release or only in development when known.
  - **Release status unverified** when an upstream hash path is established but the available public evidence
    cannot settle release status. Identify what evidence is missing.
- Use public sources first. If an API lookup is needed, follow the applicable repository and local credential
  and rate-limit rules. The [systems endpoint](https://api-docs.retroachievements.org/v1/get-console-ids.html)
  can corroborate system status and the [game hashes endpoint](https://api-docs.retroachievements.org/v1/get-game-hashes.html)
  can corroborate linked hashes. Neither endpoint guarantees format-level evidence.

## Check FRIT for each candidate

- Use `doc/formats/README.md` and its linked `doc/formats/rom/` details for Detect, Read, Write, and constraints.
  Check the ROM section of `doc/formats/UNSUPPORTED.md` for explicit unsupported entries and their planning status.
  Verify coverage against the registered implementations under `packages/frit-core/frit/core/formats/`. The ROM
  section of `tests/data/builtin-formats.json` provides a searchable index of built-in IDs, aliases, extensions,
  and compound formats. Use code to resolve differences and call out any documentation disagreement.
- Match on platform, media layout, and variant. Group equivalent aliases and extensions. Keep materially different
  encodings, containers, and layouts distinct when their coverage differs. Inspect detection and read behavior for
  ambiguous extensions such as `.bin`, `.iso`, and `.chd`. Check whether format-specific support exists beyond
  generic fallback or container access, and whether dependencies or input restrictions limit that support.
- Report format support as **Unsupported** (with the exact documented `Support Planned` value), **No FRIT entry
  found** (plan unknown), or **Partial support** (state precisely what can be detected or read and what input is
  missing). Cite any project policy that explicitly rules out support. Lack of write support alone is outside this
  audit. When FRIT already reads a format but may lack the corresponding RetroAchievements hash or matching path,
  record the integration gap separately from format coverage. Check the format's implementation and
  `packages/frit-core/frit/core/dat/retroachievements/`, including `consoles.py`, for these findings.

## Report the results

Include the audit date, FRIT commit and any relevant local changes, upstream revisions or release versions consulted,
and any limits on coverage. Use separate sections for **Officially released**, **Hashing implemented, unreleased**,
and **Release status unverified**. Give each gap a row, sorted by platform then format.

| Platform | Format and extensions | RetroAchievements evidence | FRIT status and support plan | FRIT evidence |
| --- | --- | --- | --- | --- |

Link to evidence for each row, using commit-pinned source links where available. Summarize counts per release status
and state when a section has no confirmed gaps. Record any hash or matching gaps for readable formats in a separate
section. Describe incomplete source coverage as a limitation of the audit.
