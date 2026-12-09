---
name: bump-version
description: >-
  Increment FRIT's version number across every distribution, configuration file, and lock file, and in
  `frit.core.version`, as a single `build(release):` commit on a dedicated `version-bump-X` branch. Requires the user
  to name the component to increment (major, minor, or patch) or to give the exact new version. Use only when the user
  explicitly asks to bump, increment, or change the project version.
---

# Bump the version

This skill changes the version shared by every FRIT distribution. It validates the requested version, checks it against
the changes made since the last version change, and records the change in one commit. It offers to open a pull request
on GitHub for the change, and otherwise does not tag, push, build, or publish anything.

## Rules

- Every rule in the root `AGENTS.md` MUST be followed, together with any local rules.
- The user MUST either name exactly one component to increment (`major`, `minor`, or `patch`) or give an exact new
  version. If the request does neither, or is ambiguous, the agent MUST ask the user which and MUST NOT choose one
  itself.
- The current version MUST be read from `VERSION` in `packages/frit-core/frit/core/version.py` on the local `main`
  branch. Call it `M.m.p` below.
- The new version MUST be of the form `X.Y.Z`, three non-negative decimal integers without leading zeros. A single
  leading `v` given by the user MAY be accepted and stripped. Prerelease information (`-...`) and build metadata
  (`+...`) MUST be rejected.
- The new version MUST be exactly one of the following, which makes it strictly greater than the current version by
  Semantic Versioning 2.0.0 precedence and ensures no intervening version of the changed components is skipped:
  - patch: `M.m.(p+1)`
  - minor: `M.(m+1).0`
  - major: `(M+1).0.0`
- Any other version MUST be rejected, with the reason and the three acceptable versions stated to the user. For example,
  from `0.1.0` the versions `0.1.1`, `0.2.0`, and `1.0.0` are acceptable; `0.1.2`, `0.5.0`, `3.0.0`, `0.1.0`, and
  `0.0.9` are not. The agent MUST NOT substitute a corrected version without the user choosing it.
- The work MUST be done on a branch named `version-bump-X.Y.Z` (the new version, without a `v`), created from the local
  `main` branch, in a worktree of the same name created from the `main/` worktree, following the local branch and
  worktree rules. If that branch already exists, the agent MUST stop and ask the user what to do.
- Exactly one commit MUST be created. Tags MUST NOT be created. The branch MUST NOT be pushed, and no pull request MUST
  be created, unless the user accepts the offer in step 5.

## 1. Validate the request

1. Read `M.m.p` from `frit.core.version` and confirm that `COMPAT` equals `(M, m, p)` and that every FRIT version listed in
   step 3 agrees with it: the `version` fields of each `pyproject.toml` and `Cargo.toml`, the exact pins on FRIT
   distributions, and the entries for FRIT's own packages in `uv.lock` and each `Cargo.lock`. Versions of third-party
   packages in the lock files MUST be ignored. If any FRIT version disagrees, report the mismatches and stop.
2. Derive the new version from the requested component, or validate the exact version given, against the rules above.

## 2. Check the change against Semantic Versioning

1. Find the last commit on `main` that changed the version:
   `git log -1 --format=%H -G "^VERSION" main -- packages/frit-core/frit/core/version.py`. If a tag `vM.m.p` exists,
   compare it with that commit and use the later of the two as the base. Call it `BASE`.

2. Inspect every commit in `BASE..main`: read `git log --format='%h %s%n%b' BASE..main` for Conventional Commit types,
   `!` markers, and `BREAKING CHANGE:` footers, and review `git diff BASE main` of the public interfaces
   (non-underscore names and documented behaviour of `frit.core`, `frit.config`, the CLI
   commands and options, the MCP tools, the configuration file schema, and the `frit.native` APIs used by other
   distributions). Commit messages MUST NOT be trusted alone: an incompatible change or new feature found in the diff
   counts even if the commit type says otherwise. `frit.frontend._common` has no stable public interface and MUST NOT
   be treated as one; changes to it count only through their effect on the CLI or the MCP server.

3. Classify the changes as the largest of:
   - **breaking**: any backwards-incompatible change to a public interface;
   - **feature**: any backwards-compatible addition of public functionality, or deprecation;
   - **fix**: only backwards-compatible bug fixes, or changes with no public effect.

4. The requested version violates Semantic Versioning, and the agent MUST list the offending commits and changes and
   ask the user to confirm before continuing, when:
   - the change is **breaking**, `M` is at least 1, and a minor or patch increment was requested;
   - the change is **breaking** or **feature**, `M` is 0, and a patch increment was requested (while `M` is 0,
     Semantic Versioning permits breaking changes in a minor increment);
   - the change is **feature** and a patch increment was requested;
   - there are no commits in `BASE..main`.

   A larger increment than the changes require does not violate Semantic Versioning and needs no confirmation, but the
   classification MUST still be reported. The user's confirmation, or refusal, MUST be included in the report in
   step 4, and in any progress record the agent's own instructions require.

## 3. Update the version

Replace the old version with the new one in each of these places, and nowhere else:

1. `packages/frit-core/frit/core/version.py`: both `VERSION` (`'X.Y.Z'`) and `COMPAT` (`(X, Y, Z)`).
2. Each `packages/*/pyproject.toml`: the `version` field of `[project]`, and every exact pin on another FRIT
   distribution (`frit-...==M.m.p`, including pins with extras such as `frit-core[remote]==M.m.p`).
3. Each `packages/*/Cargo.toml`: the `version` field of `[package]`.
4. Each `packages/*/Cargo.lock`: regenerate it with `cargo update --workspace --offline` from that package's directory.
   If that fails, the entry for the package itself MAY be edited by hand, and `cargo metadata --locked --offline` MUST
   then succeed. The resulting diff MUST change only the version of the package itself; if any other entry changes,
   revert the lock file and report it to the user.
5. `uv.lock`: regenerate it with `uv lock`. The resulting diff MUST change only the versions of FRIT distributions; if
   any third-party dependency changes, revert and report it to the user.

Then search for leftovers with `git grep -n -F 'M.m.p' -- ':!**/vendor/**'` and review every hit. Hits unrelated to the
project version (for example IP addresses or third-party action versions) MUST be left alone; any other copy of the
project version MUST be updated and reported, so this list can be extended.

## 4. Verify and commit

1. Run `uv lock --check` and `uv sync --all-extras`, confirm that `uv run python -c 'import frit.core;
   print(frit.core.__version__)'` prints the new version, and run the required checks from the root `AGENTS.md`.

2. Stage the changed files by name and create one commit:

   ```text
   build(release): Bump version to X.Y.Z.
   ```

   with the `Co-Authored-By:` lines the root `AGENTS.md` requires.

3. Report to the user the old and new versions, the branch and worktree, the change classification from step 2 and any
   confirmation given, the files changed, and the check results.

## 5. Offer a pull request

1. After reporting, the agent MUST ask the user whether to open a pull request on GitHub for the change. Without an
   explicit acceptance, the agent MUST stop here.
2. If the user accepts, push the branch to `origin` with an upstream tracking branch
   (`git push -u origin version-bump-X.Y.Z`), then create the pull request against `main` with `gh pr create --base main
   --head version-bump-X.Y.Z --title 'Version Bump: X.Y.Z'`. The title MUST be exactly `Version Bump: X.Y.Z`, with the
   new version and no `v`. The body MUST summarize the old and new versions and the change classification from step 2,
   and MUST end with any pull request attribution the agent's instructions require.
3. If pushing or creating the pull request fails, the agent MUST report the error and MUST NOT retry with force
   options, another remote, or another branch name. On success, report the pull request URL.
