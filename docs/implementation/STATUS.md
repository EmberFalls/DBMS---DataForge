# Implementation status

Scope authorized by the user: Phases 1–6 only. Phases 7–8 remain out of scope.

## Baseline and preservation

- Baseline branch and pushed commit before this work: `master`, `be1945d`.
- Existing working-tree changes were preserved; no stash, reset, revert, commit, or push was performed.
- Original tests before this work: 18 passed.
- No live MySQL import has been run in this implementation session.

## Phase checklist

- [x] Phase 1: strict parser errors, MySQL-only execution, conflict-safe loading, and current documentation.
- [x] Phase 2: complete-input profiling, SQL type/length inference, key validation, nested structures, and explicit multi-sheet Excel import.
- [x] Phase 3: versioned schema configuration, explicit dependency completeness flags, and observed-only profile suggestions.
- [x] Phase 4: explainable 1NF–BCNF decompositions with row-level reconstruction checks and dependency-preservation reporting.
- [x] Phase 5: explicit MVD/JD opt-in for 4NF/5NF with finite-instance checks, safety limits, and conditional certification language.
- [x] Phase 6: MySQL constraints/indexes, DDL preview, fail-on-conflict imports, staging cleanup, dependency-ordered inserts, and row-count verification.

## Verification boundary

Automated tests pass, including fake-connector MySQL loader tests. A live MySQL import is still needed to verify server permissions/version behavior in the user's environment. Do not interpret observed FDs or a successful reconstruction on sample rows as proof of universal business rules.

See `CONTRACTS.md`, `DECISIONS.md`, and `VALIDATION.md` for the shared APIs, safety decisions, and current test evidence.
