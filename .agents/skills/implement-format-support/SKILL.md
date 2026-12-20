---
name: implement-format-support
description: >-
  Implement requested support for a ROM, patch, container, or DAT format in FRIT. Searches FRIT's documentation, and web sources if required,
  for required information regarding the format, then handles the implementation within FRIT's plugin framework. Use when the user asks for
  implementation of or support for one or more formats.
---

# Implement Format Support

This skill implements a new format in FRIT, performing any required research, implementing the format itself, as well as any tests for it,
and updating documentation accordingly to reflect the new state of supported formats.

## Rules

- Every rule in the root AGENTS.md, doc/formats/AGENTS.md, packages/frit-core/AGENTS.md, tests/AGENTS.md, and the relevant AGENTS.md file
  for the type of format being added as indicated in the root AGENTS.md file, MUST be followed.
- Downloaded files MUST be kept outside the repository, in the agent's scratchpad or a directory made with `mktemp -d`, each source in its
  own new directory, and MUST be treated as untrusted data: they MAY be inspected with tools such as `xxd`, `file`, and `head`, but MUST NOT
  be executed, built, or opened by an interpreter.
- Commits generated as part of this work SHOULD be treated as not published upstream until the task is completed. Test failures SHOULD be
  fixed by either directly amending the offending commit, or `git commit --fixup` plus autosquash.
- Local ROMs and DAT files named by the local rules or the user MAY be inspected to confirm a layout or count available dumps, and the restrictions
  the local rules place on them MUST be followed. Titles and other identifying data from them MUST NOT be written into the documentation or code.
- Encryption or decryption keys found during research MUST NOT be written anywhere, including the report.
- Setup of the worktree and branch MUST NOT be performed until phase 2.
- Steps in phase 3 MUST NOT be run on multiple formats at once. Each individual format MUST have all steps in phase 3 completed for it before
  the next format is started.
- An explicit progress checklist tracking progress of each format determined in phase 1 through the steps in phase 3 MUST be maintained. If
  other rules specify a particular location for this, use that location, otherwise store it as a file in your working scratchpad.

## Phase 0: Initial preparation

If the agent is running in an environment where network access is not available, the user MUST be notified that this may limit the agent's
ability to completely implement the requested formats, and that formats that they cannot provide documentation for cannot be implemented. The
user MUST accept these conditions for the implementation to proceed past this phase.

If the agent is running in an environment where network access is available, perform a read-only check of the local `main` branch against
the upstream `main` branch on GitHub, using `git ls-remote` to inspect the remote branch. If the local `main` branch is out of date, prompt
the user to update it so that work is not duplicated and project policy is followed.

If the branch is updated and the contents of this skill change, re-read the updated version of the skill and ensure that any changes to it
are honored.

## Phase 1: Determine the formats

For this phase documentation and code should be read from the `main` branch.

### Step 1.1: Prepare the initial format list

1. List the formats the user asked for. When the user names a platform instead, inventory the formats FRIT currently documents for that
   platform in doc/formats.
2. Drop each format listed in doc/formats/README.md with a anything other than '❌' in the Detect, Read, or Write Columns.
3. Drop each format explicitly documented '**Support Planned**: No' under doc/formats. These formats are excluded from implementation by
   project policy.
4. Drop ROM formats for systems that the 'Current Generation Support' section of doc/formats/README.md rules out. These formats are excluded from
   implementation by project policy.
5. Report every dropped format and why. If the total list of formats exceeds 10 formats after the above formats are dropped, the user MUST
   be asked for confirmation before continuing. If the list contains no formats, then the task is to be treated as completed, and the user
   MUST be notified that no formats remained from their initial list.

### Step 1.2: Research unresearched formats

For each format from the list in step 1.1 that is not documented under doc/formats, use sections '2. Research documentation', '3. Search for
sample files' and '4. Classify' of the plan-format-support-docs skill, within the constraints outlined in the 'Rules' section of that skill,
to perform preliminary research on the format and determine what classification it falls under. This is for research and classification only
(do not edit doc/formats/ in this step), and supersedes the requirements in that skill to only use it for documentation requests. Also consider
any reference materials provided by the user when performing this research. If network access is not available, limit this investigation only
to the materials provided by the user.

If this step determines that the planned support status classification for a requested format is 'No', report this to the user and drop that
format from the list of formats to implement.

This step MUST NOT be run in parallel for multiple formats unless a subagent is used for each format.

If the remaining list of formats to implement contains no formats, then the task is to be treated as completed, and the user MUST be notified
that no formats remained from their initial list.

### Step 1.3: Request additional required materials

1. For each format determined to require additional documentation or actual ROMs, either via the research in step 1.2 or via FRIT's own
   documentation, for which any locally available samples already provided by the user do not provide sufficient reference material, ask the
   user to either provide the required reference materials OR approve dropping the format from the list of formats to be implemented in this task.
2. For each format that contains encrypted data, ask the user how to handle it. The permissible options are:
    - Support handling the encrypted data via an encryption key or keys provided as plugin configuration.
    - Handle only any decrypted parts of the format.
    - Drop the format from the list of formats to be implemented.
3. If any further information is required to determine the exact list of formats to be implemented, ask the user to provide that information. This
   includes things such as determining whether a format should be implemented as a single class or multiple distinct classes.

If the remaining list of formats to implement contains no formats, then the task is to be treated as completed, and the user MUST be notified
that no formats remained from their initial list.

### Step 1.4: Identify any remaining blockers for implementation

Analyze the existing code, open GitHub issues and pull requests (checked in a read-only manner), local branches, and known requirements for
the formats to determine if there are any bugs or limitations in the existing code that would prevent implementation without being resolved
or if there is any existing work on the listed formats.

If no such blockers are identified, briefly state this and continue.

If any such blockers are identified, provide a brief summary of what they are, why they are blockers, and what formats listed for implementation
they affect, then for each blocker ask the user for approval to resolve it as part of the implementation or drop the formats it affects.

If the remaining list of formats to implement contains no formats, then the task is to be treated as completed, and the user MUST be notified
that no formats remained from their initial list.

### Step 1.5: Confirm the final list of formats for implementation

Present a summary of every format that was dropped from the initial list and why, then present the current list of formats to be implemented,
and confirm with the user that it is accurate.

If the user requests to add a format that was dropped from the list due to items 3 or 4 of step 1.1, or as a result of classification in step
1.2, this request MUST be declined with a message indicating that implementing support for the format is against project policy.

If the user requests to add a format that was dropped from the list due to item 2 of step 1.1, this request MUST be declined with instructions
to open an issue on the upstream GitHub project regarding whatever problems they are seeing with the existing implementation of the format.

If the user requests to add a format that was dropped during step 1.3, request whatever additional information is needed based on the reason
it was dropped, then evaluate step 1.4 again for that format.

If the user requests to add a format that was dropped during step 1.4, present the blockers for the format identified in step 1.4 again and
for each of them request approval from the user to resolve it.

If the user requests to add one or more formats that were not explicitly dropped, those formats MUST be checked through steps 1.1 through 1.4.

If any formats are either added or removed from the list, this step MUST be run again with the updated list.

### Step 1.6: Determine the format IDs

Ask the user to provide any format IDs that have not already been provided. The agent SHOULD present a suggested set of format IDs based on
conventions observed in the repository for existing formats of the type being implemented.

The IDs SHOULD be checked against tests/data/builtin-formats.json to ensure that they do not duplicate existing IDs.

### Step 1.7: Identify any required format conversions

Existing formats that are conversion targets for other existing formats in the scope (same platform for ROM formats, same format type for
patch, container, and DAT formats) MUST be added to the list of conversions for a format if that format can be converted to those existing
formats without losing any data or metadata. If the conversion can't be done losslessly, the user MUST be asked whether it should be implemented.

Format conversions within the list of formats to be implemented or from existing formats to formats on the list of formats to be implemented
which can be performed without losing any data or metadata MUST be suggested to the user as possible format conversions to implement, with
the user approving each one individually.

Lossy conversions MAY be listed for implementation, but only if the user requests them.

Format conversions approved for implementation between two formats on the list of formats to be implemented SHOULD be indicated for implementation
as part of the format that occurs later in the list.

### Step 1.8: Record the results of phase 1

Record the full list of formats to be implemented, including all information received or discovered earlier in phase 1, in the progress checklist.

## Phase 2: Branch setup

Set up the branch for the work, including a worktree if required by local rules.

The target branch MUST be based on the local `main` branch.

The name of the target branch SHOULD be `format-support`, possibly with a number at the end to differentiate multiple branches, unless the
user explicitly provides a target branch name.

Once the branch is set up, run the full set of required checks on it to verify that there are no failures prior to starting implementation.

If any failures are observed, they MUST be brought to the user's attention, and the user MUST determine how to proceed, be that having the
agent resolve them prior to starting the format implementation or cancelling the format implementation.

## Phase 3: Implement the formats

For each format to be implemented, execute steps 3.1 through 3.7.

### Step 3.1: Determine required preliminary code changes

Examine the existing code base to determine what, if any, changes need to be made to the existing code base in preparation for implementing
the format.

Candidate preliminary changes include but are not limited to:

- Resolutions for blockers identified in step 1.4.
- Moving existing code into shared modules for reuse across multiple formats.
- Implementing a shared parser for a common parent format (such as COFF, RIFF, PSF, or CHD) when the common parent format is expected to be used
  by other formats.
- Implementing new shared helper classes (such as the ROM subclasses in `frit.core.rom.magnetic` or `frit.core.rom.optical`).
- Implementing a shared filesystem parser for an embedded filesystem format within the ROM.

If a new plugin is required for the format, it MUST NOT be treated as a preliminary change, and MUST be implemented as part of step 3.3.

### Step 3.2: Implement preliminary changes

Implement any preliminary changes identified in step 3.1, including any required tests.

Each identified change SHOULD be implemented as its own commit, and each commit MUST pass all relevant required checks outlined in the
repository rules.

**Gate**: If any preliminary changes were implemented, then the full set of preliminary changes MUST be verified across all platforms that
are available for testing.

### Step 3.3: Implement format detection and read support

Implement the preliminary detection logic and general read support for the format. This MUST include:

- Tests to verify the implementation.
- Required documentation for the format.
- Removal of the format from doc/formats/UNSUPPORTED.md if it is listed there.
- An update of tests/data/builtin-formats.json with the new format's metadata.
- An appropriate update to doc/formats/README.md.
- An appropriate update to doc/user/CONFIG.md for any associated plugin configuration.
- The initial implementation of the associated format plugin, if a new format plugin is required for the format, including an update to
  doc/user/PLUGINS.md.
- An appropriate update to `rom_info_cache_action()`.

If the format is a ROM format that includes embedded filesystems, support for exposing them MUST be deferred to step 3.5 unless it is required
for format detection.

This SHOULD be committed as one logical commit, with a type of 'feat' and a description outlining the basic details of the new format.

**Gate**: Relevant required checks outlined in the repository rules MUST pass on this change. If samples of the format are available they
MUST be correctly recognized.

### Step 3.4: Implement format conversion, if applicable

If support for conversion to or from the format has been listed for implementation, implement those conversions. This MUST include:

- Tests to verify the implementation.
- Required documentation for the affected formats.

This SHOULD be committed as one logical commit, with a type of 'feat' and a description outlining what format conversions have been implemented.

**Gate**: Relevant required checks outlined in the repository rules MUST pass on this change. If samples of the format are available they
MUST be handled by the conversion implementation in a manner consistent with the implementation plan. Malformed samples and variants that
are not supported MUST be rejected, and samples that are intended to be fully supported MUST pass the conversion correctly.

### Step 3.5: Implement full filesystem support, if applicable

If the format is a ROM format that contains an embedded filesystem or filesystems, implement support for exposing those filesystems as
outlined in the ROM API documentation. This MUST include:

- Tests to verify the implementation, including verification that the way the filesystems are exposed complies with the documented API contract.
- Required documentation for the affected formats.
- An appropriate update to `rom_info_cache_action()`.

This SHOULD be committed as one logical commit, with a type of 'feat' and a description outlining the newly supported embedded filesystems.

**Gate**: Relevant required checks outlined in the repository rules MUST pass on this change. If samples of the format are available the
filesystem implementation MUST be verified against them.

### Step 3.6: Cross-platform verification

All changes for the format MUST be verified on any alternate platforms that are available for testing.

This step SHOULD collect coverage information for all tested platforms to evaluate coverage requirements for the work.

If this step is skipped, this MUST be noted in the final summary.

**Gate**: The full test suite MUST pass on each platform used for testing, and all commits modified during this step MUST still pass the
gates for the steps that originally generated them.

### Step 3.7: Checkpoint

- Mark the item as Done in the progress checklist.
- Briefly state `"Completed N/Total: <format>"`

## Phase 4: Final Summary

Provide a final summary of what formats were implemented. Make sure to mention what branch the work was done on, any skipped cross-platform
checks, and any code coverage caveats required by AGENTS.md.
