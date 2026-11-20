# Changelog

## November 20, 2026 — direct stable images and migration documentation

- Merge PR #4's simple direct publisher and PR #5's legacy managed
  backup/restore compatibility and pinned TimescaleDB variants.
- Enable PostgreSQL 15.20 / TimescaleDB 2.28.5 and PostgreSQL
  16.16, 17.12, 18.7 / TimescaleDB 2.32.1.
- Add `make publish-timescaledb` and `make publish-all` to publish
  multiarchitecture stable tags directly, without mandatory RC steps.
- Maintainer reports all four TimescaleDB variants passing the actual
  disposable PostgreSQL integration suite on ARM64 and AMD64, and successful
  publication of both plain and TimescaleDB variants. No blanket published
  digest/runtime/security verification is claimed.
- Record real 6.4 GB Atlas legacy-managed restore to FIFOA
  `18.7-timescaledb`, with matching checksum and expected extension versions;
  the source had no installed TimescaleDB extension.
- Document the outstanding installed-but-unused TimescaleDB → plain-image
  portable restore drill, supported on PostgreSQL 17/18, and the PG15/16
  limitation; add `docs/PORTABLE_MIGRATION.md`.

## Historical — simple stable publishing (PR #4, merged)


- Add `make publish` for all four majors and `make publish-postgres-15|16|17|18`
  for one major; keep `make build-postgres-*` local-only.
- Publish pinned AMD64/ARM64 builds directly to stable version/major tags;
  only PostgreSQL 18 updates `latest`. Keep provenance and SBOM generation.
- Remove RC tags, release IDs and confirmation flags from the recommended path.
  Legacy candidate/verify/promote commands remain in code for compatibility.
- Keep `make push` as an image-publishing compatibility alias; Git operations
  are separate. No automated registry deletion or deployment is performed.
- Add tests for stable tag selection. Maintainer reported 147 unit tests and
  `make pre-push` passing on `fix/simple-push-no-rc` on November 15/16, 2026.
  That feature branch and PR are now merged; the test count is historical.
- At the original PR #4 checkpoint, no new GHCR publication or post-push
  two-platform integration was claimed. For the later publication reported
  by the maintainer, see the November 20 entry above.

## Historical — startup-helper hardening (merged)

- Pin official gosu 1.20 and its AMD64/ARM64 SHA-256 digests in `versions.json`.
  It includes the patched Moby user parser 0.4.1 for CVE-2026-61801.
- Verify downloads before execution; copy only the selected helper and its
  source-pinned license into the shared PostgreSQL 15-18 runtime.
- Override the inherited helper-version environment correctly and verify named
  and numeric UID/GID switching, exit propagation, checksums and license presence
  before every image integration run and candidate verification.
- Add failure-path regressions and a native eight-image CI workflow for changes
  to image inputs, tooling and tests. No registry credentials or pushes in CI.
- Document same-version rebuilds: normal `18.7`/`18`/`latest` aliases can move to
  the newly verified digest; separate candidate/revision receipts remain protected.
- Preserve PostgreSQL versions, upstream entrypoint, data/backup layouts and
  maintenance behavior. No blanket package upgrades or CVE suppressions.
- Record security scope explicitly: this is a targeted helper fix, not a claim
  that all findings in the initial AMD64 report are resolved. See `docs/SECURITY.md`.

## Initial implementation (historical)

- Fresh repository with one parameterized, multi-stage Dockerfile for PostgreSQL 15-18.
- Plain PostgreSQL tags and separately compatibility-gated TimescaleDB variants.
- wal2json source pinned to a commit and rebuilt against exact server headers.
- Four maintenance commands: backup, backups, restore and remove-old-backups.
- Compressed full-database archives, completion manifests, SHA-256, file locks,
  restore preflight/confirmation and scoped dry-run retention.
- No portable/parallel command families or historical source directories.
- Native local builds, disposable integration tests, two-architecture candidate
  verification and explicit promotion without rebuilding tested artifacts.
- Standard-library regression tests, read-only CI, engineering/operational docs.
- At the initial checkpoint no images had been published; its local development
  results and then-outstanding release gates are recorded in `docs/VALIDATION.md`.

### Fixed

- Compare the configured backup directory with its resolved path in tests, fixing
  the macOS `/var` versus `/private/var` temporary-directory assertion failure.
- Add real-filesystem regressions for symlinked parent directories, direct backup
  directory symlinks and PGDATA containment; production safety behavior is unchanged.
- Give `POSTGRES_IMAGE` a valid Dockerfile default, resolving the two
  `InvalidDefaultArgInFrom` warnings without suppressing Docker build checks.
- Guard default/base-matrix synchronization and explicit per-major build arguments
  with regression tests; image selection and maintenance behavior are unchanged.
- Inspect archives with `pg_restore --create --list` so DATABASE and its properties
  are selected. Validate this TOC before publishing a backup and before restoring.
- Allow empty and properties-only databases while still requiring exactly one
  DATABASE entry; reject malformed/duplicate TOC records and skip absent object replay.
- Include database-level SQL in the read-only full archive decode. Keep confirmation,
  checksum, version, role, extension and pre-drop safety checks intact.
- Make the process fake reproduce PostgreSQL's option-dependent selection. Add
  fast regressions and real-container empty/properties-only round-trip cases.
- Flush integration milestones and put the actionable failure summary after container
  logs. Archive/manifest formats and the four maintenance commands are unchanged.

### Validation

- Record maintainer-reported successful local integration tests for PostgreSQL
  15.20, 16.16, 17.12 and 18.7, each on ARM64 and AMD64, during the initial session.
- Record the successful GitHub quality job for `dcb218e` (89 tests), separately
  from the local Docker results and still-unrun GitHub container jobs.
- Link the validation record from the README and development guide. This is a
  documentation-only checkpoint, not a merge, image release or deployment.

### Developer safeguards

- Add manual `make pre-push` with ordered branch, Git patch, fast-test and example
  Compose validation; no Git mutations, auto-fixes, image builds or publications.
- Check committed branch changes as well as staged/unstaged patches. Reject missing
  base history and unresolved merges; report untracked files without staging them.
- Validate all four plain-image Compose configurations without private environment
  files, inherited deployment overrides, image pulls or a running Docker daemon.
- Keep branch-neutral checks reusable in CI/main; extend the quality job accordingly.
- Add real-Git and Make sequencing regressions plus mocked Compose failure/isolation
  coverage. Runtime image inputs, maintenance behavior and integration tests are unchanged.

### Registry ownership

- Default all new local images, candidates and releases to
  `ghcr.io/fifoa-labs/postgres` under the GitHub organization.
- Update image-name assertions, Compose test expectations, contributor rules,
  README examples and release instructions. Preserve explicit registry overrides.
- Document GHCR token permissions, private-package access, source-repository
  linking and verification of newly published candidate digests.
- Keep the original local matrix explicitly historical; do not relabel its results
  as GHCR validation or reuse receipts from another repository.
- Add registry-routing regressions without changing the Dockerfile, PostgreSQL
  versions, backup/restore code, release guards or existing deployments.
